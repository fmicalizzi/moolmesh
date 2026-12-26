"""Commits of clone-less repos via the GitHub API (E20 change 6)."""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import (
    HubConfig, RepoConfig, remote_repo_config,
)
from hub.harvesters.github_harvester import (
    GitHubHarvester, fetch_remote_commits, parse_api_commits,
)
from hub.integrations.github_client import GitHubClient


def _commit(sha, message="feat: thing", date="2026-11-02T10:00:00Z",
            author="Alice", email="alice@example.test", parents=("p1",)):
    return {
        "sha": sha,
        "commit": {
            "message": message,
            "author": {"name": author, "email": email, "date": date},
            "committer": {"name": author, "email": email, "date": date},
        },
        "parents": [{"sha": p} for p in parents],
    }


def _response(payload, status=200):
    resp = MagicMock()
    resp.status = status
    resp.headers = {"ETag": '"c1"'}
    resp.read.return_value = json.dumps(payload).encode()
    return resp


class TestConfigOption:
    def test_default_off_and_roundtrip(self, tmp_path, monkeypatch):
        from hub import config as config_module
        cfg_path = tmp_path / "config.toml"
        monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
        assert HubConfig().github_remote_commits is False
        config_module.save_config(HubConfig())
        assert "remote_commits" not in cfg_path.read_text()
        config_module.save_config(HubConfig(github_remote_commits=True))
        assert "remote_commits = true" in cfg_path.read_text()
        assert config_module.load_config().github_remote_commits is True


class TestClientListCommits:
    def test_paginates_with_etag_and_params(self):
        client = GitHubClient("t")
        pages = [_response([_commit("a" * 40), _commit("b" * 40)]),
                 _response([_commit("c" * 40)])]
        with patch("urllib.request.urlopen", side_effect=pages) as urlopen:
            status, data, etag = client.list_commits(
                "acme", "widget", per_page=2)
        assert status == 200 and [c["sha"][0] for c in data] == ["a", "b", "c"]
        assert etag == '"c1"'
        assert urlopen.call_count == 2
        first = urlopen.call_args_list[0].args[0].full_url
        second = urlopen.call_args_list[1].args[0].full_url
        assert "/repos/acme/widget/commits?" in first
        assert "per_page=2" in first and "page=2" in second

    def test_304_and_optional_sha_since(self):
        from urllib.error import HTTPError
        from io import BytesIO
        client = GitHubClient("t")

        def raise_304(*args, **kwargs):
            raise HTTPError(url="", code=304, msg="Not Modified",
                            hdrs={}, fp=BytesIO(b""))

        with patch("urllib.request.urlopen", side_effect=raise_304):
            status, data, etag = client.list_commits(
                "acme", "widget", etag='"e"', sha="main")
        assert (status, data, etag) == (304, None, '"e"')

        with patch("urllib.request.urlopen",
                   return_value=_response([])) as urlopen:
            client.list_commits("acme", "widget", sha="dev",
                                since="2026-11-01T00:00:00Z")
        url = urlopen.call_args.args[0].full_url
        assert "sha=dev" in url and "since=2026-11-01" in url

    def test_failure_returns_status_and_none(self):
        client = GitHubClient("t")
        with patch("urllib.request.urlopen", return_value=_response(
                {"message": "no"}, status=409)):
            status, data, etag = client.list_commits("acme", "widget")
        assert status == 409 and data is None


class TestParseApiCommits:
    def test_maps_fields_refs_and_coauthors(self):
        raw = [
            _commit("a" * 40, message="Merge branch x\n\nfixes #12",
                    parents=("p1", "p2")),
            _commit("b" * 40, message="feat: add\n\nCo-Authored-By: Claude <noreply@example.test>"),
        ]
        out = parse_api_commits(raw, branch="main")
        assert [c["sha"][0] for c in out] == ["a", "b"]
        merged = out[0]
        assert merged["is_merge"] is True
        assert merged["branch"] == "main"
        assert merged["message"] == "Merge branch x"
        assert merged["issue_refs"] == ["12"]
        assert merged["author_name"] == "Alice"
        assert merged["timestamp"] == "2026-11-02T10:00:00"
        added = out[1]
        assert added["is_merge"] is False
        assert added["ai_assisted"] is True
        assert added["co_authors"] == ["Claude <noreply@example.test>"]

    def test_empty_or_bad_items_are_skipped(self):
        assert parse_api_commits([]) == []
        assert parse_api_commits([{}, {"sha": "x"}, None]) == []


class _CommitClient:
    def __init__(self, commits, default_branch="main", next_304=False):
        self.commits = commits
        self.default_branch = default_branch
        self.next_304 = next_304
        self.commit_calls = []
        self.repo_calls = []

    def get_repo(self, owner, repo, etag=None):
        self.repo_calls.append((owner, repo))
        return 200, {"id": 42, "full_name": f"{owner}/{repo}",
                     "default_branch": self.default_branch}, None

    def list_commits(self, owner, repo, sha=None, since=None, per_page=100,
                     etag=None, max_pages=10):
        self.commit_calls.append({"owner": owner, "repo": repo,
                                  "etag": etag, "max_pages": max_pages})
        if self.next_304:
            self.next_304 = False
            return 304, None, etag
        return 200, list(self.commits), '"etag-1"'


def _harvester(store, client, repos, enabled=True):
    h = GitHubHarvester(store, client)
    h._config_cache = HubConfig(github_remote_commits=enabled, repos=repos)
    import time
    h._config_cache_time = time.time()
    return h


@pytest.fixture
def store(tmp_path):
    s = GitStore(db_path=tmp_path / "github.db")
    rc = remote_repo_config("acme/widgets")
    rid = s.register_repo(rc)
    yield s, rid, rc
    s.close()


class TestHarvesterRemoteCommits:
    def test_disabled_by_default(self, store):
        s, rid, rc = store
        client = _CommitClient([_commit("a" * 40)])
        h = _harvester(s, client, [rc], enabled=False)
        h._poll_remote_commits()
        assert client.commit_calls == []
        assert s.get_commits(rid) == []

    def test_enabled_stores_commits_and_uses_default_branch(self, store):
        s, rid, rc = store
        raw = [_commit("a" * 40, message="fix #9"),
               _commit("b" * 40, parents=("p1", "p2"))]
        client = _CommitClient(raw, default_branch="trunk")
        h = _harvester(s, client, [rc])
        h._poll_remote_commits()
        assert client.commit_calls and client.commit_calls[0]["repo"] == "widgets"
        commits = {c["sha"]: c for c in s.get_commits(rid)}
        assert set(commits) == {"a" * 40, "b" * 40}
        assert commits["a" * 40]["branch"] == "trunk"
        assert commits["b" * 40]["is_merge"] is True
        # Rerun with the same data: no duplicate rows.
        h._poll_remote_commits()
        assert len(s.get_commits(rid)) == 2
        assert client.commit_calls[1]["etag"] == '"etag-1"'

    def test_304_skips_without_error(self, store):
        s, rid, rc = store
        client = _CommitClient([_commit("a" * 40)])
        h = _harvester(s, client, [rc])
        h._poll_remote_commits()
        client.next_304 = True
        h._poll_remote_commits()
        assert len(s.get_commits(rid)) == 1
        assert client.commit_calls[-1]["etag"] == '"etag-1"'

    def test_cloned_repos_are_never_fetched_or_duplicated(self, store):
        s, rid, rc = store
        local_rc = RepoConfig(
            path="/Users/u/work/acme/widgets",
            remote_url="github.com/acme/widgets", owner="acme",
            repo="widgets", added_at="2026-10-01T00:00:00", kind="code")
        local_id = s.register_repo(local_rc)
        s.store_commits(local_id, [{
            "sha": "a" * 40, "author_name": "Alice",
            "author_email": "alice@example.test",
            "timestamp": "2026-11-02T10:00:00",
            "message": "local clone commit"}])
        client = _CommitClient([_commit("a" * 40)])
        h = _harvester(s, client, [local_rc, rc])
        h._poll_remote_commits()
        # Only the remote repo asked the API; the cloned one kept its commit.
        assert len(client.commit_calls) == 1
        assert len(s.get_commits(local_id)) == 1
        assert s.get_commits(local_id)[0]["message"] == "local clone commit"
        assert len(s.get_commits(rid)) == 1

    def test_excluded_remote_is_not_read(self, store):
        s, rid, rc = store
        client = _CommitClient([_commit("a" * 40)])
        h = GitHubHarvester(s, client)
        h._config_cache = HubConfig(
            github_remote_commits=True, repos=[rc],
            exclude_repos=["acme/widgets"])
        import time
        h._config_cache_time = time.time()
        h._poll_remote_commits()
        assert client.commit_calls == []
        assert s.get_commits(rid) == []

    def test_helper_handles_failures_without_raising(self, store):
        s, rid, rc = store

        class Broken:
            def list_commits(self, *a, **k):
                raise RuntimeError("boom")

        assert fetch_remote_commits(s, Broken(), rid, "acme", "widgets") == (
            0, None, 0)
