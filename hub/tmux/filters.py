"""Filters for the ``/api/tmux`` document, shared by HTTP and the MCP tool."""
from __future__ import annotations

from urllib.parse import parse_qsl

from hub.tmux.model import LIGHTS, LIGHT_AMBER, LIGHT_RED

FILTER_PARAMS = ("light", "attention", "host")
_ATTENTION_ACCEPTED = ("1", "true", "0", "false")
_ATTENTION_TRUE = ("1", "true")


def _error(message: str, param: str, accepted) -> dict:
    return {"error": message, "param": param, "accepted": list(accepted)}


def _accepted_for(key: str, hosts: list[str]) -> list:
    if key == "light":
        return list(LIGHTS)
    if key == "attention":
        return list(_ATTENTION_ACCEPTED)
    if key == "host":
        return list(hosts)
    return list(FILTER_PARAMS)


def parse_tmux_filter(query: str,
                      known_hosts) -> tuple[dict | None, dict | None]:
    """Parse ``light``, ``attention`` and ``host`` from a query string.

    Returns ``(filter_dict, None)`` on success (``filter_dict`` is ``None``
    when the query carries no parameters), or ``(None, error_dict)`` when a
    parameter is unknown, repeated with conflicting values, or has an invalid
    value or unknown host. ``error_dict`` carries ``error``, ``param`` and
    ``accepted`` for a 400 response.
    """
    hosts: list[str] = []
    for host in known_hosts or ():
        if isinstance(host, str) and host not in hosts:
            hosts.append(host)
    pairs = parse_qsl((query or "").lstrip("?"), keep_blank_values=True)
    if not pairs:
        return None, None
    for key, _value in pairs:
        if key not in FILTER_PARAMS:
            return None, _error(
                f"unknown query parameter '{key}'; accepted: "
                f"{', '.join(FILTER_PARAMS)}",
                key, FILTER_PARAMS)
    values_by_key: dict[str, list[str]] = {}
    for key, value in pairs:
        values_by_key.setdefault(key, []).append(value)
    result: dict = {}
    for key in FILTER_PARAMS:
        if key not in values_by_key:
            continue
        normalized: list = []
        for raw in values_by_key[key]:
            if key == "light":
                if raw not in LIGHTS:
                    return None, _error(
                        f"invalid value for 'light': '{raw}'; accepted: "
                        f"{', '.join(LIGHTS)}",
                        "light", _accepted_for("light", hosts))
                value: object = raw
            elif key == "attention":
                lowered = raw.strip().lower()
                if lowered not in _ATTENTION_ACCEPTED:
                    return None, _error(
                        "invalid value for 'attention': "
                        f"'{raw}'; accepted: 1, true, 0, false",
                        "attention", _accepted_for("attention", hosts))
                value = lowered in _ATTENTION_TRUE
            else:
                if raw not in hosts:
                    message = f"unknown host '{raw}'"
                    if hosts:
                        message += f"; accepted hosts: {', '.join(hosts)}"
                    else:
                        message += "; no hosts available"
                    return None, _error(
                        message, "host", _accepted_for("host", hosts))
                value = raw
            if value not in normalized:
                normalized.append(value)
        if len(normalized) > 1:
            return None, _error(
                f"conflicting values for repeated parameter '{key}'",
                key, _accepted_for(key, hosts))
        result[key] = normalized[0]
    return result, None


def filter_document(document: dict, light: str | None = None,
                    attention: bool = False, host: str | None = None, *,
                    prune_hosts: bool = True, recount: bool = False) -> dict:
    """Filter an ``/api/tmux`` document by pane light and host (AND).

    Windows and sessions left empty are pruned; hosts left empty are pruned
    unless ``prune_hosts`` is false. ``attention=True`` keeps only red/amber
    panes (the MCP ``only_attention`` semantics). ``recount=True`` replaces
    ``counts`` with the light counters of the kept panes; otherwise the
    global ``counts`` stay untouched.
    """
    def _keeps(pane: dict) -> bool:
        pane_light = pane.get("light")
        if light is not None and pane_light != light:
            return False
        if attention and pane_light not in (LIGHT_RED, LIGHT_AMBER):
            return False
        return True

    kept_counts = {key: 0 for key in LIGHTS}
    out_hosts = []
    for host_doc in document.get("hosts", []) or []:
        if host is not None and host_doc.get("host") != host:
            continue
        kept_sessions = []
        for session in host_doc.get("sessions", []) or []:
            kept_windows = []
            for window in session.get("windows", []) or []:
                panes = [pane for pane in (window.get("panes", []) or [])
                         if _keeps(pane)]
                if not panes:
                    continue
                if recount:
                    for pane in panes:
                        pane_light = pane.get("light")
                        if pane_light in kept_counts:
                            kept_counts[pane_light] += 1
                kept_windows.append({**window, "panes": panes})
            if kept_windows:
                kept_sessions.append({**session, "windows": kept_windows})
        if not kept_sessions and prune_hosts:
            continue
        out_hosts.append({**host_doc, "sessions": kept_sessions})
    result = {**document, "hosts": out_hosts}
    if recount:
        result["counts"] = kept_counts
    return result
