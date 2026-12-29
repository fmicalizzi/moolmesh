"""Identity fixes without configuration (#143): stale git roots, worktrees,
system roots and reference containers inside harness collapses.

Synthetic fixtures only (acme/globex), HOME is a tmp dir, no network.
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import timezone

import hub.cache.portfolio_classifier as pc
import hub.cache.workspace_store as ws
from hub.cache.event_store import EventStore
from hub.cache.portfolio_classifier import (
    Anchor,
    classify,
    index_real_dir,
    path_encode,
)
from hub.cache.workspace_store import WorkspaceStore
from hub.correlation.workspace_resolver import (
    WorkspaceIdentity,
    resolve_dir,
)
from hub.mcp_server import _portfolio_production
from tests.test_workspace_store import _mkrepo

UTC = timezone.utc
UUID = "005784b6-3bf5-423a-a467-6b7d1d86b7a1"


def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(ws, "user_timezone", lambda: UTC)
    return home


def _classify(kind, root_path=None, dir_path=None, remote_url=None, *,
              home, session_cwds=None, enc_index=None, reference_paths=()):
    return classify(
        kind, remote_url, root_path, dir_path,
        session_cwds=session_cwds or {}, enc_index=enc_index or {},
        home=str(home), reference_paths=tuple(reference_paths),
    )


def _mkworktree(repo, wt, name="widget-services-wt-12"):
    admin = repo / ".git" / "worktrees" / name
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{wt / '.git'}\n")
    (admin / "commondir").write_text("../..\n")
    (admin / "HEAD").write_text("ref: refs/heads/fix/wt-12\n")
    wt.mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {admin}\n")
    return admin


def _cls_rows(store):
    return store._conn.execute(
        """SELECT workspace_id, category, subtype, role, project_key,
                  project_label, resolved_via
             FROM workspace_classification ORDER BY workspace_id"""
    ).fetchall()


def _durable_snapshot(db_path):
    tables = (
        "workspaces", "path_attributions", "path_touches",
        "workspace_rollup", "known_git_roots", "edge_active_days",
        "rollup_meta", "delivery_candidates",
    )
    c = sqlite3.connect(db_path)
    try:
        return {
            t: sorted(c.execute(f"SELECT * FROM {t}").fetchall())
            for t in tables
        }
    finally:
        c.close()


# ── git_root → git_remote of the same path ──────────────────────────────

def test_stale_git_root_folds_into_remote_of_same_path(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    repo = _mkrepo(home / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    events = tmp_path / "events.db"
    events.touch()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        legacy = WorkspaceIdentity(key=f"git_root:{repo}", kind="git_root",
                                   root_path=str(repo))
        store.record_attribution("s1", "claude", str(repo / "a.py"), legacy)
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.role, c.project_key, c.project_label, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = ?""",
            (legacy.key,),
        ).fetchone()
    finally:
        store.close()
    assert row == ("project", "git_remote:github.com/acme/widget-services",
                   "github.com/acme/widget-services", "folded")


def test_git_root_folds_from_the_registry_when_path_is_gone(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    gone = home / "dev" / "globex-widget"
    events = tmp_path / "events.db"
    events.touch()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        legacy = WorkspaceIdentity(key=f"git_root:{gone}", kind="git_root",
                                   root_path=str(gone))
        store.upsert_workspace(legacy)
        remote_key = "git_remote:github.com/globex/globex-widget"
        with store._lock:
            store._conn.execute(
                """INSERT INTO known_git_roots
                       (root_path, workspace_key, kind, remote_url, main_root,
                        source, first_seen, updated_at)
                   VALUES (?, ?, 'git_remote', 'github.com/globex/globex-widget',
                           NULL, 'resolved', '2026-01-01', '2026-01-01')""",
                (str(gone), remote_key),
            )
            store._conn.commit()
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.project_key, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = ?""",
            (legacy.key,),
        ).fetchone()
    finally:
        store.close()
    assert row == (remote_key, "folded")


# ── worktree → its repo ─────────────────────────────────────────────────

def test_live_worktree_git_root_folds_into_its_repo(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    repo = _mkrepo(home / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    wt = home / "dev" / "widget-services-wt-12"
    _mkworktree(repo, wt)
    events = tmp_path / "events.db"
    events.touch()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        legacy = WorkspaceIdentity(key=f"git_root:{wt}", kind="git_root",
                                   root_path=str(wt))
        store.record_attribution("s1", "claude", str(wt / "a.py"), legacy)
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.project_key, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = ?""",
            (legacy.key,),
        ).fetchone()
    finally:
        store.close()
    assert row == ("git_remote:github.com/acme/widget-services", "folded")


def test_removed_git_root_worktree_is_recovered_and_registered(
    tmp_path, monkeypatch
):
    home = _home(tmp_path, monkeypatch)
    repo = _mkrepo(home / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    wt = home / "dev" / "widget-services-wt-12"
    _mkworktree(repo, wt)
    events = tmp_path / "events.db"
    EventStore(db_path=events).close()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        store.record_attribution(
            "s0", "claude", str(repo / "README.md"),
            WorkspaceIdentity(key="git_remote:github.com/acme/widget-services",
                              kind="git_remote",
                              remote_url="github.com/acme/widget-services",
                              root_path=str(repo)))
        legacy = WorkspaceIdentity(key=f"git_root:{wt}", kind="git_root",
                                   root_path=str(wt))
        store.record_attribution("s1", "claude", str(wt / "a.py"), legacy)
        shutil.rmtree(wt)
        counts = store._recover_worktree_roots(events)
        known = store._conn.execute(
            "SELECT workspace_key, kind, main_root, source"
            " FROM known_git_roots WHERE root_path = ?", (str(wt),)).fetchone()
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.project_key, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = ?""",
            (legacy.key,),
        ).fetchone()
    finally:
        store.close()
    assert counts["git_worktrees"] == 1
    assert known == ("git_remote:github.com/acme/widget-services",
                     "git_remote", str(repo), "git_worktrees")
    assert row == ("git_remote:github.com/acme/widget-services", "folded")


# ── routes that are not projects ────────────────────────────────────────

def test_etc_is_not_a_project(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    events = tmp_path / "events.db"
    events.touch()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        store.upsert_workspace(WorkspaceIdentity(
            key="git_root:/etc", kind="git_root", root_path="/etc"))
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.role, c.subtype, c.project_key, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = 'git_root:/etc'"""
        ).fetchone()
        grouped = store.get_portfolio_grouped()
    finally:
        store.close()
    assert row == ("orphan", "temporary", None, "noise")
    assert not [p for p in grouped["projects"]
                if p["project_key"] == "git_root:/etc"]
    assert [o["workspace_key"] for o in grouped["unclassified"]] == ["git_root:/etc"]


def test_reference_containers_apply_inside_harness_collapse(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    home = "/Users/u"
    ref = f"{home}/work/reference"
    target = f"{ref}/widget-services"
    scratch = (f"/tmp/claude-1000/-Users-u-work-reference/"
               f"{UUID}/scratchpad/memory")
    c = _classify(
        "path_hash", dir_path=scratch, home=home,
        session_cwds={UUID: target}, reference_paths=(ref,),
    )
    assert (c.role, c.subtype, c.project_key) == (
        "orphan", "reference", None)

    enc = path_encode(target)
    enc_index: dict[str, Anchor] = {}
    index_real_dir(target, enc_index)
    stored = f"{home}/.claude/projects/{enc}/memory"
    c2 = _classify("path_hash", dir_path=stored, home=home,
                   enc_index=enc_index, reference_paths=(ref,))
    assert (c2.role, c2.subtype, c2.project_key) == (
        "orphan", "reference", None)


# ── identity does not normalize _ / - ───────────────────────────────────

def test_underscore_and_hyphen_are_distinct_projects(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    hyphen = _mkrepo(home / "dev", "widget-services",
                     "git@github.com:acme/widget-services.git")
    under = _mkrepo(home / "dev", "widget_services",
                    "git@github.com:acme/widget_services.git")
    c1 = _classify("git_root", root_path=str(hyphen), home=home)
    c2 = _classify("git_root", root_path=str(under), home=home)
    assert c1.project_key == "git_remote:github.com/acme/widget-services"
    assert c2.project_key == "git_remote:github.com/acme/widget_services"
    assert c1.project_key != c2.project_key


# ── effort sums are conserved (folding changes grouping only) ───────────

def test_effort_sums_are_conserved_when_folding(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    repo = _mkrepo(home / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    events = tmp_path / "events.db"
    EventStore(db_path=events).close()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        root_ident = WorkspaceIdentity(key=f"git_root:{repo}", kind="git_root",
                                       root_path=str(repo))
        remote_ident = WorkspaceIdentity(
            key="git_remote:github.com/acme/widget-services", kind="git_remote",
            remote_url="github.com/acme/widget-services", root_path=str(repo))
        store.record_attribution("s1", "claude", str(repo / "a.py"), root_ident)
        store.record_attribution("s2", "claude", str(repo / "b.py"), remote_ident)
        with store._lock:
            store._conn.execute(
                "UPDATE path_attributions SET event_ts = ?, activity_ts = ?"
                " WHERE session_id = ?",
                ("2026-09-17T10:00:00+00:00", "2026-09-17T10:00:00+00:00", "s1"))
            store._conn.execute(
                "UPDATE path_attributions SET event_ts = ?, activity_ts = ?"
                " WHERE session_id = ?",
                ("2026-09-18T10:00:00+00:00", "2026-09-18T10:00:00+00:00", "s2"))
            store._conn.commit()
        store.build_rollup(tmp_path / "github.db")
        before_touches = store._conn.execute(
            """SELECT COALESCE(SUM(session_touches),0),
                      COALESCE(SUM(fs_touches),0),
                      COALESCE(SUM(git_touches),0)
                 FROM workspace_rollup"""
        ).fetchone()
        monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
        store.classify_workspaces(events)
        before = _portfolio_production(
            str(events), str(tmp_path / "workspace.db"), days=30,
            today="2026-09-18", hide=False, tz=UTC)
        monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", True)
        store.classify_workspaces(events)
        after = _portfolio_production(
            str(events), str(tmp_path / "workspace.db"), days=30,
            today="2026-09-18", hide=False, tz=UTC)
        after_touches = store._conn.execute(
            """SELECT COALESCE(SUM(session_touches),0),
                      COALESCE(SUM(fs_touches),0),
                      COALESCE(SUM(git_touches),0)
                 FROM workspace_rollup"""
        ).fetchone()
    finally:
        store.close()
    assert len(before["projects"]) == 2
    assert len(after["projects"]) == 1
    assert after["projects"][0]["project_key"] == (
        "git_remote:github.com/acme/widget-services")
    for field in ("sessions", "active_days", "deliverables", "merged_prs",
                  "closed_issues", "open_issues"):
        assert (sum(p[field] for p in before["projects"])
                == sum(p[field] for p in after["projects"])), field
    assert before_touches == after_touches == (2, 0, 0)


# ── reversibility: durable history is never written ─────────────────────

def test_reclassification_is_read_layer_and_reversible(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    repo = _mkrepo(tmp_path / "home" / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    events = tmp_path / "events.db"
    EventStore(db_path=events).close()
    db = tmp_path / "workspace.db"
    store = WorkspaceStore(db)
    try:
        root_ident = WorkspaceIdentity(key=f"git_root:{repo}", kind="git_root",
                                       root_path=str(repo))
        store.record_attribution("s1", "claude", str(repo / "a.py"), root_ident)
        store.record_touch(str(repo / "a.py"), 1800000000.0, root_ident)
        store.upsert_workspace(WorkspaceIdentity(
            key="git_remote:github.com/acme/widget-services", kind="git_remote",
            remote_url="github.com/acme/widget-services", root_path=str(repo)))
        store.build_rollup(tmp_path / "github.db")
        durable = _durable_snapshot(db)
        events_bytes = events.read_bytes()

        monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
        store.classify_workspaces(events)
        old_cls = _cls_rows(store)

        monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", True)
        store.classify_workspaces(events)
        new_cls = _cls_rows(store)
        assert new_cls != old_cls
        assert any(r[6] == "folded" for r in new_cls)
        assert _durable_snapshot(db) == durable
        assert events.read_bytes() == events_bytes

        monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
        store.classify_workspaces(events)
        assert _cls_rows(store) == old_cls
        assert _durable_snapshot(db) == durable
    finally:
        store.close()
