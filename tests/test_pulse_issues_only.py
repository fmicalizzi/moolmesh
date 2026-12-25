"""Project Pulse: /api/github/issues lists issues only, never PRs."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request

import pytest

from hub.cache.git_store import GitStore
from hub.config import RepoConfig
from hub.dashboard.server import DashboardServer


def _get(port, path):
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(urllib.request.Request(url), timeout=5) as resp:
        return json.loads(resp.read().decode())


@pytest.fixture
def server_with_issues_and_prs(tmp_path):
    store = GitStore(db_path=tmp_path / "github.db")
    store.register_repo(RepoConfig(
        path="/Users/u/work/acme/widget",
        remote_url="github.com/acme/widget",
        owner="acme", repo="widget",
        added_at="2026-10-01T10:00:00",
        github_enabled=True,
    ))
    store.upsert_issues(1, [
        {"number": 1, "title": "Issue open", "state": "open",
         "created_at": "2026-10-19T12:00:00Z",
         "updated_at": "2026-10-19T12:00:00Z", "is_pull_request": 0},
        {"number": 2, "title": "PR open", "state": "open",
         "created_at": "2026-10-20T12:00:00Z",
         "updated_at": "2026-10-20T12:00:00Z",
         "is_pull_request": 1, "pr_state": "review"},
        {"number": 3, "title": "Issue closed", "state": "closed",
         "created_at": "2026-10-18T12:00:00Z",
         "closed_at": "2026-10-19T08:00:00Z",
         "updated_at": "2026-10-19T08:00:00Z", "is_pull_request": 0},
        {"number": 4, "title": "PR merged", "state": "closed",
         "created_at": "2026-10-17T12:00:00Z",
         "closed_at": "2026-10-18T08:00:00Z",
         "updated_at": "2026-10-18T08:00:00Z",
         "is_pull_request": 1, "pr_state": "merged"},
    ])
    srv = DashboardServer(host="127.0.0.1", port=0)
    srv.git_store = store
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), srv._make_handler())
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield port
    httpd.shutdown()
    httpd.server_close()
    store.close()


def test_issues_endpoint_excludes_open_pull_requests(server_with_issues_and_prs):
    port = server_with_issues_and_prs
    data = _get(port, "/api/github/issues?repo_id=1&state=open")
    assert [i["number"] for i in data] == [1]
    assert all(not i["is_pull_request"] for i in data)


def test_issues_endpoint_excludes_pull_requests_without_state(server_with_issues_and_prs):
    port = server_with_issues_and_prs
    data = _get(port, "/api/github/issues?repo_id=1")
    assert [i["number"] for i in data] == [1, 3]
    assert all(not i["is_pull_request"] for i in data)
