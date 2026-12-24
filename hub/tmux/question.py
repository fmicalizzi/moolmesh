"""Does an agent's last message end with a question for the user?

Cheap, explainable rules over the **last paragraph** of the agent's last
message (a question in the middle of the text is rhetorical and does not
count):

- ``strong``: numbered options to pick from, or a phrase that asks the user
  for a decision ("¿autorizo…?", "¿querés que…?", "should I…?", "elegí…");
- ``weak``: the paragraph only ends with a question mark.

A strong question turns the pane red at once; a weak one too, unless the LLM,
asked in the same phrase call, says it is not a question for the user. When
in doubt, red. The patterns come from the tmux patterns registry
(``[question]`` in ``patterns_default.toml``) and can be extended there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

STRONG = "fuerte"
WEAK = "debil"

DEFAULT_ASKS = [
    r"¿\s*(autorizo|autoriz[aá]s|quer[eé]s que|quieres que|prefer[ií]s|prefieres|"
    r"sigo|seguimos|contin[uú]o|avanzo|lo hago|procedo|confirm[aá]s|apruebo|"
    r"cu[aá]l (prefer|eleg)|qu[eé] opci[oó]n)",
    r"\b(eleg[ií]|elige|decime|dime) (cu[aá]l|qu[eé]|si)\b",
    r"\b(should i|shall i|do you want me to|would you like me to|"
    r"want me to|which (option|one) (do|would) you|can i proceed|"
    r"may i proceed|ok to proceed|let me know (which|if you want))\b",
]
DEFAULT_OPTIONS = r"^\s*(\(?[1-9][.)]|[a-d][.)]|[-*•]\s*\(?[1-9][.)])\s+\S"


@dataclass
class QuestionRules:
    asks: list[re.Pattern] = field(default_factory=list)
    options: re.Pattern | None = None
    min_options: int = 2

    @classmethod
    def from_patterns(cls, asks: list[str] | None = None,
                      options: str | None = None,
                      min_options: int = 2) -> "QuestionRules":
        compiled = []
        for pattern in (asks if asks is not None else DEFAULT_ASKS):
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE))
            except re.error:
                continue
        try:
            opts = re.compile(options or DEFAULT_OPTIONS, re.IGNORECASE)
        except re.error:
            opts = re.compile(DEFAULT_OPTIONS, re.IGNORECASE)
        return cls(asks=compiled, options=opts, min_options=min_options)


_DEFAULT = QuestionRules.from_patterns()


def last_paragraph(text: str) -> str:
    """The last block of non-empty lines (a paragraph or an options list)."""
    lines = (text or "").rstrip().splitlines()
    block: list[str] = []
    for line in reversed(lines):
        if not line.strip():
            if block:
                break
            continue
        block.append(line)
    return "\n".join(reversed(block))


def _tail_block(text: str, rules: QuestionRules | None = None) -> str:
    """The last paragraph, plus the one before it when the last one is an
    options list (the question usually sits just above the options)."""
    lines = (text or "").rstrip().splitlines()
    blocks: list[list[str]] = [[]]
    for line in reversed(lines):
        if not line.strip():
            if blocks[-1]:
                blocks.append([])
            continue
        blocks[-1].append(line)
    blocks = [list(reversed(b)) for b in blocks if b]
    if not blocks:
        return ""
    tail = blocks[0]
    options = (rules or _DEFAULT).options
    if len(blocks) > 1 and options is not None and options.search(tail[0]):
        tail = blocks[1] + tail
    return "\n".join(tail)


def classify(text: str, rules: QuestionRules | None = None) -> str | None:
    """``"fuerte"``, ``"debil"`` or ``None`` for the end of ``text``."""
    rules = rules or _DEFAULT
    tail = _tail_block(text, rules)
    if not tail.strip():
        return None
    lines = [line for line in tail.splitlines() if line.strip()]
    if rules.options is not None:
        options = sum(1 for line in lines if rules.options.search(line))
        if options >= rules.min_options and ("?" in tail or any(
                ask.search(tail) for ask in rules.asks)):
            return STRONG
    if any(ask.search(tail) for ask in rules.asks):
        return STRONG
    if tail.rstrip().rstrip("*_`)\"'»”").rstrip().endswith("?"):
        return WEAK
    return None


_registry_cache: tuple[object, QuestionRules] | None = None


def registry_rules() -> QuestionRules:
    """Rules from the tmux patterns registry (``[question]``), cached per
    loaded registry; the built-in defaults if the registry has none."""
    global _registry_cache
    from hub.tmux.patterns import load_patterns
    patterns = load_patterns()
    if _registry_cache is not None and _registry_cache[0] is patterns:
        return _registry_cache[1]
    asks = list(getattr(patterns, "question_asks", ()) or ()) or None
    options = (list(getattr(patterns, "question_options", ()) or ()) or [None])[0]
    rules = QuestionRules.from_patterns(asks, options)
    _registry_cache = (patterns, rules)
    return rules
