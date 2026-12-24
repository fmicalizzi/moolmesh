"""Minimal test double for ``hub.tmux.attention`` (written by another worker)."""
from __future__ import annotations

from dataclasses import dataclass

ACT_WORKING, ACT_IDLE, ACT_DEAD = "trabajando", "quieto", "muerto"
ATT_NEEDS, ATT_REVIEW, ATT_NONE = "te_necesita", "para_revisar", "nada"


@dataclass
class PaneAttention:
    activity: str
    attention: str
    light: str
    reason: str
    finished_at: float | None = None
    last_activity_at: float | None = None
    seen: bool = False


class Params:
    def __init__(self, sweep_s: float = 5.0):
        self.sweep_s = float(sweep_s)

    @classmethod
    def for_sweep(cls, s: float) -> "Params":
        return cls(s)


class AttentionTracker:
    def __init__(self, params: Params):
        self.params = params
        self._auto: dict[str, float] = {}

    def update(self, items, now: float, seen: dict[str, float] | None = None):
        seen = seen or {}
        out: dict[str, PaneAttention] = {}
        for raw, sig in items:
            finished: float | None = None
            seen_flag = False
            if sig.state == "MUERTO" or getattr(raw, "dead", False):
                activity, attention, light, reason = (
                    ACT_DEAD, ATT_NEEDS, "rojo", "proceso terminado")
            elif sig.state in ("ESPERA", "ERROR", "TRABADO"):
                activity, attention, light = ACT_IDLE, ATT_NEEDS, "rojo"
                reason = ("pide permiso" if sig.state == "ESPERA" else
                          "error" if sig.state == "ERROR" else "trabado")
            elif sig.state == "ACTIVO":
                activity, attention, light, reason = (
                    ACT_WORKING, ATT_NONE, "verde", "trabajando")
            elif sig.light == "ambar":
                finished = float(sig.changed_at or now)
                if float(seen.get(raw.key, 0.0)) >= finished:
                    activity, attention, light, reason = (
                        ACT_IDLE, ATT_NONE, "gris", "visto")
                    seen_flag = True
                else:
                    activity, attention, light, reason = (
                        ACT_IDLE, ATT_REVIEW, "ambar", "terminó, para revisar")
            elif sig.light == "verde":
                activity, attention, light, reason = (
                    ACT_WORKING, ATT_NONE, "verde", "trabajando")
            else:
                activity, attention, light, reason = (
                    ACT_IDLE, ATT_NONE, "gris", "inactivo")
            out[raw.key] = PaneAttention(
                activity=activity, attention=attention, light=light,
                reason=reason, finished_at=finished,
                last_activity_at=now if activity == ACT_WORKING else None,
                seen=seen_flag)
        return out

    def drain_auto_seen(self) -> dict[str, float]:
        auto = self._auto
        self._auto = {}
        return auto
