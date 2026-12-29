"""Deterministic helpers for the window summary (no LLM, no I/O)."""
from __future__ import annotations

from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_GREY, LIGHT_RED,
                            LIGHTS, STATE_ACTIVE, STATE_DEAD, STATE_ERROR,
                            STATE_IDLE, STATE_STUCK, STATE_WAITING,
                            SUMMARY_BULLET_LIMIT, SUMMARY_FULL_LIMIT,
                            SUMMARY_LIMIT, SUMMARY_MAX_BULLETS, collapse,
                            cut_words)

__all__ = ["SUMMARY_LIMIT", "SUMMARY_BULLET_LIMIT", "SUMMARY_MAX_BULLETS",
           "SUMMARY_FULL_LIMIT", "LIGHT_LABELS", "STATE_LABELS",
           "state_label", "fallback_summary", "cut_words"]

LIGHT_LABELS = {
    LIGHT_RED: "pide permiso",
    LIGHT_AMBER: "espera instrucción",
    LIGHT_GREEN: "trabajando",
    LIGHT_GREY: "inactivo",
}
STATE_LABELS = {
    STATE_WAITING: "pide permiso",
    STATE_ACTIVE: "trabajando",
    STATE_ERROR: "con error",
    STATE_DEAD: "muerto",
    STATE_STUCK: "trabado",
    STATE_IDLE: "inactivo",
}
_LABEL_ORDER = ("pide permiso", "con error", "trabado", "muerto",
                "espera instrucción", "trabajando", "inactivo")


def state_label(light: str = "", state: str = "") -> str:
    """Short Spanish label for a pane's light (or state when light is off)."""
    label = LIGHT_LABELS.get(light)
    if label is not None:
        return label
    return STATE_LABELS.get(state, "activo")


def fallback_summary(pane_states: list[tuple[str, str]]) -> str:
    """Deterministic window summary used when no LLM phrase exists."""
    if not pane_states:
        return "sin panes"
    counts: dict[str, int] = {}
    for pair in pane_states:
        light = ""
        state = ""
        for value in pair:
            if value in LIGHTS:
                light = value
            elif value in STATE_LABELS:
                state = value
        label = state_label(light, state)
        counts[label] = counts.get(label, 0) + 1
    parts = [f"{counts[label]} {label}" for label in _LABEL_ORDER
             if label in counts]
    parts.extend(f"{counts[label]} {label}" for label in sorted(counts)
                 if label not in _LABEL_ORDER)
    n = len(pane_states)
    return f"{n} pane{'s' if n != 1 else ''}: " + ", ".join(parts)
