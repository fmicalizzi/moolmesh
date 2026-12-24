"""Static and end-to-end XSS-escaping guards for the dashboard pages (#170)."""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "hub" / "dashboard" / "static"
PAGES = ("timeline.html", "dashboard.html", "analytics.html",
         "portfolio.html", "projects.html")
HELPER_BY_PAGE = {
    "timeline.html": "escapeHtml",
    "dashboard.html": "esc",
    "analytics.html": "esc",
    "portfolio.html": "esc",
    "projects.html": "escapeHtml",
}


def _text(page: str) -> str:
    return (STATIC / page).read_text(encoding="utf-8")


def _js_function(raw: str, name: str) -> str:
    """Return the full source of ``function <name>(...) { ... }``."""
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


@pytest.mark.parametrize("page", PAGES)
def test_static_page_escape_helper_escapes_all_five_chars(page):
    """Every page has an escape helper covering & < > \" '."""
    helper = _js_function(_text(page), HELPER_BY_PAGE[page])
    for entity in ("&amp;", "&lt;", "&gt;", "&quot;"):
        assert entity in helper, f"{page}: helper does not emit {entity}"
    assert "&#39;" in helper or "&#x27;" in helper, f"{page}: helper does not escape '"
    # A textContent-based div trick does not escape quotes; explicit replacement is required.
    assert "textContent" not in helper, f"{page}: helper relies on textContent, quotes stay raw"


def test_timeline_render_markdown_escapes_first():
    """renderMarkdown() must escapeHTML(text) before applying Markdown regexes."""
    body = _js_function(_text("timeline.html"), "renderMarkdown")
    assert re.search(r"return\s+escapeHtml\s*\(\s*text\s*\)", body), body
    assert body.index("escapeHtml(text)") < body.index(".replace(")
    assert not re.search(r"\btext\s*\.replace", body)


def test_timeline_digest_renders_go_through_render_markdown():
    raw = _text("timeline.html")
    assert raw.count(".innerHTML = renderMarkdown(content)") >= 2
    assert ".innerHTML = content" not in raw


@pytest.mark.parametrize("page", PAGES)
def test_static_page_never_assigns_known_risky_fields_raw(page):
    """Known untrusted fields reaching innerHTML must pass through the helper."""
    raw = _text(page)
    helper = HELPER_BY_PAGE[page]
    risky = ("title", "author", "project", "project_label", "cwd", "file_path",
             "branch", "message", "name", "label", "summary")
    for field in risky:
        for m in re.finditer(r"\$\{\s*([A-Za-z_][\w.]*)\." + field + r"\s*\}",
                             raw):
            expr = m.group(1) + "." + field
            assert f"{helper}({expr}" in raw, (
                f"{page}: {expr} interpolated without {helper}()")


def test_render_markdown_escapes_payloads_in_node(tmp_path):
    """Execute renderMarkdown + escapeHtml extracted from timeline.html."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    raw = _text("timeline.html")
    js = "\n".join([
        _js_function(raw, "escapeHtml"),
        _js_function(raw, "renderMarkdown"),
    ])
    payloads = [
        "<img src=x onerror=alert(1)>",
        "<script>alert(1)</script>",
        '"',
        "'",
        "# <img src=x onerror=alert(1)>",
        "**<script>alert(1)</script>**",
        '" onmouseover="alert(1)',
    ]
    driver = (
        "const fs = require('fs');\n"
        + js
        + "\nconst payloads = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        + "const out = payloads.map(p => renderMarkdown(p));\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    script = tmp_path / "render.js"
    script.write_text(driver, encoding="utf-8")
    proc = subprocess.run(
        [node, str(script)],
        input=json.dumps(payloads),
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    outputs = json.loads(proc.stdout)
    for payload, out in zip(payloads, outputs):
        assert "<img" not in out
        assert "<script" not in out
        if payload == '"':
            assert out == "&quot;"
        if payload == "'":
            assert out == "&#39;"
    assert "&lt;img src=x onerror=alert(1)&gt;" in outputs[0]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in outputs[1]
    assert "&lt;img src=x onerror=alert(1)&gt;" in outputs[4]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in outputs[5]
    assert "&quot;" in outputs[6]


@pytest.fixture
def utc_tz():
    prior = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        yield
    finally:
        if prior is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = prior
        if hasattr(time, "tzset"):
            time.tzset()


def _get(port: int, path: str) -> dict:
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode())


@pytest.mark.parametrize("period,date", [("daily", "2026-05-06"),
                                         ("weekly", "2026-05-04")])
def test_digest_api_returns_raw_title(tmp_path, monkeypatch, utc_tz, period, date):
    """The digest API returns the raw title; escaping is the client's job."""
    from hub.cache.git_store import GitStore
    from hub.config import RepoConfig
    import hub.config as config_mod
    from hub.dashboard.server import DashboardServer
    from hub.digests.engine import DigestEngine

    monkeypatch.setattr(config_mod, "CONFIG_PATH", tmp_path / "missing-config.toml")
    store = GitStore(tmp_path / "github.db")
    repo_id = store.register_repo(RepoConfig(
        path="/tmp/widget-services", remote_url="github.com/acme/widget-services",
        owner="acme", repo="widget-services",
        added_at="2026-05-01T00:00:00",
    ))
    title = '<img src=x onerror=alert(1)> "quoted"'
    store.store_commits(repo_id, [{
        "sha": "c1", "author_name": "Alice", "author_email": "a@example.com",
        "timestamp": "2026-05-06T10:00:00", "message": "feat: widget",
    }])
    store.upsert_issues(repo_id, [{
        "number": 7, "title": title, "state": "closed", "author": "someone",
        "assignees": "[]", "labels": "[]",
        "created_at": "2026-05-06T09:00:00",
        "updated_at": "2026-05-06T12:00:00",
        "closed_at": None, "is_pull_request": 1, "pr_state": "merged",
        "pr_merged_at": "2026-05-06T12:00:00",
    }])

    srv = DashboardServer(host="127.0.0.1", port=0)
    srv.git_store = store
    srv.digest_engine = DigestEngine(store, ollama_client=None)
    handler = srv._make_handler()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        data = _get(port, f"/api/timeline/digest?repo_id={repo_id}"
                          f"&date={date}&period={period}")
    finally:
        httpd.shutdown()
        store.close()

    assert title in data["text"]
    assert "&lt;img" not in data["text"]
    assert "&quot;" not in data["text"]
