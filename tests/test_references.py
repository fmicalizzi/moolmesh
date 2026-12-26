"""References extracted before body truncation (E19 change 2)."""
from __future__ import annotations

import json
import sqlite3
import time
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig, load_config, save_config
from hub.harvesters.github_harvester import (
    BODY_MAX_CHARS, GitHubHarvester, fetch_issue_hierarchy,
    store_issue_references,
)
from hub.integrations.github_client import GitHubClient
from hub.integrations.references import extract_references


def _repo_cfg(path="/Users/u/work/acme/widget", owner="acme", repo="widget"):
    return RepoConfig(path=path, remote_url=f"github.com/{owner}/{repo}",
                      owner=owner, repo=repo, added_at="2026-10-01T10:00:00",
                      github_enabled=True)


class TestExtract:
    def test_all_text_reference_kinds(self):
        text = ("Fixes #12; closes: acme/other#34; see globex/libs#56 and "
                "https://github.com/initech/app/pull/78; #90; CLOSED #91")
        refs = extract_references(text, owner="acme", repo="widget")
        got = {(r["ref_type"], r["target_repo"], r["target_number"])
               for r in refs}
        assert got == {
            ("closing", "acme/widget", 12),
            ("closing", "acme/other", 34),
            ("cross_repo", "globex/libs", 56),
            ("url", "initech/app", 78),
            ("issue", "acme/widget", 90),
            ("closing", "acme/widget", 91),
        }

    def test_closing_variants_and_no_duplicate_plain(self):
        for word in ("close", "closes", "closed", "fix", "fixes", "fixed",
                     "resolve", "resolves", "resolved", "FIXES"):
            refs = extract_references(f"{word} #7", owner="acme", repo="widget")
            assert refs == [{"ref_type": "closing",
                             "target_repo": "acme/widget", "target_number": 7,
                             "target_code": ""}]

    def test_empty_and_false_positives(self):
        assert extract_references("", owner="acme", repo="widget") == []
        assert extract_references("#123abc and #x and foo#9", owner="acme",
                                  repo="widget") == []

    def test_external_patterns_are_configurable_and_invalid_ignored(self):
        text = "tracked in TKT#42 and ACME-7; again TKT#42"
        refs = extract_references(text, owner="acme", repo="widget",
                                  patterns=[r"TKT#\d+", r"ACME-\d+", r"("])
        external = [(r["target_code"], r["ref_type"]) for r in refs
                    if r["ref_type"] == "external"]
        assert external == [("ACME-7", "external"), ("TKT#42", "external")]
        # Nothing hardcoded: without patterns no external refs.
        assert not [r for r in extract_references(text) if
                    r["ref_type"] == "external"]

    def test_text_never_yields_hierarchy_types(self):
        refs = extract_references("sub-issue of #99", owner="acme",
                                  repo="widget")
        assert {r["ref_type"] for r in refs} == {"issue"}


class TestConfigPatterns:
    def test_reference_patterns_roundtrip(self, tmp_path):
        cfg_path = tmp_path / "config.toml"
        cfg = HubConfig(reference_patterns=[r"TKT#\d+", r"ACME-\d+"])
        with patch("hub.config.CONFIG_PATH", cfg_path), \
             patch("hub.config.CONFIG_DIR", tmp_path):
            save_config(cfg)
            text = cfg_path.read_text()
            assert text.startswith("[github]\n")
            assert "reference_patterns" in text
            loaded = load_config()
        assert loaded.reference_patterns == [r"TKT#\d+", r"ACME-\d+"]

    def test_default_is_empty(self, tmp_path):
        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text("[github]\ntoken = \"x\"\n")
        with patch("hub.config.CONFIG_PATH", cfg_path), \
             patch("hub.config.CONFIG_DIR", tmp_path):
            assert load_config().reference_patterns == []


def _graphql_response(data, errors=None):
    body = {"data": data}
    if errors:
        body["errors"] = errors
    return 200, {}, json.dumps(body).encode()


class TestHierarchyClient:
    def test_parses_parent_and_sub_issues_with_partial_errors(self):
        client = GitHubClient("t")
        data = {"repository": {
            "p12": {"number": 12,
                    "parent": {"number": 1,
                               "repository": {"nameWithOwner": "acme/epic"}},
                    "subIssues": {"totalCount": 2, "nodes": [
                        {"number": 11, "repository": {"nameWithOwner": "acme/widget"}},
                        {"number": 12, "repository": {"nameWithOwner": "globex/libs"}},
                    ]}},
            "p7": None,
        }}
        errors = [{"type": "NOT_FOUND", "path": ["repository", "p7"]}]
        with patch.object(client, "_request", return_value=_graphql_response(
                data, errors)) as req:
            res = client.get_issue_hierarchy("acme", "widget", [12, 7])
        assert res is not None and set(res) == {12}
        assert res[12]["parent"] == ("acme/epic", 1)
        assert res[12]["sub_issues"] == [("acme/widget", 11),
                                         ("globex/libs", 12)]
        assert res[12]["sub_issues_total"] == 2
        sent = json.loads(req.call_args.kwargs["body"])
        assert "parent" in sent["query"] and "subIssues(" in sent["query"]

    def test_failure_returns_none(self):
        client = GitHubClient("t")
        with patch.object(client, "_request", return_value=(500, {}, b"")):
            assert client.get_issue_hierarchy("acme", "widget", [1]) is None


class TestHarvesterReferences:
    def _harvester(self, store, client, patterns):
        h = GitHubHarvester(store, client)
        h._config_cache = HubConfig(reference_patterns=patterns,
                                    github_references=True)
        h._config_cache_time = time.time()
        return h

    def test_full_body_refs_stored_with_truncated_body(self, store):
        body = ("x" * (BODY_MAX_CHARS + 80)
                + " closes #42 and ACME-9 TKT#7; see acme/other#8"
                " https://github.com/globex/libs/issues/9")
        item = {
            "number": 10, "title": "Refs #3", "state": "open",
            "user": {"login": "ownerhandle"}, "assignees": [], "labels": [],
            "created_at": "2026-10-19T12:00:00Z",
            "updated_at": "2026-10-19T12:00:00Z", "body": body,
        }
        client = _PollClient([item])
        h = self._harvester(store, client, [r"TKT#\d+", r"ACME-\d+"])
        h._poll_issues_prs(1, "acme", "widget")

        stored_issue = store.get_issues(1)[0]
        assert len(stored_issue["body"]) == BODY_MAX_CHARS
        assert "closes #42" not in stored_issue["body"]
        by_field = {}
        for r in store.get_references(1, 10):
            by_field.setdefault(r["source_field"], set()).add(
                (r["ref_type"], r["target_repo"], r["target_number"],
                 r["target_code"]))
        assert by_field["title"] == {("issue", "acme/widget", 3, "")}
        assert by_field["body"] == {
            ("closing", "acme/widget", 42, ""),
            ("cross_repo", "acme/other", 8, ""),
            ("url", "globex/libs", 9, ""),
            ("external", "", 0, "ACME-9"),
            ("external", "", 0, "TKT#7"),
        }
        assert by_field["comment"] == {
            ("closing", "acme/other", 55, ""),
            ("issue", "acme/widget", 66, ""),
        }
        assert by_field["api"] == {
            ("parent", "acme/epic", 1, ""),
            ("sub_issue", "acme/widget", 11, ""),
            ("sub_issue", "globex/libs", 12, ""),
        }
        assert any(r["source_field"] == "comment"
                   and r["source_id"] == "77"
                   for r in store.get_references(1, 10))

        # Reading the same data again stores the same rows (idempotent).
        before = store.get_references(1, 10)
        h._poll_issues_prs(1, "acme", "widget")
        assert store.get_references(1, 10) == before

    def test_references_replace_when_body_edited(self, store):
        refs = extract_references("closes #1", owner="acme", repo="widget")
        store.replace_references(1, 5, "body", "", refs)
        store.replace_references(1, 5, "body", "",
                                 extract_references("see #2", owner="acme",
                                                    repo="widget"))
        got = store.get_references(1, 5)
        assert [(r["ref_type"], r["target_number"]) for r in got] == [
            ("issue", 2)]
        # A second comment with its own source_id does not overwrite the first.
        store.replace_references(1, 5, "comment", "c1", refs)
        store.replace_references(1, 5, "comment", "c2",
                                 extract_references("#9", owner="acme",
                                                    repo="widget"))
        assert len(store.get_references(1, 5)) == 3

    def test_hierarchy_helper_replaces_and_skips_pr(self, store):
        class C:
            ISSUE_HIERARCHY_BATCH = 25

            def __init__(self):
                self.calls = []

            def get_issue_hierarchy(self, owner, repo, numbers):
                self.calls.append(list(numbers))
                return {12: {"parent": ("acme/epic", 1),
                             "sub_issues": [("acme/widget", 13)],
                             "sub_issues_total": 1},
                        7: {"parent": None, "sub_issues": [],
                            "sub_issues_total": 0}}

        client = C()
        stored, failed = fetch_issue_hierarchy(store, client, 1, "acme",
                                               "widget", [12, 7])
        assert (stored, failed) == (2, 0)
        assert client.calls == [[12, 7]]
        refs = store.get_references(1, 12)
        assert {(r["ref_type"], r["target_repo"], r["target_number"])
                for r in refs} == {("parent", "acme/epic", 1),
                                   ("sub_issue", "acme/widget", 13)}
        fetch_issue_hierarchy(store, client, 1, "acme", "widget", [12, 7])
        assert len(store.get_references(1, 12)) == 2

    def test_cascade_on_repo_remove(self, store):
        store.replace_references(1, 5, "body", "",
                                 extract_references("#2", owner="acme",
                                                    repo="widget"))
        store.remove_repo("/Users/u/work/acme/widget")
        assert store._get_conn().execute(
            "SELECT COUNT(*) FROM github_references").fetchone()[0] == 0


class _PollClient:
    """Minimal stand-in for GitHubClient used by the poll tests."""

    def __init__(self, items):
        self.items = items

    def list_issues(self, owner, repo, state="all", etag=None):
        return 200, list(self.items), None

    def list_issue_comments(self, owner, repo, etag=None):
        return 200, [{
            "id": 77,
            "issue_url": "https://api.github.com/repos/acme/widget/issues/10",
            "body": "also fixes acme/other#55 and #66",
        }], '"c-etag"'

    def get_issue_hierarchy(self, owner, repo, numbers):
        return {n: {"parent": ("acme/epic", 1),
                    "sub_issues": [("acme/widget", 11),
                                   ("globex/libs", 12)],
                    "sub_issues_total": 2} for n in numbers}

    def list_issue_timeline(self, owner, repo, number, max_pages=10):
        return 200, []


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    s.register_repo(_repo_cfg())
    yield s
    s.close()
