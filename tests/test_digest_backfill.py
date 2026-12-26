"""`mool digest backfill`: ranges, skips, resume, concurrency, dry-run and CLI."""
from __future__ import annotations

import argparse
from unittest.mock import patch

import pytest

from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig
from hub.digests.backfill import (BackfillError, daily_dates, enumerate_dates,
                                  resolve_since, run_backfill, weekly_starts)
from hub.integrations.local_llm_client import LocalLLMClient
from hub.llm_servers import LLMServer
from tests.test_local_llm_client import _ok, stub_llm


def _seed(tmp_path, repos):
    store = GitStore(tmp_path / "github.db")
    ids = {}
    for owner, name, days in repos:
        rid = store.register_repo(RepoConfig(
            path=f"/tmp/{owner}-{name}",
            remote_url=f"github.com/{owner}/{name}",
            owner=owner, repo=name, added_at="2026-01-01T00:00:00"))
        commits = []
        n = 0
        for day, count in days.items():
            for i in range(count):
                n += 1
                commits.append({
                    "sha": f"{name}-{n}", "author_name": "Alice",
                    "author_email": "a@example.com",
                    "timestamp": f"{day}T10:0{i % 10}:00",
                    "message": f"commit {n}",
                    "branch": "main",
                    "insertions": 1, "deletions": 0,
                    "files": [{"file_path": "src/app.py",
                               "insertions": 1, "deletions": 0}],
                })
        if commits:
            store.store_commits(rid, commits)
        ids[f"{owner}/{name}"] = rid
    return store, ids


def _client(stub):
    return LocalLLMClient([
        LLMServer(name="primary", url=stub.url, model="model-a")])


def test_range_parsing_and_enumeration():
    assert resolve_since("60d", "2026-04-20") == ("2026-02-19", "2026-04-19")
    dates = daily_dates("2026-02-19", "2026-04-19")
    assert len(dates) == 60
    assert dates[0] == "2026-02-19" and dates[-1] == "2026-04-19"

    assert resolve_since("2w", "2026-04-20") == ("2026-04-06", "2026-04-19")
    assert resolve_since("2026-04-10", "2026-04-20") == (
        "2026-04-10", "2026-04-19")

    assert weekly_starts("2026-04-01", "2026-04-30") == [
        "2026-04-06", "2026-04-13", "2026-04-20"]
    assert weekly_starts("2026-04-14", "2026-04-26") == ["2026-04-20"]
    assert enumerate_dates("daily", "2026-04-18", "2026-04-19") == [
        "2026-04-18", "2026-04-19"]

    with pytest.raises(BackfillError):
        resolve_since("nope", "2026-04-20")
    with pytest.raises(BackfillError):
        resolve_since("0d", "2026-04-20")
    with pytest.raises(BackfillError):
        resolve_since("2026-04-20", "2026-04-20")
    with pytest.raises(BackfillError):
        enumerate_dates("monthly", "2026-04-01", "2026-04-30")


def test_skip_existing_l3_empty_repo_filter_and_l2_upgrade(tmp_path):
    store, ids = _seed(tmp_path, [
        ("acme", "widget", {"2026-04-14": 1, "2026-04-16": 1}),
        ("globex", "api", {"2026-04-15": 1}),
    ])
    wid = ids["acme/widget"]
    store.store_digest(wid, "2026-04-14", "daily", 3, {
        "level": 3, "period": "daily", "date": "2026-04-14",
        "narrative": "L3 previo", "text": "L3 previo", "stats": {}})
    store.store_digest(wid, "2026-04-16", "daily", 2, {
        "level": 2, "period": "daily", "date": "2026-04-16",
        "narrative": "", "text": "L2 viejo", "stats": {}})

    with stub_llm([_ok("narrativa nueva")]) as stub:
        client = _client(stub)
        lines = []
        report = run_backfill(
            store, client, since="3d", today_day="2026-04-17",
            repo_filter="acme/widget", emit=lines.append)
        first_hits = len(stub.hits)
        assert first_hits == 1
        assert store.get_digest(
            wid, "2026-04-16", "daily", 3)["narrative"] == "narrativa nueva"
        assert store.get_digest(
            wid, "2026-04-14", "daily", 3)["narrative"] == "L3 previo"

        second_lines = []
        second = run_backfill(
            store, client, since="3d", today_day="2026-04-17",
            repo_filter="acme/widget", emit=second_lines.append)
        assert len(stub.hits) == first_hits

    assert report["ok"] == 1 and report["failed"] == 0
    assert report["skipped_l3"] == 1 and report["skipped_empty"] == 1
    assert report["total"] == 3
    out = "\n".join(lines)
    assert "[1/3] acme/widget 2026-04-14 daily → skip (L3 existente)" in out
    assert "[2/3] acme/widget 2026-04-15 daily → skip (sin actividad)" in out
    assert "[3/3] acme/widget 2026-04-16 daily → L3 ok (primary," in out
    assert "ok=1, fallos=0, salteados=2" in out
    assert "promedio=" in out and "por digest" in out and "total=" in out
    assert second["ok"] == 0 and second["skipped"] == 3
    assert "[1/3] acme/widget 2026-04-14 daily → skip (L3 existente)" in second_lines

    with pytest.raises(BackfillError):
        run_backfill(store, None, since="3d", today_day="2026-04-17",
                     repo_filter="acme/missing", dry_run=True)
    store.close()


def test_resume_after_failure_retries_only_missing_digest(tmp_path):
    store, ids = _seed(tmp_path, [
        ("acme", "widget", {
            "2026-04-17": 1, "2026-04-18": 1, "2026-04-19": 1}),
    ])
    wid = ids["acme/widget"]
    with stub_llm([
        _ok("uno"), {"status": 503, "content": "down"}, _ok("tres"),
    ]) as stub:
        client = _client(stub)
        lines = []
        first = run_backfill(
            store, client, since="3d", today_day="2026-04-20",
            emit=lines.append, max_concurrent=1)
        assert first["ok"] == 2 and first["failed"] == 1
        assert "→ fallo (" in "\n".join(lines)
        assert store.get_digest(wid, "2026-04-17", "daily", 3) is not None
        assert store.get_digest(wid, "2026-04-18", "daily", 3) is None
        assert store.get_digest(wid, "2026-04-19", "daily", 3) is not None

        second_lines = []
        second = run_backfill(
            store, client, since="3d", today_day="2026-04-20",
            emit=second_lines.append, max_concurrent=1)
        assert len(stub.hits) == 4
        assert second["ok"] == 1 and second["failed"] == 0
        assert second["skipped_l3"] == 2
        assert store.get_digest(wid, "2026-04-18", "daily", 3) is not None
        assert "skip (L3 existente)" in "\n".join(second_lines)
    store.close()


@pytest.mark.parametrize("cap,expected_max", [(1, 1), (2, 2)])
def test_concurrency_cap_per_server(tmp_path, cap, expected_max):
    store, _ = _seed(tmp_path, [
        ("acme", "widget", {
            "2026-04-14": 1, "2026-04-15": 1,
            "2026-04-16": 1, "2026-04-17": 1}),
    ])
    with stub_llm([
        {"action": "sleep", "seconds": 0.2, "content": "ok"},
    ]) as stub:
        report = run_backfill(
            store, _client(stub), since="4d", today_day="2026-04-18",
            max_concurrent=cap, emit=lambda line: None)
    assert report["ok"] == 4
    assert stub.max_active <= cap
    assert stub.max_active == expected_max
    store.close()


def test_dry_run_lists_plan_and_estimates_without_llm_calls(tmp_path):
    store, ids = _seed(tmp_path, [
        ("acme", "widget", {"2026-04-14": 1, "2026-04-16": 1}),
    ])
    wid = ids["acme/widget"]
    store.store_digest(wid, "2026-04-14", "daily", 3, {
        "level": 3, "period": "daily", "date": "2026-04-14",
        "narrative": "L3 previo", "text": "L3 previo", "stats": {}})
    with stub_llm([_ok("no debería llamarse")]) as stub:
        lines = []
        report = run_backfill(
            store, _client(stub), since="3d", today_day="2026-04-17",
            dry_run=True, emit=lines.append, max_concurrent=1)
        hits = list(stub.hits)
    out = "\n".join(lines)
    assert hits == []
    assert report["dry_run"] is True
    assert report["pending"] == 1
    assert report["skipped_l3"] == 1 and report["skipped_empty"] == 1
    assert report["estimated_seconds"] == 30.0
    assert "2026-04-14 daily → skip (L3 existente)" in out
    assert "2026-04-15 daily → skip (sin actividad)" in out
    assert "2026-04-16 daily → pendiente (estimado 30s)" in out
    assert "Resumen (dry-run)" in out and "sin llamadas al LLM" in out
    assert "tiempo estimado=30s" in out
    assert store.get_digest(wid, "2026-04-16", "daily", 3) is None
    store.close()


def test_progress_labels_are_masked_with_hide_project_names(tmp_path):
    store, _ = _seed(tmp_path, [
        ("acme", "widget", {"2026-04-16": 1}),
    ])
    with stub_llm([_ok("narrativa")]) as stub:
        lines = []
        report = run_backfill(
            store, _client(stub), since="1d", today_day="2026-04-17",
            hide_project_names=True, emit=lines.append)
    out = "\n".join(lines)
    assert report["ok"] == 1
    assert "acme/widget" not in out
    assert "acme" not in out
    assert "widget" not in out
    assert "hidden:" in out
    assert "L3 ok (primary," in out
    store.close()


def test_weekly_backfill_covers_only_complete_weeks(tmp_path):
    store, ids = _seed(tmp_path, [
        ("acme", "widget", {
            "2026-04-08": 1,  # week 2026-04-06
            "2026-04-14": 1,  # week 2026-04-13
            "2026-04-21": 1,  # week 2026-04-20
            "2026-04-29": 1,  # week 2026-04-27 (ends in May: incomplete)
        }),
    ])
    wid = ids["acme/widget"]
    with stub_llm([_ok("semanal")]) as stub:
        lines = []
        report = run_backfill(
            store, _client(stub), since="2026-04-01",
            today_day="2026-05-01", period="weekly", emit=lines.append,
            max_concurrent=1)
        assert len(stub.hits) == 3
    assert report["ok"] == 3 and report["total"] == 3
    assert store.get_digest(wid, "2026-04-06", "weekly", 3) is not None
    assert store.get_digest(wid, "2026-04-13", "weekly", 3) is not None
    assert store.get_digest(wid, "2026-04-20", "weekly", 3) is not None
    assert store.get_digest(wid, "2026-04-27", "weekly", 3) is None
    assert "2026-04-27" not in "\n".join(lines)
    store.close()


def test_invalid_max_concurrent_and_no_client(tmp_path):
    store, _ = _seed(tmp_path, [("acme", "widget", {"2026-04-16": 1})])
    with pytest.raises(BackfillError):
        run_backfill(store, None, since="1d", today_day="2026-04-17",
                     max_concurrent=0)
    with pytest.raises(BackfillError):
        run_backfill(store, None, since="1d", today_day="2026-04-17",
                     max_concurrent=True)
    with pytest.raises(BackfillError):
        run_backfill(store, None, since="1d", today_day="2026-04-17",
                     period="monthly")
    store.close()


def test_cli_requires_qwen_local_provider_and_shows_help(monkeypatch, capsys):
    from hub import cli
    from hub.cli import cmd_digest_backfill

    args = argparse.Namespace(since="1d", repo=None, period="daily",
                              dry_run=True, max_concurrent=1)
    monkeypatch.setattr("hub.config.load_config",
                        lambda: HubConfig(llm_provider="openrouter"))
    assert cmd_digest_backfill(args) == 2
    err = capsys.readouterr().err
    assert "qwen_local" in err

    monkeypatch.setattr("hub.config.load_config",
                        lambda: HubConfig(llm_provider="qwen_local"))
    assert cmd_digest_backfill(args) == 2
    err = capsys.readouterr().err
    assert "llm.servers" in err

    with patch("sys.argv", ["mool", "digest", "backfill", "--help"]), \
            pytest.raises(SystemExit):
        cli.main()
    out = capsys.readouterr().out
    assert "--since" in out and "--repo" in out and "--period" in out
    assert "--dry-run" in out and "--max-concurrent" in out
