"""Identity fixes without configuration (#143): stale git roots, worktrees,
system roots and reference containers inside harness collapses.

Synthetic fixtures only (acme/globex), HOME is a tmp dir, no network.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from datetime import timezone

import pytest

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
              home, session_cwds=None, enc_index=None, reference_paths=(),
              resolve=None, git_remote_roots=None,
              ambiguous_git_roots=frozenset()):
    return classify(
        kind, remote_url, root_path, dir_path,
        session_cwds=session_cwds or {}, enc_index=enc_index or {},
        home=str(home), reference_paths=tuple(reference_paths),
        resolve=resolve, git_remote_roots=git_remote_roots,
        ambiguous_git_roots=ambiguous_git_roots,
    )


def _mkworktree(repo, wt, name="widget-services-wt-12"):
    admin = repo / ".git" / "worktrees" / name
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{wt / '.git'}\n")
    (admin / "commondir").write_text("../..\n")
    (admin / "HEAD").write_text("ref: refs/heads/fix/wt-12\n")
    wt.mkdir(parents=True, exist_ok=True)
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


# ── H1: discarded worktree claims do not drop attributed identities ─────

def test_conflicting_worktree_claims_keep_attributed_seed(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    repo_a = _mkrepo(home / "dev", "widget-services",
                     "git@github.com:acme/widget-services.git")
    repo_b = _mkrepo(home / "dev", "globex-widget",
                     "git@github.com:acme/globex-widget.git")
    wt = home / "dev" / "shared-wt"
    _mkworktree(repo_a, wt, name="widget-wt")
    _mkworktree(repo_b, wt, name="globex-wt")
    events = tmp_path / "events.db"
    EventStore(db_path=events).close()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        alpha = WorkspaceIdentity(
            key="git_remote:github.com/acme/widget-services",
            kind="git_remote", remote_url="github.com/acme/widget-services",
            root_path=str(repo_a))
        beta = WorkspaceIdentity(
            key="git_remote:github.com/acme/globex-widget",
            kind="git_remote", remote_url="github.com/acme/globex-widget",
            root_path=str(repo_b))
        store.record_attribution("s1", "claude", str(wt / "src" / "a.py"),
                                 alpha)
        store.record_attribution("s2", "claude", str(repo_b / "b.py"), beta)
        # A removed path_hash candidate makes the recovery pass inspect claims.
        gone_path = wt / "src"
        digest = hashlib.sha256(str(gone_path).encode()).hexdigest()[:16]
        gone_ident = WorkspaceIdentity(key=f"path_hash:{digest}",
                                       kind="path_hash",
                                       dir_path=str(gone_path))
        store.record_attribution("s3", "claude", str(gone_path / "c.py"),
                                 gone_ident)
        shutil.rmtree(wt)
        counts = store._recover_worktree_roots(events)
        known = store._conn.execute(
            "SELECT workspace_key, kind, source FROM known_git_roots"
            " WHERE root_path = ?", (str(wt / "src"),)).fetchone()
        memory_key = store._identity_memory().resolve(str(wt / "src")).key
    finally:
        store.close()
    assert counts["conflicting"] == 1
    assert counts["attributed"] == 1
    assert known == (alpha.key, "git_remote", "attributed")
    assert memory_key == alpha.key


# ── H2: system roots only hide path_hash / git_root anchors ─────────────

@pytest.mark.parametrize("cwd", ["/var/www/site", "/usr/local/src/tool"])
def test_git_remote_checkout_under_system_root_is_still_its_repo(cwd):
    home = "/Users/u"
    key = "git_remote:github.com/acme/widget-services"
    ident = WorkspaceIdentity(key=key, kind="git_remote",
                              remote_url="github.com/acme/widget-services",
                              root_path=cwd)

    def resolve(path):
        return ident if path == cwd else resolve_dir(path)

    scratch = f"/tmp/claude-1000/{path_encode(cwd)}/{UUID}/scratchpad"
    c = _classify("path_hash", dir_path=scratch, home=home,
                  session_cwds={UUID: cwd}, resolve=resolve)
    assert (c.category, c.role, c.project_key, c.resolved_via) == (
        "A", "collapse", key, "session_cwd")


def test_git_root_anchor_under_system_root_is_still_noise():
    home = "/Users/u"
    cwd = "/etc/profile.d"
    ident = WorkspaceIdentity(key="git_root:/etc", kind="git_root",
                              root_path="/etc")

    def resolve(path):
        return ident if path == cwd else resolve_dir(path)

    scratch = f"/tmp/claude-1000/{path_encode(cwd)}/{UUID}/scratchpad"
    c = _classify("path_hash", dir_path=scratch, home=home,
                  session_cwds={UUID: cwd}, resolve=resolve)
    assert (c.role, c.subtype, c.resolved_via) == (
        "orphan", "temporary", "noise")


# ── H3: an ambiguous path (two remotes) never folds ─────────────────────

def test_ambiguous_path_with_two_remotes_never_folds(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    repo = _mkrepo(home / "dev", "widget-services",
                   "git@github.com:acme/widget-services.git")
    alpha = WorkspaceIdentity(
        key="git_remote:github.com/acme/widget-services", kind="git_remote",
        remote_url="github.com/acme/widget-services", root_path=str(repo))
    beta = WorkspaceIdentity(
        key="git_remote:github.com/acme/globex-widget", kind="git_remote",
        remote_url="github.com/acme/globex-widget", root_path=str(repo))
    legacy = WorkspaceIdentity(key=f"git_root:{repo}", kind="git_root",
                               root_path=str(repo))
    events = tmp_path / "events.db"
    events.touch()
    store = WorkspaceStore(tmp_path / "workspace.db")
    try:
        store.upsert_workspace(alpha)
        store.upsert_workspace(beta)
        store.upsert_workspace(legacy)
        # Also record one of the remotes in known_git_roots: the resolve
        # fallback must not resurrect a fold for an ambiguous path either.
        with store._lock:
            store._conn.execute(
                """INSERT INTO known_git_roots
                       (root_path, workspace_key, kind, remote_url, main_root,
                        source, first_seen, updated_at)
                   VALUES (?, ?, 'git_remote', 'github.com/acme/widget-services',
                           NULL, 'resolved', '2026-01-01', '2026-01-01')""",
                (str(repo), alpha.key),
            )
            store._conn.commit()
        store.classify_workspaces(events)
        row = store._conn.execute(
            """SELECT c.role, c.project_key, c.resolved_via
                 FROM workspace_classification c
                 JOIN workspaces w ON w.id = c.workspace_id
                WHERE w.workspace_key = ?""",
            (legacy.key,),
        ).fetchone()
    finally:
        store.close()
    assert row == ("project", legacy.key, "self")


# ── H4: the reversibility switch also covers the path_hash memory fix ───

def test_path_hash_identity_memory_is_reversible(tmp_path, monkeypatch):
    home = "/Users/u"
    away = f"{home}/shared/demos/maquinas"
    remote_key = "git_remote:github.com/acme/widget-services"
    ident = WorkspaceIdentity(key=remote_key, kind="git_remote",
                              remote_url="github.com/acme/widget-services",
                              root_path=away)

    def resolve(path):
        return ident if path == away else resolve_dir(path)

    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", True)
    on = _classify("path_hash", dir_path=away, home=home, resolve=resolve)
    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
    off = _classify("path_hash", dir_path=away, home=home, resolve=resolve)
    assert (on.role, on.project_key, on.resolved_via) == (
        "project", remote_key, "self")
    assert off.project_key != remote_key
    assert off.resolved_via != "self"


# ── reference containers do not depend on the removed redundant check ───

def test_remote_less_repo_under_reference_container_is_reference():
    home = "/Users/u"
    ref = f"{home}/work/reference"
    repo = f"{ref}/widget-services"
    c = _classify("git_root", root_path=repo, home=home,
                  reference_paths=(ref,))
    assert (c.role, c.subtype, c.resolved_via) == (
        "orphan", "reference", "reference")

    ident = WorkspaceIdentity(key=f"git_root:{repo}", kind="git_root",
                              root_path=repo)

    def resolve(path):
        return ident if path == repo else resolve_dir(path)

    scratch = f"/tmp/claude-1000/{path_encode(repo)}/{UUID}/scratchpad"
    c2 = _classify("path_hash", dir_path=scratch, home=home,
                   session_cwds={UUID: repo}, reference_paths=(ref,),
                   resolve=resolve)
    assert (c2.role, c2.subtype, c2.resolved_via) == (
        "orphan", "reference", "reference")


def test_switch_covers_system_and_reference_fixes(tmp_path, monkeypatch):
    home = "/Users/u"
    ref = f"{home}/work/reference"
    target = f"{ref}/widget-services"
    scratch = f"/tmp/claude-1000/-Users-u-work-reference/{UUID}/scratchpad"

    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", True)
    on_etc = _classify("git_root", root_path="/etc", home=home)
    on_ref = _classify("path_hash", dir_path=scratch, home=home,
                       session_cwds={UUID: target}, reference_paths=(ref,))
    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
    off_etc = _classify("git_root", root_path="/etc", home=home)
    off_ref = _classify("path_hash", dir_path=scratch, home=home,
                        session_cwds={UUID: target}, reference_paths=(ref,))
    assert (on_etc.role, on_etc.subtype) == ("orphan", "temporary")
    assert (off_etc.role, off_etc.project_key) == ("project", "git_root:/etc")
    assert (on_ref.role, on_ref.subtype) == ("orphan", "reference")
    assert off_ref.subtype != "reference" and off_ref.role != "orphan"


# ── D: noise_subtype honours the reversibility switch ──────────────────

def test_gitless_system_folder_noise_respects_fold_switch(monkeypatch):
    home = "/Users/u"
    path = "/etc/widget-services"
    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", True)
    assert pc.noise_subtype(path, home=home) == "temporary"
    monkeypatch.setattr(pc, "FOLD_STALE_GIT_ROOTS", False)
    assert pc.noise_subtype(path, home=home) is None
