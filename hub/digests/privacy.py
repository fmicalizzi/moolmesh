"""Prompt privacy: mask repo identifiers or restrict real names to locals."""
from __future__ import annotations

import re

from hub.config import masked_label


def client_is_local(client) -> bool:
    return getattr(client, "is_local", False) is True


def should_mask_prompt(hide_project_names: bool, client) -> bool:
    return bool(hide_project_names) or not client_is_local(client)


def mask_repo_label(repo_name: str, mask: bool) -> str:
    return masked_label(repo_name, True) if mask else repo_name


def mask_repo_text(text: str, repo_name: str) -> str:
    if not text or not repo_name:
        return text
    tokens = [repo_name]
    owner, sep, repo = repo_name.partition("/")
    if sep:
        if owner:
            tokens.append(owner)
        if repo:
            tokens.append(repo)
    for token in sorted({t for t in tokens if t}, key=len, reverse=True):
        replacement = masked_label(token, True)
        pattern = (r"(?<![A-Za-z0-9_])" + re.escape(token)
                   + r"(?![A-Za-z0-9_])")
        text = re.sub(pattern, lambda _m, r=replacement: r, text,
                      flags=re.IGNORECASE)
    return text
