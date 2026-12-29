"""JSON Schema (draft 2020-12) for the ``/api/tmux`` document (contract v1).

The enums come from the constants in :mod:`hub.tmux.model`,
:mod:`hub.tmux.attention` and :mod:`hub.tmux.activity`, never copied by hand.
The pane and window levels share the names ``activity`` and ``light`` with
different vocabularies; the schema documents that difference.
"""
from __future__ import annotations

from typing import Any

from hub.tmux.attention import (ACT_DEAD, ACT_IDLE, ACT_WORKING, ATT_NEEDS,
                                ATT_NONE, ATT_REVIEW)
from hub.tmux.model import (API_SCHEMA_URL, CATEGORIES, LIGHT_AMBER,
                            LIGHT_GREEN, LIGHT_GREY, LIGHTS, STATES)

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
# Window ``light`` and ``activity``: a summary colour, not the pane activity.
WINDOW_COLOURS = (LIGHT_GREEN, LIGHT_AMBER, LIGHT_GREY)
HOST_STATUSES = ("ok", "sin conexión", "sin sesiones", "sin tmux")
CONFIDENCE = ("exacto", "probable")


def _nullable(kind: str) -> list[str]:
    return [kind, "null"]


def api_schema() -> dict[str, Any]:
    """The JSON Schema of the ``/api/tmux`` document produced by ``api_document``."""
    nullable_int = _nullable("integer")
    return {
        "$schema": SCHEMA_DRAFT,
        "$id": API_SCHEMA_URL,
        "title": "MoolMesh /api/tmux document",
        "description": (
            "Contract version 1 of GET /api/tmux: hosts -> sessions -> windows "
            "-> panes, plus global counters and the LLM status. Changes are "
            "additive and keep version 1."
        ),
        "type": "object",
        "required": ["version", "generated_at", "counts", "llm", "hosts",
                     "schema_url"],
        "properties": {
            "version": {
                "type": "integer",
                "const": 1,
                "description": "Contract version; additive changes keep it at 1.",
            },
            "generated_at": {
                "type": "number",
                "description": "Document generation time, epoch seconds.",
            },
            "schema_url": {
                "type": "string",
                "const": API_SCHEMA_URL,
                "description": (
                    "Relative path of this JSON Schema "
                    "(GET /api/tmux/schema)."
                ),
            },
            "filter": {
                "type": "object",
                "description": (
                    "Normalized echo of the requested filters; present only "
                    "when at least one of light, attention or host was sent."
                ),
                "properties": {
                    "light": {
                        "type": "string",
                        "enum": list(LIGHTS),
                        "description": "Requested light colour filter.",
                    },
                    "attention": {
                        "type": "boolean",
                        "description": (
                            "True when ?attention=1 was requested (only red "
                            "and amber panes)."
                        ),
                    },
                    "host": {
                        "type": "string",
                        "description": "Requested host name filter.",
                    },
                },
                "additionalProperties": False,
            },
            "counts": {
                "type": "object",
                "description": (
                    "Global counters over all panes; they do not change when "
                    "filters prune the tree."
                ),
                "required": ["rojo", "ambar", "verde", "gris", "te_necesita",
                             "para_revisar", "trabajando", "quietos"],
                "properties": {
                    "rojo": {"type": "integer",
                             "description": "Panes with red light."},
                    "ambar": {"type": "integer",
                              "description": "Panes with amber light."},
                    "verde": {"type": "integer",
                              "description": "Panes with green light."},
                    "gris": {"type": "integer",
                             "description": "Panes with grey light."},
                    "te_necesita": {
                        "type": "integer",
                        "description": "Panes with attention te_necesita.",
                    },
                    "para_revisar": {
                        "type": "integer",
                        "description": "Panes with attention para_revisar.",
                    },
                    "trabajando": {
                        "type": "integer",
                        "description": "Panes with pane activity trabajando.",
                    },
                    "quietos": {
                        "type": "integer",
                        "description": (
                            "Panes with pane activity quieto or muerto."
                        ),
                    },
                },
            },
            "llm": {
                "type": "object",
                "description": "LLM client status (servers, queue and load).",
                "properties": {
                    "servers": {
                        "type": "array",
                        "description": "Configured LLM servers and their health.",
                        "items": {
                            "type": "object",
                            "required": ["name", "ok", "inflight",
                                         "last_error"],
                            "properties": {
                                "name": {"type": "string",
                                         "description": "Server name."},
                                "ok": {"type": "boolean",
                                       "description": "Whether the last request succeeded."},
                                "inflight": {
                                    "type": "integer",
                                    "description": "Requests currently in flight.",
                                },
                                "last_error": {
                                    "type": "string",
                                    "description": "Last error text, empty when none.",
                                },
                                "cloud": {
                                    "type": "boolean",
                                    "description": (
                                        "True when the server is not local "
                                        "(opt-in cloud endpoint)."
                                    ),
                                },
                            },
                        },
                    },
                    "queue": {
                        "type": "integer",
                        "description": "Pending phrase requests.",
                    },
                    "requests_per_min": {
                        "type": "number",
                        "description": "Recent request rate per minute.",
                    },
                },
            },
            "hosts": {
                "type": "array",
                "description": "Observed hosts, with their sessions and windows.",
                "items": {
                    "type": "object",
                    "required": ["host", "local", "status", "error",
                                 "scanned_at", "sessions"],
                    "properties": {
                        "host": {"type": "string",
                                 "description": "Host name (local name or SSH alias)."},
                        "local": {"type": "boolean",
                                  "description": "True for this machine."},
                        "status": {
                            "type": "string",
                            "enum": list(HOST_STATUSES),
                            "description": "Last sweep result for the host.",
                        },
                        "error": {"type": "string",
                                  "description": "Last sweep error, empty when none."},
                        "scanned_at": {
                            "type": "number",
                            "description": "Last sweep time, epoch seconds.",
                        },
                        "sessions": {
                            "type": "array",
                            "description": "tmux sessions of the host.",
                            "items": {
                                "type": "object",
                                "required": ["name", "custom_order",
                                             "windows"],
                                "properties": {
                                    "name": {"type": "string",
                                             "description": "tmux session name."},
                                    "custom_order": {
                                        "type": "boolean",
                                        "description": (
                                            "True when the windows follow a "
                                            "saved custom order."
                                        ),
                                    },
                                    "windows": {
                                        "type": "array",
                                        "description": (
                                            "Windows in display order "
                                            "(custom order when saved, "
                                            "else tmux index)."
                                        ),
                                        "items": {
                                            "type": "object",
                                            "required": [
                                                "index", "name", "id",
                                                "label", "mute_key", "muted",
                                                "light", "activity", "needs",
                                                "review", "dots", "summary",
                                                "summary_age_s",
                                                "last_activity", "panes",
                                            ],
                                            "properties": {
                                                "index": {
                                                    "type": "integer",
                                                    "description": "tmux window index.",
                                                },
                                                "name": {
                                                    "type": "string",
                                                    "description": (
                                                        "Window name, masked "
                                                        "under hide_project_names."
                                                    ),
                                                },
                                                "id": {
                                                    "type": "string",
                                                    "description": (
                                                        "tmux window id, for "
                                                        "example @3."
                                                    ),
                                                },
                                                "label": {
                                                    "type": "string",
                                                    "description": "Visible window label (same as name).",
                                                },
                                                "mute_key": {
                                                    "type": "string",
                                                    "description": (
                                                        "Stable window key "
                                                        "(host:session:name, "
                                                        "hashed when names "
                                                        "are hidden)."
                                                    ),
                                                },
                                                "muted": {
                                                    "type": "boolean",
                                                    "description": "Whether the window is muted.",
                                                },
                                                "light": {
                                                    "type": "string",
                                                    "enum": list(WINDOW_COLOURS),
                                                    "description": (
                                                        "Window summary "
                                                        "colour: verde when "
                                                        "any pane works, "
                                                        "ambar when any is "
                                                        "for review, gris "
                                                        "otherwise. Not the "
                                                        "per-pane light."
                                                    ),
                                                },
                                                "activity": {
                                                    "type": "string",
                                                    "enum": list(WINDOW_COLOURS),
                                                    "description": (
                                                        "Alias of the window "
                                                        "light: a summary "
                                                        "colour "
                                                        "(verde|ambar|gris), "
                                                        "unlike the per-pane "
                                                        "activity "
                                                        "(trabajando|quieto|"
                                                        "muerto)."
                                                    ),
                                                },
                                                "needs": {
                                                    "type": "integer",
                                                    "description": (
                                                        "Panes with attention "
                                                        "te_necesita."
                                                    ),
                                                },
                                                "review": {
                                                    "type": "integer",
                                                    "description": (
                                                        "Panes with attention "
                                                        "para_revisar."
                                                    ),
                                                },
                                                "dots": {
                                                    "type": "array",
                                                    "description": (
                                                        "Per-pane lights in "
                                                        "pane index order."
                                                    ),
                                                    "items": {
                                                        "type": "string",
                                                        "enum": list(LIGHTS),
                                                    },
                                                },
                                                "summary": {
                                                    "type": "string",
                                                    "description": (
                                                        "Stored window "
                                                        "summary; empty when "
                                                        "there is none."
                                                    ),
                                                },
                                                "summary_age_s": {
                                                    "type": nullable_int,
                                                    "description": (
                                                        "Seconds since the "
                                                        "summary was "
                                                        "generated, or null."
                                                    ),
                                                },
                                                "summary_updated_at": {
                                                    "type": _nullable("number"),
                                                    "description": (
                                                        "Epoch seconds of "
                                                        "the last summary "
                                                        "regeneration, or "
                                                        "null when there is "
                                                        "no summary yet."
                                                    ),
                                                },
                                                "summary_revision": {
                                                    "type": "integer",
                                                    "description": (
                                                        "Monotonic counter "
                                                        "incremented on "
                                                        "every regeneration "
                                                        "of this window's "
                                                        "summary; 0 before "
                                                        "the first one."
                                                    ),
                                                },
                                                "summary_pane_ids": {
                                                    "type": "array",
                                                    "description": (
                                                        "Pane keys covered "
                                                        "by the stored "
                                                        "summary, in tmux "
                                                        "index order."
                                                    ),
                                                    "items": {
                                                        "type": "string",
                                                    },
                                                },
                                                "summary_bullets": {
                                                    "type": "array",
                                                    "description": (
                                                        "At most four "
                                                        "short bullets, one "
                                                        "per relevant pane, "
                                                        "headed by its "
                                                        "role_label when set."
                                                    ),
                                                    "items": {
                                                        "type": "string",
                                                    },
                                                },
                                                "summary_full": {
                                                    "type": "string",
                                                    "description": (
                                                        "Longer summary text "
                                                        "(up to 400 "
                                                        "characters); empty "
                                                        "when there is none."
                                                    ),
                                                },
                                                "summary_pending": {
                                                    "type": "boolean",
                                                    "description": (
                                                        "True when the window "
                                                        "has a real phrase, "
                                                        "detail or light "
                                                        "change not yet in "
                                                        "the summary, a "
                                                        "regeneration in "
                                                        "flight or a failed "
                                                        "last attempt, or "
                                                        "when there is no "
                                                        "summary yet."
                                                    ),
                                                },
                                                "summary_error": {
                                                    "type": _nullable("string"),
                                                    "description": (
                                                        "Last summary "
                                                        "generation error, "
                                                        "or null when none."
                                                    ),
                                                },
                                                "highlights": {
                                                    "type": "array",
                                                    "description": (
                                                        "Deterministic "
                                                        "per-pane highlights "
                                                        "computed on every "
                                                        "read, most severe "
                                                        "light first."
                                                    ),
                                                    "items": {
                                                        "type": "object",
                                                        "required": [
                                                            "key", "pane_id",
                                                            "tmux_id", "light",
                                                            "role_label",
                                                            "phrase",
                                                            "phrase_age_s",
                                                        ],
                                                        "properties": {
                                                            "key": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Pane key."
                                                                ),
                                                            },
                                                            "pane_id": {
                                                                "type": "string",
                                                                "description": (
                                                                    "tmux pane "
                                                                    "id."
                                                                ),
                                                            },
                                                            "tmux_id": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Display "
                                                                    "pane number "
                                                                    "window.pane."
                                                                ),
                                                            },
                                                            "light": {
                                                                "type": "string",
                                                                "enum": list(LIGHTS),
                                                                "description": (
                                                                    "Pane light."
                                                                ),
                                                            },
                                                            "role_label": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Optional "
                                                                    "@rol label, "
                                                                    "masked and "
                                                                    "redacted."
                                                                ),
                                                            },
                                                            "phrase": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Pane "
                                                                    "phrase, "
                                                                    "masked and "
                                                                    "redacted."
                                                                ),
                                                            },
                                                            "phrase_age_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "phrase was "
                                                                    "generated, "
                                                                    "or null."
                                                                ),
                                                            },
                                                        },
                                                    },
                                                },
                                                "last_activity": {
                                                    "type": ["object", "null"],
                                                    "description": (
                                                        "Most recently "
                                                        "changed pane of the "
                                                        "window, or null."
                                                    ),
                                                    "required": [
                                                        "key", "command",
                                                        "changed_ago_s",
                                                        "phrase",
                                                    ],
                                                    "properties": {
                                                        "key": {
                                                            "type": "string",
                                                            "description": "Pane key.",
                                                        },
                                                        "command": {
                                                            "type": "string",
                                                            "description": "Pane command.",
                                                        },
                                                        "changed_ago_s": {
                                                            "type": "integer",
                                                            "description": (
                                                                "Seconds "
                                                                "since its "
                                                                "screen last "
                                                                "changed."
                                                            ),
                                                        },
                                                        "phrase": {
                                                            "type": "string",
                                                            "description": "Redacted pane phrase.",
                                                        },
                                                    },
                                                },
                                                "panes": {
                                                    "type": "array",
                                                    "description": "Panes of the window in index order.",
                                                    "items": {
                                                        "type": "object",
                                                        "required": [
                                                            "key", "pane_id",
                                                            "index",
                                                            "tmux_id", "top",
                                                            "left", "command",
                                                            "category",
                                                            "project",
                                                            "location",
                                                            "detail",
                                                            "state",
                                                            "activity",
                                                            "attention",
                                                            "typing", "light",
                                                            "reason",
                                                            "reasons",
                                                            "provider",
                                                            "state_since_s",
                                                            "finished_ago_s",
                                                            "seen",
                                                            "changed_ago_s",
                                                            "unchanged_since_s",
                                                            "role_label",
                                                            "phrase",
                                                            "phrase_age_s",
                                                            "phrase_error",
                                                            "private", "agent",
                                                        ],
                                                        "properties": {
                                                            "key": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Stable "
                                                                    "pane key "
                                                                    "<host>/<pane_id>."
                                                                ),
                                                            },
                                                            "pane_id": {
                                                                "type": "string",
                                                                "description": (
                                                                    "tmux pane "
                                                                    "id, for "
                                                                    "example %35."
                                                                ),
                                                            },
                                                            "index": {
                                                                "type": "integer",
                                                                "description": (
                                                                    "tmux pane "
                                                                    "index in the "
                                                                    "window."
                                                                ),
                                                            },
                                                            "tmux_id": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Display "
                                                                    "pane number "
                                                                    "window.pane."
                                                                ),
                                                            },
                                                            "top": {
                                                                "type": "integer",
                                                                "description": (
                                                                    "Visual row "
                                                                    "in the "
                                                                    "window."
                                                                ),
                                                            },
                                                            "left": {
                                                                "type": "integer",
                                                                "description": (
                                                                    "Visual "
                                                                    "column in "
                                                                    "the window."
                                                                ),
                                                            },
                                                            "command": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Pane "
                                                                    "current "
                                                                    "command."
                                                                ),
                                                            },
                                                            "category": {
                                                                "type": "string",
                                                                "enum": list(CATEGORIES),
                                                                "description": (
                                                                    "Pane "
                                                                    "category "
                                                                    "(programmatic, "
                                                                    "optionally "
                                                                    "corrected by "
                                                                    "the LLM)."
                                                                ),
                                                            },
                                                            "project": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Project "
                                                                    "folder name "
                                                                    "(masked "
                                                                    "under "
                                                                    "hide_project_names)."
                                                                ),
                                                            },
                                                            "location": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Readable "
                                                                    "place the "
                                                                    "pane stands "
                                                                    "in."
                                                                ),
                                                            },
                                                            "detail": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Concrete "
                                                                    "detail from "
                                                                    "the LLM, "
                                                                    "redacted."
                                                                ),
                                                            },
                                                            "state": {
                                                                "type": "string",
                                                                "enum": list(STATES),
                                                                "description": (
                                                                    "Programmatic "
                                                                    "state from "
                                                                    "the signals "
                                                                    "(no LLM)."
                                                                ),
                                                            },
                                                            "activity": {
                                                                "type": "string",
                                                                "enum": [
                                                                    ACT_WORKING,
                                                                    ACT_IDLE,
                                                                    ACT_DEAD,
                                                                ],
                                                                "description": (
                                                                    "Pane "
                                                                    "activity axis "
                                                                    "(trabajando|"
                                                                    "quieto|muerto); "
                                                                    "unlike the "
                                                                    "window "
                                                                    "activity, "
                                                                    "which is a "
                                                                    "summary "
                                                                    "colour."
                                                                ),
                                                            },
                                                            "attention": {
                                                                "type": "string",
                                                                "enum": [
                                                                    ATT_NEEDS,
                                                                    ATT_REVIEW,
                                                                    ATT_NONE,
                                                                ],
                                                                "description": (
                                                                    "Pane "
                                                                    "attention "
                                                                    "axis."
                                                                ),
                                                            },
                                                            "typing": {
                                                                "type": "boolean",
                                                                "description": (
                                                                    "True "
                                                                    "while the "
                                                                    "user is "
                                                                    "typing in "
                                                                    "the pane."
                                                                ),
                                                            },
                                                            "light": {
                                                                "type": "string",
                                                                "enum": list(LIGHTS),
                                                                "description": (
                                                                    "Combined "
                                                                    "pane light "
                                                                    "from the "
                                                                    "attention "
                                                                    "tracker."
                                                                ),
                                                            },
                                                            "reason": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Redacted "
                                                                    "reason text "
                                                                    "for the "
                                                                    "current "
                                                                    "state."
                                                                ),
                                                            },
                                                            "reasons": {
                                                                "type": "array",
                                                                "description": (
                                                                    "Short "
                                                                    "signal "
                                                                    "reason "
                                                                    "chips."
                                                                ),
                                                                "items": {
                                                                    "type": "string",
                                                                },
                                                            },
                                                            "provider": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Agent "
                                                                    "provider "
                                                                    "named by "
                                                                    "the pattern "
                                                                    "registry, "
                                                                    "empty when "
                                                                    "none."
                                                                ),
                                                            },
                                                            "state_since_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "pane light "
                                                                    "last "
                                                                    "changed; "
                                                                    "null "
                                                                    "without "
                                                                    "attention "
                                                                    "data."
                                                                ),
                                                            },
                                                            "finished_ago_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "last "
                                                                    "finished "
                                                                    "turn, or "
                                                                    "null."
                                                                ),
                                                            },
                                                            "seen": {
                                                                "type": "boolean",
                                                                "description": (
                                                                    "Whether "
                                                                    "the "
                                                                    "finished "
                                                                    "turn was "
                                                                    "marked "
                                                                    "seen."
                                                                ),
                                                            },
                                                            "changed_ago_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "screen "
                                                                    "last "
                                                                    "changed; "
                                                                    "null when "
                                                                    "it never "
                                                                    "changed "
                                                                    "since "
                                                                    "start."
                                                                ),
                                                            },
                                                            "unchanged_since_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "pane was "
                                                                    "first seen "
                                                                    "with its "
                                                                    "current "
                                                                    "unchanged "
                                                                    "screen, or "
                                                                    "null."
                                                                ),
                                                            },
                                                            "role_label": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Optional "
                                                                    "visible "
                                                                    "label from "
                                                                    "the tmux "
                                                                    "user option "
                                                                    "@rol; "
                                                                    "empty "
                                                                    "when "
                                                                    "unset."
                                                                ),
                                                            },
                                                            "phrase": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Redacted "
                                                                    "LLM phrase "
                                                                    "for the "
                                                                    "pane; "
                                                                    "empty when "
                                                                    "none."
                                                                ),
                                                            },
                                                            "phrase_age_s": {
                                                                "type": nullable_int,
                                                                "description": (
                                                                    "Seconds "
                                                                    "since the "
                                                                    "phrase was "
                                                                    "generated, "
                                                                    "or null."
                                                                ),
                                                            },
                                                            "phrase_error": {
                                                                "type": "string",
                                                                "description": (
                                                                    "Last "
                                                                    "phrase "
                                                                    "refresh "
                                                                    "error, "
                                                                    "empty when "
                                                                    "none."
                                                                ),
                                                            },
                                                            "private": {
                                                                "type": "boolean",
                                                                "description": (
                                                                    "True "
                                                                    "when the "
                                                                    "pane is "
                                                                    "hidden by "
                                                                    "the "
                                                                    "privacy "
                                                                    "list."
                                                                ),
                                                            },
                                                            "agent": {
                                                                "type": [
                                                                    "object",
                                                                    "null",
                                                                ],
                                                                "description": (
                                                                    "Mapped "
                                                                    "agent "
                                                                    "session, "
                                                                    "or null."
                                                                ),
                                                                "required": [
                                                                    "provider",
                                                                    "session_id",
                                                                    "name",
                                                                    "status",
                                                                    "confidence",
                                                                    "last_event_ago_s",
                                                                    "url",
                                                                ],
                                                                "properties": {
                                                                    "provider": {
                                                                        "type": "string",
                                                                        "description": (
                                                                            "Agent "
                                                                            "provider "
                                                                            "name."
                                                                        ),
                                                                    },
                                                                    "session_id": {
                                                                        "type": "string",
                                                                        "description": (
                                                                            "MoolMesh "
                                                                            "session id."
                                                                        ),
                                                                    },
                                                                    "name": {
                                                                        "type": "string",
                                                                        "description": (
                                                                            "Session "
                                                                            "display "
                                                                            "name."
                                                                        ),
                                                                    },
                                                                    "status": {
                                                                        "type": "string",
                                                                        "description": (
                                                                            "Agent-"
                                                                            "reported "
                                                                            "status "
                                                                            "word."
                                                                        ),
                                                                    },
                                                                    "confidence": {
                                                                        "type": "string",
                                                                        "enum": list(CONFIDENCE),
                                                                        "description": (
                                                                            "Mapping "
                                                                            "confidence."
                                                                        ),
                                                                    },
                                                                    "last_event_ago_s": {
                                                                        "type": nullable_int,
                                                                        "description": (
                                                                            "Seconds "
                                                                            "since "
                                                                            "the "
                                                                            "session's "
                                                                            "last "
                                                                            "event, "
                                                                            "or null."
                                                                        ),
                                                                    },
                                                                    "url": {
                                                                        "type": "string",
                                                                        "description": (
                                                                            "Link to "
                                                                            "the "
                                                                            "session "
                                                                            "view."
                                                                        ),
                                                                    },
                                                                },
                                                            },
                                                        },
                                                    },
                                                },
                                            },
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    }
