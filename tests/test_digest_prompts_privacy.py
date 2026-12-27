"""Digest prompts: Spanish, anti-invention, real items, weekly context and privacy."""
from __future__ import annotations

import pytest

from hub.cache.git_store import GitStore
from hub.config import RepoConfig
from hub.digests.engine import DigestEngine
from hub.digests.privacy import mask_repo_text
from hub.integrations.local_llm_client import LocalLLMClient
from hub.integrations.openai_compat_client import OpenAICompatClient
from hub.llm_servers import LLMServer
from tests.test_local_llm_client import _ok, stub_llm


class _CaptureClient:
    def __init__(self, reply="narrativa", local=True):
        self.is_local = local
        self.reply = reply
        self.messages = None

    def chat(self, messages, max_tokens=500):
        self.messages = messages
        return self.reply


def _pr(number, title, author, merged=None, created="2026-04-16T09:00:00"):
    return {
        "number": number, "title": title, "author": author,
        "assignees": "[]", "labels": "[]", "state": "closed" if merged else "open",
        "created_at": created, "updated_at": merged or created,
        "closed_at": merged, "body": "",
        "is_pull_request": 1, "pr_state": "merged" if merged else "open",
        "pr_merged_at": merged,
    }


def _issue(number, title, state, author, created, closed=None):
    return {
        "number": number, "title": title, "author": author,
        "assignees": "[]", "labels": "[]", "state": state,
        "created_at": created, "updated_at": closed or created,
        "closed_at": closed, "body": "", "is_pull_request": 0,
    }


def _seed(tmp_path, owner="acme", repo="widget", commits=None, issues=None):
    store = GitStore(tmp_path / "github.db")
    rid = store.register_repo(RepoConfig(
        path=f"/tmp/{repo}-{owner}",
        remote_url=f"github.com/{owner}/{repo}",
        owner=owner, repo=repo, added_at="2026-01-01T00:00:00"))
    if commits is None:
        commits = [{
            "sha": "abc123", "author_name": "alice-acme",
            "author_email": "a@example.com",
            "timestamp": "2026-04-16T10:00:00", "message": "fix widget",
            "branch": "feature/acme-widget",
            "insertions": 10, "deletions": 2,
            "files": [{"file_path": "acme/widget/src/app.py",
                       "insertions": 10, "deletions": 2}],
        }]
    store.store_commits(rid, commits)
    if issues is None:
        issues = [
            _pr(1, "Fix acme/widget auth bug", "alice-acme",
                merged="2026-04-16T12:00:00"),
            _issue(2, "acme widget: add cache", "closed", "bob",
                   "2026-04-16T09:00:00", closed="2026-04-16T13:00:00"),
            _issue(3, "Open widget issue", "open", "alice-acme",
                   "2026-04-16T11:00:00"),
        ]
    store.upsert_issues(rid, issues)
    return store, rid


def _daily_prompt(client):
    return client.messages[1]["content"]


def _system_prompt(client):
    return client.messages[0]["content"]


def test_daily_prompt_names_real_prs_and_issues_with_number_and_title(tmp_path):
    store, rid = _seed(tmp_path)
    client = _CaptureClient(local=True)
    engine = DigestEngine(store, client)
    digest = engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
    assert digest["level"] == 3
    prompt = _daily_prompt(client)
    system = _system_prompt(client)
    assert "español" in system.lower()
    assert "No inventes" in system
    assert "únicamente los datos" in prompt or "únicamente los datos" in system
    assert '#1 "Fix acme/widget auth bug"' in prompt
    assert '#2 "acme widget: add cache"' in prompt
    assert '#3 "Open widget issue"' in prompt
    store.close()


def test_weekly_prompt_names_real_items_and_drops_unsupported_asks(tmp_path):
    store, rid = _seed(tmp_path)
    client = _CaptureClient(local=True)
    engine = DigestEngine(store, client)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget")
    prompt = _daily_prompt(client)
    system = _system_prompt(client)
    assert "español" in system.lower()
    assert "No inventes" in system
    assert '#1: "Fix acme/widget auth bug"' in prompt
    assert '#2: "acme widget: add cache"' in prompt
    assert '#3: "Open widget issue"' in prompt
    lowered = system.lower()
    assert "velocidad de review" not in lowered
    assert "tendencia vs semanas anteriores" not in lowered
    assert "tendencia contra semanas anteriores" not in lowered
    store.close()


def test_daily_and_weekly_prompts_forbid_speculation_without_cause_bait():
    from hub.digests.llm import SYSTEM_PROMPT_DAILY, SYSTEM_PROMPT_WEEKLY
    forbidden_words = (
        "probablemente", "sugiere", "posiblemente", "parece",
        "podría deberse",
    )
    cause_bait = (
        "explicá", "explica", "explicar", "implicación", "priorizar",
        "priorizarse", "conviene priorizar", "analizá", "análisis",
        "perspectiva",
    )
    for system in (SYSTEM_PROMPT_DAILY, SYSTEM_PROMPT_WEEKLY):
        lowered = system.lower()
        assert "regla de no especulación" in lowered
        assert "solo\nhechos" in lowered or "solo hechos" in lowered
        assert "causas, motivos ni" in lowered and "intenciones" in lowered
        assert "si algo no está en los datos, no" in lowered
        for word in forbidden_words:
            assert word in lowered
        for bait in cause_bait:
            assert bait not in lowered, (bait, system)


def test_weekly_context_uses_previous_l3_when_it_exists(tmp_path):
    store, rid = _seed(tmp_path)
    store.store_digest(rid, "2026-04-06", "weekly", 3, {
        "level": 3, "period": "weekly", "date": "2026-04-06",
        "narrative": "Semana anterior: se entregó el plan acme/widget",
        "text": "Semana anterior: se entregó el plan acme/widget",
        "stats": {},
    })
    client = _CaptureClient(local=True)
    engine = DigestEngine(store, client)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget",
                             force_refresh=True)
    prompt = _daily_prompt(client)
    assert "Contexto de la semana anterior (2026-04-06" in prompt
    assert "Semana anterior: se entregó el plan acme/widget" in prompt
    assert "qué siguió" in prompt.lower()
    store.close()


def test_weekly_context_falls_back_to_previous_l2_figures(tmp_path):
    commits = [
        {"sha": "p1", "author_name": "Alice", "author_email": "a@example.com",
         "timestamp": "2026-04-06T10:00:00", "message": "prev one",
         "files": []},
        {"sha": "p2", "author_name": "Alice", "author_email": "a@example.com",
         "timestamp": "2026-04-07T10:00:00", "message": "prev two",
         "files": []},
        {"sha": "c1", "author_name": "Bob", "author_email": "b@example.com",
         "timestamp": "2026-04-16T10:00:00", "message": "current",
         "files": []},
    ]
    issues = [
        _pr(7, "Prev PR", "alice", merged="2026-04-07T12:00:00",
            created="2026-04-06T09:00:00"),
        _issue(9, "Current issue", "closed", "bob",
               "2026-04-16T09:00:00", closed="2026-04-16T12:00:00"),
    ]
    store, rid = _seed(tmp_path, commits=commits, issues=issues)
    client = _CaptureClient(local=True)
    engine = DigestEngine(store, client)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget",
                             force_refresh=True)
    prompt = _daily_prompt(client)
    assert "Contexto de la semana anterior (2026-04-06" in prompt
    assert "Commits: 2" in prompt
    assert "PRs mergeados: 1" in prompt
    assert '#7 "Prev PR"' in prompt
    store.close()


def test_hide_project_names_masks_prompts_with_qwen_local(tmp_path):
    store, rid = _seed(tmp_path)
    store.store_digest(rid, "2026-04-06", "weekly", 3, {
        "level": 3, "period": "weekly", "date": "2026-04-06",
        "narrative": "La semana pasada se cerró acme/widget",
        "text": "La semana pasada se cerró acme/widget", "stats": {}})
    with stub_llm([_ok("narrativa")]) as stub:
        client = LocalLLMClient([
            LLMServer(name="primary", url=stub.url, model="model-a")])
        engine = DigestEngine(store, client, hide_project_names=True)
        engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
        engine.get_weekly_digest(rid, "2026-04-13", "acme/widget")
        prompts = [hit["body"]["messages"][1]["content"]
                   for hit in stub.hits]
    assert len(prompts) == 2
    for prompt in prompts:
        assert "acme/widget" not in prompt
        assert "acme" not in prompt
        assert "widget" not in prompt
        assert "hidden:" in prompt
    store.close()


def test_external_provider_without_hide_still_masks_prompt(tmp_path):
    store, rid = _seed(tmp_path)
    with stub_llm([_ok("narrativa")]) as stub:
        client = OpenAICompatClient(
            api_url=stub.url, model="model-a", api_key="test-key")
        engine = DigestEngine(store, client, hide_project_names=False)
        engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
        prompt = stub.hits[0]["body"]["messages"][1]["content"]
    assert "acme/widget" not in prompt
    assert "acme" not in prompt
    assert "widget" not in prompt
    assert "hidden:" in prompt
    store.close()


def test_qwen_local_without_hide_sends_real_names(tmp_path):
    store, rid = _seed(tmp_path)
    with stub_llm([_ok("narrativa")]) as stub:
        client = LocalLLMClient([
            LLMServer(name="primary", url=stub.url, model="model-a")])
        engine = DigestEngine(store, client, hide_project_names=False)
        engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
        prompt = stub.hits[0]["body"]["messages"][1]["content"]
    assert "Repo: acme/widget" in prompt
    assert "feature/acme-widget" in prompt
    assert "acme/widget/src/app.py" in prompt
    assert '#1 "Fix acme/widget auth bug"' in prompt
    store.close()


def _underscore_seed(tmp_path):
    commits = [{
        "sha": "u1", "author_name": "ACME_bot",
        "author_email": "bot@example.com",
        "timestamp": "2026-04-16T10:00:00", "message": "acme_widget docs",
        "branch": "feature/acme_widget",
        "insertions": 3, "deletions": 1,
        "files": [{"file_path": "src/widget_helper.py",
                   "insertions": 3, "deletions": 1}],
    }]
    issues = [
        _pr(5, "acme_widget docs", "ACME_bot", merged="2026-04-16T12:00:00"),
        _issue(6, "acme_widget docs followup", "closed", "ACME_bot",
               "2026-04-16T09:00:00", closed="2026-04-16T13:00:00"),
        _issue(7, "Open acme_widget docs", "open", "ACME_bot",
               "2026-04-16T11:00:00"),
    ]
    return _seed(tmp_path, commits=commits, issues=issues)


def test_mask_repo_text_handles_underscore_unicode_and_camelcase_limit():
    text = ("feature/acme_widget ACME_bot src/widget_helper.py "
            "acme_widget docs")
    masked = mask_repo_text(text, "acme/widget")
    assert "acme" not in masked.lower()
    assert "widget" not in masked.lower()
    assert masked.count("hidden:") == 6

    unicode_masked = mask_repo_text("café_widget", "café/widget")
    assert "café" not in unicode_masked.lower()
    assert "widget" not in unicode_masked.lower()
    assert mask_repo_text("caféé", "café/widget") == "caféé"

    assert mask_repo_text("acmeWidget", "acme/widget") == "acmeWidget"
    assert mask_repo_text("WidgetHelper", "acme/widget") == "WidgetHelper"


@pytest.mark.parametrize("hide,local", [(True, True), (False, False)])
def test_underscore_identifiers_masked_in_daily_and_weekly_prompts(
        tmp_path, hide, local):
    store, rid = _underscore_seed(tmp_path)
    store.store_digest(rid, "2026-04-06", "weekly", 3, {
        "level": 3, "period": "weekly", "date": "2026-04-06",
        "narrative": ("Semana previa: feature/acme_widget, ACME_bot, "
                      "src/widget_helper.py, acme_widget docs"),
        "text": ("Semana previa: feature/acme_widget, ACME_bot, "
                 "src/widget_helper.py, acme_widget docs"),
        "stats": {},
    })
    client = _CaptureClient(local=local)
    engine = DigestEngine(store, client, hide_project_names=hide)
    engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
    daily = _daily_prompt(client)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget",
                             force_refresh=True)
    weekly = _daily_prompt(client)
    for prompt in (daily, weekly):
        lowered = prompt.lower()
        assert "acme" not in lowered
        assert "widget" not in lowered
        assert "hidden:" in lowered
    store.close()


@pytest.mark.parametrize("hide,local", [(True, True), (False, False)])
def test_weekly_context_l3_underscore_is_masked(tmp_path, hide, local):
    store, rid = _underscore_seed(tmp_path)
    store.store_digest(rid, "2026-04-06", "weekly", 3, {
        "level": 3, "period": "weekly", "date": "2026-04-06",
        "narrative": ("Contexto previo: feature/acme_widget y ACME_bot en "
                      "src/widget_helper.py; acme_widget docs"),
        "text": ("Contexto previo: feature/acme_widget y ACME_bot en "
                 "src/widget_helper.py; acme_widget docs"),
        "stats": {},
    })
    client = _CaptureClient(local=local)
    engine = DigestEngine(store, client, hide_project_names=hide)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget",
                             force_refresh=True)
    prompt = _daily_prompt(client)
    lowered = prompt.lower()
    assert "fuente: L3" in prompt
    assert "acme" not in lowered
    assert "widget" not in lowered
    assert "hidden:" in lowered
    store.close()


@pytest.mark.parametrize("hide,local", [(True, True), (False, False)])
def test_weekly_context_l2_underscore_is_masked(tmp_path, hide, local):
    commits = [
        {"sha": "p1", "author_name": "ACME_bot",
         "author_email": "bot@example.com",
         "timestamp": "2026-04-07T10:00:00", "message": "prev",
         "files": [{"file_path": "src/widget_helper.py",
                    "insertions": 1, "deletions": 0}]},
        {"sha": "c1", "author_name": "Bob",
         "author_email": "bob@example.com",
         "timestamp": "2026-04-16T10:00:00", "message": "current",
         "files": []},
    ]
    issues = [
        _pr(7, "acme_widget docs", "ACME_bot",
            merged="2026-04-07T12:00:00", created="2026-04-06T09:00:00"),
        _issue(8, "Current issue", "closed", "Bob",
               "2026-04-16T09:00:00", closed="2026-04-16T12:00:00"),
    ]
    store, rid = _seed(tmp_path, commits=commits, issues=issues)
    client = _CaptureClient(local=local)
    engine = DigestEngine(store, client, hide_project_names=hide)
    engine.get_weekly_digest(rid, "2026-04-13", "acme/widget",
                             force_refresh=True)
    prompt = _daily_prompt(client)
    lowered = prompt.lower()
    assert "fuente: L2" in prompt
    assert "acme" not in lowered
    assert "widget" not in lowered
    assert "hidden:" in lowered
    store.close()


@pytest.mark.parametrize("hide,local", [(True, True), (False, False)])
def test_repo_name_with_underscore_masked_inside_longer_identifier(
        tmp_path, hide, local):
    commits = [{
        "sha": "u1", "author_name": "ACME_bot",
        "author_email": "bot@example.com",
        "timestamp": "2026-04-16T10:00:00", "message": "rollout",
        "branch": "feature/my_widget_services",
        "insertions": 2, "deletions": 0,
        "files": [{"file_path": "src/my_widget_helper.py",
                   "insertions": 2, "deletions": 0}],
    }]
    issues = [
        _pr(9, "my_widget_services rollout", "ACME_bot",
            merged="2026-04-16T12:00:00"),
        _issue(10, "prefix_my_widget docs", "closed", "ACME_bot",
               "2026-04-16T09:00:00", closed="2026-04-16T13:00:00"),
    ]
    store, rid = _seed(
        tmp_path, owner="acme", repo="my_widget",
        commits=commits, issues=issues)
    client = _CaptureClient(local=local)
    engine = DigestEngine(store, client, hide_project_names=hide)
    engine.get_daily_digest(rid, "2026-04-16", "acme/my_widget")
    prompt = _daily_prompt(client)
    lowered = prompt.lower()
    assert "my_widget" not in lowered
    assert "acme" not in lowered
    assert "widget" not in lowered
    assert "hidden:" in lowered
    store.close()


def test_qwen_local_without_hide_keeps_underscore_real_names(tmp_path):
    store, rid = _underscore_seed(tmp_path)
    with stub_llm([_ok("narrativa")]) as stub:
        client = LocalLLMClient([
            LLMServer(name="primary", url=stub.url, model="model-a")])
        engine = DigestEngine(store, client, hide_project_names=False)
        engine.get_daily_digest(rid, "2026-04-16", "acme/widget")
        prompt = stub.hits[0]["body"]["messages"][1]["content"]
    assert "feature/acme_widget" in prompt
    assert "ACME_bot" in prompt
    assert "src/widget_helper.py" in prompt
    assert "acme_widget docs" in prompt
    store.close()


def test_qwen_local_rejects_public_url_even_if_marked_local():
    with pytest.raises(ValueError, match="no es local"):
        LocalLLMClient([LLMServer(
            name="cloud", url="https://api.example.com/v1",
            model="model-a", local=True)])
