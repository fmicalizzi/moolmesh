"""Code Timeline's "Hoy ↻" button loads today, not yesterday (#4)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "hub" / "dashboard" / "static"


def _js_function(raw: str, name: str) -> str:
    start = raw.index("function " + name + "(")
    opening = raw.index("{", start)
    depth = 0
    for idx in range(opening, len(raw)):
        if raw[idx] == "{":
            depth += 1
        elif raw[idx] == "}":
            depth -= 1
            if depth == 0:
                return raw[start:idx + 1]
    raise AssertionError(f"unterminated function {name}")


def test_navigate_today_loads_today_not_yesterday():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    raw = (STATIC / "timeline.html").read_text(encoding="utf-8")
    functions = "\n".join(
        _js_function(raw, name)
        for name in ("getToday", "getYesterday", "toLocalDateStr",
                     "getCurrentDate", "navigateToday")
    )
    harness = """
let selectedDate = null;
const elements = {
  digestDateNav: { value: '' },
  dateSelect: { value: '' },
};
const document = { getElementById: (id) => elements[id] };
function loadAllData() {}
function loadDigestHistory() {}
""" + functions + """
navigateToday();
const today = getToday();
const out = {
  selectedDate,
  currentDate: getCurrentDate(),
  dateSelect: elements.dateSelect.value,
  digestDateNav: elements.digestDateNav.value,
  today,
};
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run([node, "-e", harness], capture_output=True,
                            text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["selectedDate"] == out["today"]
    assert out["currentDate"] == out["today"]
    assert out["dateSelect"] == out["today"]
    assert out["digestDateNav"] == out["today"]
