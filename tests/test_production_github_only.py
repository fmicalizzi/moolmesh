"""Production view with followed repos that have no local sessions (change 9).

Synthetic acme fixtures; isolated HOME via tests/conftest.py and config.toml.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import timezone
from pathlib import Path

import pytest

from hub.cache.git_store import GitStore
from hub.config import (
    RepoConfig, board_repo_config, remote_repo_config,
)


def _issue(number, *, state="open", created="2026-11-01T10:00:00",
           closed=None, is_pr=0, merged=None, author="alice",
           assignees="[]"):
    d = {
        "number": number, "title": f"Item {number}", "state": state,
        "author": author, "assignees": assignees, "labels": "[]",
        "created_at": created, "updated_at": closed or merged or created,
        "closed_at": closed, "is_pull_request": is_pr,
    }
    if is_pr:
        d.update(pr_merged_at=merged, pr_state="merged" if merged else "review",
                 pr_base_branch="", pr_head_branch="", pr_review_decision="")
    return d


def _code_repo(path="/Users/u/work/acme/widget-services") -> RepoConfig:
    return RepoConfig(path=path, remote_url="github.com/acme/widget-services",
                      owner="acme", repo="widget-services",
                      added_at="2026-10-01T00:00:00+00:00")


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    import hub.config as config_mod
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", path)

    def _set(text: str | None) -> None:
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
    return _set


def _github_db(tmp_path):
    gh = tmp_path / "github.db"
    store = GitStore(gh)
    rid = store.register_repo(remote_repo_config("acme/widgets"))
    store.upsert_issues(rid, [
        _issue(10, is_pr=1, state="closed", created="2026-10-30T10:00:00",
               merged="2026-11-02T10:00:00"),
        _issue(11, is_pr=1, state="closed", created="2026-08-01T10:00:00",
               merged="2026-08-02T10:00:00"),
        _issue(12, created="2026-11-01T10:00:00"),
    ])
    store.register_repo(remote_repo_config("acme/dormant"))
    board = store.register_repo(board_repo_config("acme/backlog"))
    store.upsert_issues(board, [
        _issue(1, state="open", created="2026-11-01T10:00:00"),
        _issue(2, state="closed", created="2026-10-01T10:00:00",
               closed="2026-11-03T10:00:00"),
    ])
    store.close()
    return str(gh)


def _run(tmp_path, gh, **kw):
    from hub.mcp_server import _portfolio_production
    days = kw.pop("days", 7)
    today = kw.pop("today", "2026-11-04")
    ev = tmp_path / "events.db"
    ws = tmp_path / "workspace.db"
    return _portfolio_production(
        str(ev), str(ws), days=days, today=today, hide=kw.pop("hide", False),
        github_db=gh, tz=timezone.utc, **kw)


class TestGithubOnlyProduction:
    def test_without_workspace_db_shows_followed_repos(self, tmp_path,
                                                       config_file):
        config_file(None)
        gh = _github_db(tmp_path)
        data = _run(tmp_path, gh)
        rows = {p["project_key"]: p for p in data["projects"]}
        widgets = rows["git_remote:github.com/acme/widgets"]
        assert widgets["sessions"] == 0 and widgets["active_days"] == 0
        assert widgets["days"] == {}
        assert widgets["merged_prs"] == 2
        assert widgets["merged_prs_window"] == 1
        assert widgets["open_issues"] == 1
        assert widgets["sessions_measurable"] is False
        assert widgets["sessions_basis"] == "no_local_sessions"
        assert widgets["project_label"] == "acme/widgets"
        assert widgets["no_clone"] is True and widgets["registered"] is True
        # A board repo (issues-only backlog) appears too, with real outcome.
        backlog = rows["git_remote:github.com/acme/backlog"]
        assert backlog["board"] is True
        assert backlog["open_issues"] == 1 and backlog["closed_issues"] == 1
        assert backlog["closed_issues_window"] == 1
        assert backlog["sessions_measurable"] is False
        # A followed repo with no cached GitHub data does not invent a row.
        assert "git_remote:github.com/acme/dormant" not in rows
        # Reading the production view must not create workspace.db.
        assert not (tmp_path / "workspace.db").exists()
        assert data["providers"] == []

    def test_dormant_repo_with_old_github_data_appears_honestly(
            self, tmp_path, config_file):
        config_file(None)
        gh = tmp_path / "github.db"
        store = GitStore(gh)
        rid = store.register_repo(remote_repo_config("acme/old"))
        store.upsert_issues(rid, [
            _issue(1, is_pr=1, state="closed", created="2026-08-01T10:00:00",
                   merged="2026-08-02T10:00:00")])
        store.close()
        data = _run(tmp_path, str(gh))
        row = data["projects"][0]
        assert row["merged_prs"] == 1 and row["merged_prs_window"] == 0
        assert row["last_day"] == "2026-08-02"
        assert row["sessions"] == 0 and row["sessions_measurable"] is False

    def test_code_repo_with_github_data_and_no_sessions_appears(
            self, tmp_path, config_file):
        config_file(None)
        gh = tmp_path / "github.db"
        store = GitStore(gh)
        rid = store.register_repo(_code_repo())
        store.upsert_issues(rid, [
            _issue(1, state="closed", created="2026-11-01T10:00:00",
                   closed="2026-11-02T10:00:00")])
        store.close()
        data = _run(tmp_path, str(gh))
        row = data["projects"][0]
        assert row["project_key"] == "git_remote:github.com/acme/widget-services"
        assert row["closed_issues"] == 1
        assert row["sessions_measurable"] is False

    def test_session_backed_rows_keep_their_exact_shape(self, tmp_path,
                                                         config_file):
        """Change 9 adds nothing to rows that do have local sessions."""
        config_file(None)
        from hub.cache.workspace_store import WorkspaceStore
        from hub.correlation.workspace_resolver import resolve_dir, resolve_path
        from hub.mcp_server import _portfolio_production
        repo = tmp_path / "acme-api"
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "config").write_text(
            '[remote "origin"]\n\turl = git@github.com:acme/api.git\n',
            encoding="utf-8")
        ws = WorkspaceStore(tmp_path / "workspace.db")
        key = resolve_dir(str(repo)).key
        with ws._lock:
            ws._upsert_workspace_locked(resolve_dir(str(repo)),
                                        "2026-01-01T00:00:00")
            wid = ws._conn.execute(
                "SELECT id FROM workspaces WHERE workspace_key=?",
                (key,)).fetchone()[0]
            ws._conn.execute(
                """INSERT OR REPLACE INTO workspace_classification
                   (workspace_id, category, subtype, role, project_key,
                    project_label, resolved_via, classified_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (wid, "A", "project", "project", "proj:acme", "acme", "self",
                 "2026-01-01T00:00:00"))
            ws._conn.commit()
        f = str(repo / "src" / "x.py")
        ws.record_attribution("sess1", "claude", f, resolve_path(f))
        with ws._lock:
            ws._conn.execute("UPDATE path_attributions SET activity_ts = ?",
                             ("2026-11-02T12:00:00+00:00",))
            ws._conn.commit()
        ws.close()
        gh = tmp_path / "github.db"
        store = GitStore(gh)
        rid = store.register_repo(RepoConfig(
            path=str(repo), remote_url="github.com/acme/api", owner="acme",
            repo="api", added_at="2026-01-01T00:00:00"))
        store.upsert_issues(rid, [
            _issue(1, is_pr=1, state="closed", created="2026-11-01T10:00:00",
                   merged="2026-11-02T10:00:00")])
        store.close()
        ev = tmp_path / "events.db"
        sqlite3.connect(ev).close()
        data = _portfolio_production(
            str(ev), str(tmp_path / "workspace.db"), days=7,
            today="2026-11-04", hide=False, github_db=str(gh),
            tz=timezone.utc)
        row = data["projects"][0]
        assert row["project_key"] == "proj:acme"
        assert row["sessions"] == 1
        assert "sessions_measurable" not in row
        assert "sessions_basis" not in row
        assert set(row) == {
            "project_key", "project_label", "sessions", "active_days",
            "deliverables", "merged_prs", "closed_issues", "open_issues",
            "merged_prs_window", "closed_issues_window", "last_day", "days",
            "outcome_complete", "outcome_since", "state", "has_remote",
            "registered", "board", "no_clone"}

    def test_hide_does_not_add_github_only_rows(self, tmp_path, config_file):
        config_file(None)
        from hub.cache.workspace_store import WorkspaceStore
        WorkspaceStore(tmp_path / "workspace.db").close()
        gh = _github_db(tmp_path)
        visible = _run(tmp_path, gh, hide=False)
        visible_keys = {p["project_key"] for p in visible["projects"]}
        assert "git_remote:github.com/acme/widgets" in visible_keys
        assert "git_remote:github.com/acme/backlog" in visible_keys
        hidden = _run(tmp_path, gh, hide=True)
        hidden_keys = {p["project_key"] for p in hidden["projects"]}
        # Only the remote-only repo with activity in the window (a 1.39.1 row).
        assert hidden_keys == {"git_remote:github.com/acme/widgets"}
        assert all("sessions_measurable" not in p
                   for p in hidden["projects"])

    def test_hide_matches_1391_legacy_row_exactly(self, tmp_path, config_file):
        """Equivalence with 1.39.1: the remote-only row keeps its exact
        shape and values, masked, without the change-9 marks."""
        config_file(None)
        from hub.cache.workspace_store import WorkspaceStore
        WorkspaceStore(tmp_path / "workspace.db").close()
        gh = _github_db(tmp_path)
        row = _run(tmp_path, gh, hide=True)["projects"][0]
        label = f"hidden:{__import__('hashlib').sha256(b'acme/widgets').hexdigest()[:16]}"
        assert row == {
            "project_key": "git_remote:github.com/acme/widgets",
            "project_label": label,
            "sessions": 0,
            "active_days": 0,
            "deliverables": 0,
            "merged_prs": 2,
            "closed_issues": 0,
            "open_issues": 1,
            "merged_prs_window": 1,
            "closed_issues_window": 0,
            "last_day": "2026-11-02",
            "days": {},
            "outcome_complete": False,
            "outcome_since": None,
            "has_remote": True,
            "registered": True,
            "board": False,
            "no_clone": True,
        }

    def test_hide_omits_change9_rows_outside_the_legacy_rule(
            self, tmp_path, config_file):
        config_file(None)
        from hub.cache.workspace_store import WorkspaceStore
        WorkspaceStore(tmp_path / "workspace.db").close()
        gh = tmp_path / "github.db"
        store = GitStore(gh)
        old = store.register_repo(remote_repo_config("acme/old"))
        store.upsert_issues(old, [
            _issue(1, is_pr=1, state="closed", created="2026-08-01T10:00:00",
                   merged="2026-08-02T10:00:00")])
        code = store.register_repo(_code_repo())
        store.upsert_issues(code, [
            _issue(2, created="2026-11-01T10:00:00")])
        store.close()
        hidden = _run(tmp_path, str(gh), hide=True)
        assert hidden["projects"] == []
        visible = _run(tmp_path, str(gh), hide=False)
        assert {p["project_key"] for p in visible["projects"]} == {
            "git_remote:github.com/acme/old",
            "git_remote:github.com/acme/widget-services",
        }

    def test_hide_without_workspace_db_is_empty_like_1391(
            self, tmp_path, config_file):
        config_file(None)
        gh = _github_db(tmp_path)
        hidden = _run(tmp_path, gh, hide=True)
        assert hidden["projects"] == []
        visible = _run(tmp_path, gh, hide=False)
        assert visible["projects"]

    def test_empty_workspace_db_is_not_migrated_by_a_read(self, tmp_path,
                                                         config_file):
        config_file(None)
        gh = _github_db(tmp_path)
        ws = tmp_path / "workspace.db"
        sqlite3.connect(ws).close()  # empty file, no tables
        before = ws.stat().st_size
        data = _run(tmp_path, gh, hide=False)
        assert any(p["sessions_measurable"] is False
                   for p in data["projects"])
        conn = sqlite3.connect(ws)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        finally:
            conn.close()
        assert tables == []
        assert ws.stat().st_size == before

    def test_per_contributor_on_includes_github_only_rows(self, tmp_path,
                                                          config_file):
        config_file("[team]\nper_contributor = true\n")
        from hub.mcp_server import _portfolio_production
        gh = _github_db(tmp_path)
        data = _portfolio_production(
            str(tmp_path / "events.db"), str(tmp_path / "workspace.db"),
            days=7, today="2026-11-04", hide=False, github_db=gh,
            tz=timezone.utc)
        assert data["per_contributor"] is True
        row = next(p for p in data["projects"]
                   if p["project_key"].endswith("acme/widgets"))
        assert row["contributors"]["alice"]["merged_prs"] == 2
        assert row["contributors"]["alice"]["merged_prs_window"] == 1
        assert "contributors_bots" in row

    def test_per_contributor_off_does_not_add_breakdown(self, tmp_path,
                                                         config_file):
        config_file('[team]\nper_contributor = false\n')
        gh = _github_db(tmp_path)
        data = _run(tmp_path, gh)
        assert "per_contributor" not in data
        assert all("contributors" not in p for p in data["projects"])

    def test_excluded_repo_never_surfaces(self, tmp_path, config_file):
        config_file('[workspace]\nexclude_repos = ["acme/widgets"]\n')
        gh = _github_db(tmp_path)
        data = _run(tmp_path, gh)
        assert all(p["project_key"] != "git_remote:github.com/acme/widgets"
                   for p in data["projects"])

    def test_mcp_wrapper_uses_the_same_github_only_rows(self, tmp_path,
                                                         config_file):
        config_file(None)
        from hub.mcp_server import _get_portfolio_production
        gh = _github_db(tmp_path)
        data = _get_portfolio_production(
            str(tmp_path / "events.db"), str(tmp_path / "workspace.db"),
            days=7, today="2026-11-04", github_db=gh)
        keys = {p["project_key"] for p in data["projects"]}
        assert "git_remote:github.com/acme/widgets" in keys
        assert "git_remote:github.com/acme/backlog" in keys
