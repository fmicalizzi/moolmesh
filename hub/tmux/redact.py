"""Redaction of credentials before a screen capture is stored or sent anywhere."""
from __future__ import annotations

import re

REDACTED = "[REDACTADO]"

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?"
    r"(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
)
_JWT_RE = re.compile(r"(?<![\w-])eyJ[\w-]+\.[\w-]+\.[\w-]+")
_PROVIDER_KEY_RE = re.compile(
    r"(?:\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}))"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)\S{8,}")
_ENV_LINE_RE = re.compile(
    r"(?im)^([ \t]*(?:export[ \t]+)?"
    r"(?=[A-Za-z0-9_.-]*(?:KEY|TOKEN|SECRET|PASSWORD|PASS))"
    r"[A-Za-z_][A-Za-z0-9_.-]*)"
    r"([ \t]*[=:][ \t]*)(.*)$"
)
_ENV_ASSIGN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])"
    r"((?:export[ \t]+)?"
    r"(?=[A-Za-z0-9_.-]*(?:KEY|TOKEN|SECRET|PASSWORD|PASS)\b)"
    r"[A-Za-z_][A-Za-z0-9_.-]*)"
    r"([ \t]*[=:][ \t]*)([^\s,;]+)"
)
_LONG_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9+/=_-])([A-Za-z0-9+/=_-]{32,})(?![A-Za-z0-9+/=_-])"
)


def _redact_long_token(match: re.Match[str]) -> str:
    token = match.group(1)
    if token.startswith(("/", ".", "~")):
        return token
    if any(ch.isalpha() for ch in token) and any(ch.isdigit() for ch in token):
        return REDACTED
    return token


def redact(text: str) -> str:
    """Replace credentials in ``text`` with ``[REDACTADO]``."""
    if not text:
        return text
    out = _PRIVATE_KEY_RE.sub(REDACTED, text)
    out = _JWT_RE.sub(REDACTED, out)
    out = _PROVIDER_KEY_RE.sub(REDACTED, out)
    out = _BEARER_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _ENV_LINE_RE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, out)
    out = _ENV_ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, out)
    out = _LONG_TOKEN_RE.sub(_redact_long_token, out)
    return out
