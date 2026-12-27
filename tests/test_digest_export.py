"""``mool digest export`` — ranges, periods, schema, masking, idempotency, no LLM."""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
from datetime import date
from pathlib import Path

import pytest

from hub import __version__
from hub.cache.git_store import GitStore
from hub.config import HubConfig, RepoConfig, masked_label
from hub.digests.export import (
    SCHEMA, ExportError, content_hash, dumps, render_markdown, repo_slug,
    resolve_range, run_export,
)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_JSON = json.loads(
    (ROOT / "docs/schema/digest.v1.schema.json").read_text(encoding="utf-8"))

NOW = "2026-04-20T10:00:00Z"


def _is_type(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {"object": dict, "array": list, "string": str,
                              "boolean": bool, "null": type(None)}[name])


def validate(value, schema, path="$"):
    """Minimal validator for the subset used by digest.v1.schema.json."""
    errors = []
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(value, n) for n in names):
            return [f"{path}: {value!r} is not {schema['type']}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: {value!r} != {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if schema.get("format") == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                errors.append(f"{path}: {value!r} is not a date")
    if _is_type(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                errors += validate(item, props[key], f"{path}.{key}")
            elif extra is False:
                errors.append(f"{path}: unexpected {key!r}")
            elif isinstance(extra, dict):
                errors += validate(item, extra, f"{path}.{key}")
    if isinstance(value, list) and "items" in schema:
        for n, item in enumerate(value):
            errors += validate(item, schema["items"], f"{path}[{n}]")
    if "oneOf" in schema:
        matches = [sub for sub in schema["oneOf"]
                   if not validate(value, sub, path)]
        if len(matches) != 1:
            errors.append(f"{path}: matches {len(matches)} oneOf branches")
    if "not" in schema and not validate(value, schema["not"], path):
        errors.append(f"{path}: matches forbidden schema")
    return errors


def _stats(commits=2, added=12, removed=3):
    return {
        "commits": commits,
        "loc_added": added,
        "loc_removed": removed,
        "authors": [{"author_name": "alice-acme", "commits": commits,
                     "insertions": added, "deletions": removed}],
        "hot_files": [{"file_path": "src/app.py", "changes": 2,
                       "insertions": added, "deletions": removed}],
        "branches": [{"branch": "feature/acme-widget", "commits": commits}],
        "prs_merged": [{"number": 1, "title": "Fix acme/widget auth",
                        "author": "alice-acme"}],
        "prs_opened": [{"number": 4, "title": "Open acme/widget PR",
                        "author": "bob"}],
        "issues_closed": [{"number": 2, "title": "acme widget: cache"}],
        "issues_opened": [{"number": 3, "title": "Open widget issue"}],
    }


def _store_digest(store, repo_id, date_value, period="daily", level=3,
                  narrative="Narrativa de prueba", text=None, stats=None):
    content = {
        "level": level,
        "period": period,
        "date": date_value,
        "stats": _stats() if stats is None else stats,
        "narrative": narrative if level >= 3 else "",
        "text": text if text is not None else (
            narrative if level >= 3 else "Plantilla L2 de prueba"),
        "technical_summary": "",
        "ollama_status": "success" if level >= 3 else "not_configured",
    }
    store.store_digest(repo_id, date_value, period, level, content)


def _seed(tmp_path):
    db = tmp_path / "github.db"
    store = GitStore(db_path=db)
    ids = {}
    for owner, name in (("acme", "widget"), ("globex", "api")):
        rid = store.register_repo(RepoConfig(
            path=f"/Users/u/work/{owner}/{name}",
            remote_url=f"github.com/{owner}/{name}",
            owner=owner, repo=name, added_at="2026-01-01T00:00:00"))
        ids[f"{owner}/{name}"] = rid
    _store_digest(store, ids["acme/widget"], "2026-04-14", narrative="L3 acme/widget 14")
    _store_digest(store, ids["acme/widget"], "2026-04-15", narrative="L3 acme/widget 15")
    _store_digest(store, ids["acme/widget"], "2026-04-16", narrative="L3 acme/widget 16")
    _store_digest(store, ids["globex/api"], "2026-04-15", narrative="L3 globex/api 15")
    _store_digest(store, ids["acme/widget"], "2026-04-13", period="weekly",
                  narrative="L3 semana acme/widget")
    store.close()
    return db, ids


def _run(db, out, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("today_day", "2026-04-17")
    kw.setdefault("emit", lambda _line: None)
    return run_export(db, out_dir=out, **kw)


def test_range_period_repo_filter_and_filenames(tmp_path):
    db, _ = _seed(tmp_path)
    out = tmp_path / "out"
    report = _run(db, out, since="2026-04-14", until="2026-04-15",
                  repo_filter="acme/widget")
    assert report["written"] == 2 and report["unchanged"] == 0
    assert report["range"] == {"since": "2026-04-14", "until": "2026-04-15"}
    folder = out / repo_slug("acme/widget")
    assert sorted(p.name for p in folder.iterdir()) == [
        "daily-2026-04-14.json", "daily-2026-04-14.md",
        "daily-2026-04-15.json", "daily-2026-04-15.md"]
    assert not (out / repo_slug("globex/api")).exists()

    out2 = tmp_path / "out2"
    weekly = _run(db, out2, since="2026-04-13", until="2026-04-19",
                  period="weekly", repo_filter="globex/api",
                  today_day="2026-04-20")
    assert weekly["written"] == 0 and weekly["total"] == 0
    weekly = _run(db, out2, since="2026-04-13", until="2026-04-19",
                  period="weekly", today_day="2026-04-20")
    assert weekly["written"] == 1
    wfolder = out2 / repo_slug("acme/widget")
    assert sorted(p.name for p in wfolder.iterdir()) == [
        "weekly-2026-04-13.json", "weekly-2026-04-13.md"]
    doc = json.loads((wfolder / "weekly-2026-04-13.json").read_text())
    assert doc["period"] == "weekly" and doc["week_start"] == "2026-04-13"
    assert "date" not in doc

    # Relative --since follows digest backfill (ending yesterday by default).
    assert resolve_range("2d", today_day="2026-04-17") == (
        "2026-04-15", "2026-04-16")
    assert resolve_range("2026-04-14", "2026-04-15",
                         today_day="2026-04-17") == ("2026-04-14", "2026-04-15")
    assert resolve_range("1w", "2026-04-15", today_day="2026-04-17") == (
        "2026-04-10", "2026-04-15")
    with pytest.raises(ExportError):
        resolve_range("nope", today_day="2026-04-17")
    with pytest.raises(ExportError):
        resolve_range("2026-04-16", "2026-04-15", today_day="2026-04-17")

    out3 = tmp_path / "out3"
    rel = _run(db, out3, since="2d")
    assert rel["written"] == 3  # acme 15 + 16, globex 15
    with pytest.raises(ExportError):
        _run(db, out3, since="2d", repo_filter="acme/missing")
    with pytest.raises(ExportError):
        _run(db, out3, since="2d", period="monthly")


def test_min_level_picks_best_available_and_skips_low(tmp_path):
    db, ids = _seed(tmp_path)
    # Re-seed acme: 14 only L2, 15 L2 + L3, 16 only L3.
    store = GitStore(db_path=db)
    aid = ids["acme/widget"]
    store.delete_cached(aid, "2026-04-14", "daily")
    _store_digest(store, aid, "2026-04-14", level=2, text="L2 catorce")
    store.delete_cached(aid, "2026-04-16", "daily")
    _store_digest(store, aid, "2026-04-16", level=3, narrative="L3 dieciséis")
    store.close()

    out = tmp_path / "out3"
    report = _run(db, out, since="2026-04-14", until="2026-04-16",
                  repo_filter="acme/widget", min_level=3)
    assert report["skipped_level"] == 1
    assert report["written"] == 2  # 15 and 16
    assert report["total"] == 3
    assert report["entries"][0]["status"] == "skip_level"
    folder = out / repo_slug("acme/widget")
    assert not (folder / "daily-2026-04-14.json").exists()
    doc15 = json.loads((folder / "daily-2026-04-15.json").read_text())
    assert doc15["level"] == 3 and doc15["narrative"] == "L3 acme/widget 15"

    out2 = tmp_path / "out2"
    report2 = _run(db, out2, since="2026-04-14", until="2026-04-16",
                   repo_filter="acme/widget", min_level=2)
    assert report2["written"] == 3 and report2["skipped_level"] == 0
    folder2 = out2 / repo_slug("acme/widget")
    doc14 = json.loads((folder2 / "daily-2026-04-14.json").read_text())
    assert doc14["level"] == 2 and doc14["narrative"] == "L2 catorce"
    doc15b = json.loads((folder2 / "daily-2026-04-15.json").read_text())
    assert doc15b["level"] == 3

    with pytest.raises(ExportError):
        _run(db, out2, since="1d", min_level=4)


def test_schema_and_markdown_front_matter(tmp_path):
    db, ids = _seed(tmp_path)
    out = tmp_path / "out"
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget", now="2026-04-20T12:34:56Z")
    folder = out / repo_slug("acme/widget")
    doc = json.loads((folder / "daily-2026-04-15.json").read_text())
    assert validate(doc, SCHEMA_JSON) == []
    assert set(doc) == {
        "schema", "repo", "period", "date", "level", "narrative", "figures",
        "generated_at", "exported_at", "moolmesh_version"}
    assert doc["schema"] == "moolmesh.digest.v1"
    assert doc["repo"] == "acme/widget"
    assert doc["period"] == "daily" and doc["date"] == "2026-04-15"
    assert doc["level"] == 3
    assert doc["narrative"] == "L3 acme/widget 15"
    assert doc["figures"] == {
        "commits": 2, "lines_added": 12, "lines_removed": 3, "authors": 1,
        "prs_merged": 1, "prs_opened": 1, "issues_closed": 1,
        "issues_opened": 1}
    assert doc["exported_at"] == "2026-04-20T12:34:56Z"
    assert doc["moolmesh_version"] == __version__
    assert doc["generated_at"]
    md = (folder / "daily-2026-04-15.md").read_text()
    assert md.startswith("---\n")
    head, body = md[4:].split("\n---\n\n", 1)
    assert 'schema: "moolmesh.digest.v1"' in head
    assert 'repo: "acme/widget"' in head
    assert 'period: "daily"' in head
    assert 'date: "2026-04-15"' in head
    assert "level: 3" in head
    assert "figures:\n  authors: 1\n  commits: 2" in head
    assert 'generated_at: "' in head
    assert 'exported_at: "2026-04-20T12:34:56Z"' in head
    assert f'moolmesh_version: "{__version__}"' in head
    assert body.strip() == "L3 acme/widget 15"
    assert dumps(doc) == (folder / "daily-2026-04-15.json").read_text()


def test_masking_hides_repo_owner_and_narrative_names(tmp_path):
    db, ids = _seed(tmp_path)
    store = GitStore(db_path=db)
    aid = ids["acme/widget"]
    story = ('Ayer se trabajó en acme/widget (owner acme, repo widget) en la '
             'rama feature/acme-widget, el path acme/widget/src/app.py y el '
             'PR #1 "Fix acme/widget auth" de alice-acme.')
    _store_digest(store, aid, "2026-04-15", narrative=story)
    store.close()
    out = tmp_path / "out"
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget", hide_project_names=True)
    masked = masked_label("acme/widget", True)
    slug = repo_slug("acme/widget", hide=True)
    folder = out / slug
    assert slug == masked.replace(":", "-")
    assert "acme" not in slug.lower() and "widget" not in slug.lower()
    json_text = (folder / "daily-2026-04-15.json").read_text()
    md_text = (folder / "daily-2026-04-15.md").read_text()
    doc = json.loads(json_text)
    assert doc["repo"] == masked
    for text in (json_text, md_text):
        lowered = text.lower()
        assert "acme" not in lowered
        assert "widget" not in lowered
        assert "alice-acme" not in lowered
        assert masked in text
    assert "hidden:" in doc["narrative"]
    assert "src/app.py" in doc["narrative"]


def test_idempotent_by_hash_keeps_mtime_and_content(tmp_path):
    db, _ = _seed(tmp_path)
    out = tmp_path / "out"
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget", now="2026-04-20T10:00:00Z")
    folder = out / repo_slug("acme/widget")
    json_path = folder / "daily-2026-04-15.json"
    md_path = folder / "daily-2026-04-15.md"
    old_json = json_path.read_text()
    old_md = md_path.read_text()
    os.utime(json_path, (1_000_000_000, 1_000_000_000))
    os.utime(md_path, (1_000_000_000, 1_000_000_000))

    report = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget", now="2026-04-20T11:11:11Z")
    assert report["written"] == 0 and report["unchanged"] == 1
    assert json_path.stat().st_mtime == 1_000_000_000
    assert md_path.stat().st_mtime == 1_000_000_000
    assert json_path.read_text() == old_json
    assert md_path.read_text() == old_md
    assert old_json == json_path.read_text()
    # No temp files left behind.
    assert not [p for p in folder.iterdir() if p.name.endswith(".tmp")]


def test_l2_digest_is_replaced_when_l3_appears(tmp_path):
    db, ids = _seed(tmp_path)
    store = GitStore(db_path=db)
    aid = ids["acme/widget"]
    store.delete_cached(aid, "2026-04-15", "daily")
    _store_digest(store, aid, "2026-04-15", level=2, text="L2 original")
    store.close()
    out = tmp_path / "out"
    first = _run(db, out, since="2026-04-15", until="2026-04-15",
                 repo_filter="acme/widget", min_level=2)
    assert first["written"] == 1
    folder = out / repo_slug("acme/widget")
    json_path = folder / "daily-2026-04-15.json"
    md_path = folder / "daily-2026-04-15.md"
    assert json.loads(json_path.read_text())["level"] == 2
    assert json.loads(json_path.read_text())["narrative"] == "L2 original"
    os.utime(json_path, (1_000_000_000, 1_000_000_000))
    os.utime(md_path, (1_000_000_000, 1_000_000_000))

    store = GitStore(db_path=db)
    _store_digest(store, aid, "2026-04-15", level=3, narrative="L3 nueva")
    store.close()
    second = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget", min_level=2)
    assert second["written"] == 1 and second["unchanged"] == 0
    doc = json.loads(json_path.read_text())
    assert doc["level"] == 3 and doc["narrative"] == "L3 nueva"
    assert "L3 nueva" in md_path.read_text()
    assert json_path.stat().st_mtime != 1_000_000_000
    assert md_path.stat().st_mtime != 1_000_000_000


def test_never_calls_the_llm(tmp_path, monkeypatch):
    db, _ = _seed(tmp_path)
    from hub.digests import export as export_mod
    assert "engine" not in export_mod.__dict__
    assert "llm" not in export_mod.__dict__

    def boom(*_args, **_kw):
        raise AssertionError("the export must never call the LLM")

    monkeypatch.setattr("hub.integrations.build_llm_client", boom)
    monkeypatch.setattr("hub.digests.llm.generate_daily_narrative", boom)
    monkeypatch.setattr("hub.digests.llm.generate_weekly_narrative", boom)
    monkeypatch.setattr("hub.digests.engine.DigestEngine.get_daily_digest", boom)
    monkeypatch.setattr("hub.digests.engine.DigestEngine.get_weekly_digest", boom)
    monkeypatch.setattr("hub.integrations.local_llm_client.LocalLLMClient.chat", boom)
    monkeypatch.setattr("hub.integrations.openai_compat_client.OpenAICompatClient.chat", boom)

    out = tmp_path / "out"
    report = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget")
    assert report["written"] == 1

    from hub import cli
    monkeypatch.setattr(GitStore, "DEFAULT_DB_PATH", db)
    monkeypatch.setattr("hub.config.load_config", lambda: HubConfig())
    args = argparse.Namespace(
        since="2026-04-15", until="2026-04-15", period="daily",
        repo="acme/widget", dir=str(tmp_path / "cli-out"), min_level=3)
    assert cli.cmd_digest_export(args) == 0
    assert (tmp_path / "cli-out" / repo_slug("acme/widget")
            / "daily-2026-04-15.json").is_file()


def test_no_absolute_paths_or_host_data_in_output(tmp_path):
    db, ids = _seed(tmp_path)
    store = GitStore(db_path=db)
    _store_digest(store, ids["acme/widget"], "2026-04-15",
                  narrative="Se tocaron src/app.py y docs/README.md.")
    store.close()
    out = tmp_path / "out"
    lines = []
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget", emit=lines.append)
    folder = out / repo_slug("acme/widget")
    for path in (folder / "daily-2026-04-15.json",
                 folder / "daily-2026-04-15.md"):
        text = path.read_text()
        assert str(tmp_path) not in text
        assert "/Users/" not in text and "/home/" not in text
        assert "/tmp/" not in text and "/private/" not in text
        assert "file://" not in text
    report = "\n".join(lines)
    assert str(tmp_path) not in report and str(out) not in report
    assert "escritos=1" in report and "sin cambios=0" in report
    assert "salteados por nivel=0" in report


def test_permissions_and_atomic_write(tmp_path):
    db, _ = _seed(tmp_path)
    out = tmp_path / "nested" / "out"
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget")
    folder = out / repo_slug("acme/widget")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    for name in ("daily-2026-04-15.json", "daily-2026-04-15.md"):
        path = folder / name
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not [p for p in folder.iterdir() if p.name.endswith(".tmp")]


def test_cli_help_lists_digest_export(monkeypatch, capsys):
    from hub import cli
    with pytest.raises(SystemExit):
        with monkeypatch.context():
            monkeypatch.setattr("sys.argv", ["mool", "digest", "export", "--help"])
            cli.main()
    out = capsys.readouterr().out
    for flag in ("--since", "--until", "--period", "--repo", "--dir", "--min-level"):
        assert flag in out


def test_partial_pair_repair_keeps_exported_at_coherent(tmp_path):
    db, _ = _seed(tmp_path)
    out = tmp_path / "out"
    _run(db, out, since="2026-04-15", until="2026-04-15",
         repo_filter="acme/widget", now="2026-04-20T10:00:00Z")
    folder = out / repo_slug("acme/widget")
    json_path = folder / "daily-2026-04-15.json"
    md_path = folder / "daily-2026-04-15.md"
    first_stamp = json.loads(json_path.read_text())["exported_at"]
    assert first_stamp == "2026-04-20T10:00:00Z"

    json_path.unlink()
    report = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget", now="2026-04-21T11:00:00Z")
    assert report["written"] == 1
    json_doc = json.loads(json_path.read_text())
    md_text = md_path.read_text()
    assert json_doc["exported_at"] == first_stamp
    assert f'exported_at: "{first_stamp}"' in md_text

    md_path.unlink()
    report = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget", now="2026-04-22T12:00:00Z")
    assert report["written"] == 1
    assert json.loads(json_path.read_text())["exported_at"] == first_stamp
    assert f'exported_at: "{first_stamp}"' in md_path.read_text()

    os.utime(json_path, (1_000_000_000, 1_000_000_000))
    os.utime(md_path, (1_000_000_000, 1_000_000_000))
    report = _run(db, out, since="2026-04-15", until="2026-04-15",
                  repo_filter="acme/widget", now="2026-04-23T13:00:00Z")
    assert report["unchanged"] == 1 and report["written"] == 0
    assert json_path.stat().st_mtime == 1_000_000_000
    assert md_path.stat().st_mtime == 1_000_000_000


def test_slug_does_not_collide_when_slash_position_differs(tmp_path):
    assert repo_slug("a-b/c") == "a-b__c"
    assert repo_slug("a/b-c") == "a__b-c"
    assert repo_slug("a-b/c") != repo_slug("a/b-c")
    db = tmp_path / "github.db"
    store = GitStore(db_path=db)
    for owner, name in (("a-b", "c"), ("a", "b-c")):
        rid = store.register_repo(RepoConfig(
            path=f"/Users/u/work/{owner}/{name}",
            remote_url=f"github.com/{owner}/{name}",
            owner=owner, repo=name, added_at="2026-01-01T00:00:00"))
        _store_digest(store, rid, "2026-04-15",
                      narrative=f"L3 {owner}/{name}")
    store.close()
    out = tmp_path / "out"
    report = _run(db, out, since="2026-04-15", until="2026-04-15")
    assert report["written"] == 2
    assert sorted(p.name for p in out.iterdir()) == ["a-b__c", "a__b-c"]
    doc_left = json.loads(
        (out / "a-b__c" / "daily-2026-04-15.json").read_text())
    doc_right = json.loads(
        (out / "a__b-c" / "daily-2026-04-15.json").read_text())
    assert doc_left["repo"] == "a-b/c"
    assert doc_right["repo"] == "a/b-c"


def test_hash_and_render_are_deterministic():
    doc = {
        "schema": SCHEMA, "repo": "acme/widget", "period": "daily",
        "date": "2026-04-15", "level": 3, "narrative": "hola",
        "figures": {"commits": 1, "lines_added": 2, "lines_removed": 0,
                    "authors": 1, "prs_merged": 0, "prs_opened": 0,
                    "issues_closed": 0, "issues_opened": 0},
        "generated_at": "2026-04-15T10:00:00Z",
        "exported_at": "2026-04-15T11:00:00Z",
        "moolmesh_version": "1.41.0",
    }
    other = {**doc, "exported_at": "2026-04-15T12:00:00Z"}
    assert content_hash(doc) == content_hash(other)
    assert dumps(doc) == dumps(doc)
    assert render_markdown(doc).endswith("hola\n")
