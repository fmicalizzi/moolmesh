"""Config [llm] + [[llm.servers]] and build_llm_client wiring."""
from __future__ import annotations

import logging

import pytest

from hub.config import HubConfig, load_config, save_config
from hub.integrations import (LocalLLMClient, build_llm_client,
                              create_llm_client)
from hub.integrations.ollama_client import OllamaCloudClient
from hub.integrations.openai_compat_client import OpenAICompatClient


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    import hub.config as config_module
    config_dir = tmp_path / ".moolmesh"
    config_dir.mkdir()
    config_path = config_dir / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    return config_path


LLM_LOCAL_TOML = """[llm]
provider = "qwen_local"

[[llm.servers]]
name = "primary"
url = "https://llm-a.example.ts.net/v1"
model = "model-a"
key_file = "~/.config/llm/keys.env"
key_var = "MODEL_A_KEY"
timeout = 120
max_concurrent = 3
local = true

[[llm.servers]]
name = "backup"
url = "https://llm-b.example.ts.net:8449/v1"
model = "model-b"
key_env = "MODEL_B_KEY"
local = true
"""


def test_llm_servers_parse_order_and_roundtrip(isolated_config):
    isolated_config.write_text(LLM_LOCAL_TOML, encoding="utf-8")
    config = load_config()
    assert config.llm_provider == "qwen_local"
    assert [s["name"] for s in config.llm_servers] == ["primary", "backup"]
    first, second = config.llm_servers
    assert first["url"] == "https://llm-a.example.ts.net/v1"
    assert first["model"] == "model-a"
    assert first["key_file"] == "~/.config/llm/keys.env"
    assert first["key_var"] == "MODEL_A_KEY"
    assert first["timeout"] == 120.0
    assert first["max_concurrent"] == 3
    assert first["local"] is True
    assert second["url"] == "https://llm-b.example.ts.net:8449/v1"
    assert second["model"] == "model-b"
    assert second["key_env"] == "MODEL_B_KEY"

    save_config(config)
    text = isolated_config.read_text(encoding="utf-8")
    assert "[llm]" in text and "[[llm.servers]]" in text
    assert 'name = "primary"' in text and 'name = "backup"' in text
    again = load_config()
    assert again.llm_servers == config.llm_servers
    assert again.llm_provider == "qwen_local"


@pytest.mark.parametrize("bad", [
    'timeout = 0', 'timeout = "slow"', 'max_concurrent = 0',
    'max_concurrent = 1.5', 'local = "yes"',
])
def test_llm_servers_invalid_optional_fields_fall_back(
        isolated_config, bad, caplog):
    isolated_config.write_text(
        '[llm]\nprovider = "qwen_local"\n[[llm.servers]]\n'
        'name = "primary"\nurl = "https://llm-a.example.ts.net/v1"\n'
        'model = "model-a"\n' + bad + "\n",
        encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="hub.Config"):
        assert load_config().llm_servers == []
    assert "[llm] llm_servers inválido" in caplog.text


def test_llm_servers_invalid_entries_fall_back(isolated_config):
    isolated_config.write_text(
        '[llm]\nservers = "nope"\n', encoding="utf-8")
    assert load_config().llm_servers == []
    isolated_config.write_text(
        '[llm]\n[[llm.servers]]\nname = 3\nurl = "https://llm-a.example.ts.net/v1"\n'
        'model = "model-a"\n', encoding="utf-8")
    assert load_config().llm_servers == []
    isolated_config.write_text(
        '[llm]\nservers = ["nope"]\n', encoding="utf-8")
    assert load_config().llm_servers == []


def test_default_config_has_no_llm_servers_and_keeps_serialization(
        isolated_config):
    config = HubConfig()
    assert config.llm_servers == []
    save_config(config)
    text = isolated_config.read_text(encoding="utf-8")
    assert "[[llm.servers]]" not in text
    assert load_config().llm_servers == []


def test_create_and_build_llm_client_accept_qwen_local_without_api_key():
    servers = [{
        "name": "primary",
        "url": "https://llm-a.example.ts.net/v1",
        "model": "model-a",
        "key_env": "MODEL_A_KEY",
    }]
    client = create_llm_client("qwen_local", servers=servers)
    assert isinstance(client, LocalLLMClient)
    assert [s.name for s in client.servers] == ["primary"]

    config = HubConfig(
        llm_provider="qwen_local",
        llm_api_url="https://external.example/v1",
        llm_model="external-model",
        llm_api_key="",
        llm_servers=servers,
    )
    built = build_llm_client(config)
    assert isinstance(built, LocalLLMClient)
    assert built.servers[0].model == "model-a"

    with pytest.raises(ValueError, match="llm.servers"):
        create_llm_client("qwen_local", servers=[])
    with pytest.raises(ValueError, match="llm.servers"):
        build_llm_client(HubConfig(llm_provider="qwen_local"))


def test_build_llm_client_keeps_ollama_and_openai_paths():
    ollama = build_llm_client(HubConfig(
        llm_provider="ollama",
        llm_api_url="https://ollama.com/api",
        llm_model="qwen3.5:35b-cloud",
        llm_api_key="key",
    ))
    assert isinstance(ollama, OllamaCloudClient)
    openai = build_llm_client(HubConfig(
        llm_provider="openai",
        llm_api_url="https://api.openai.com/v1",
        llm_model="gpt-4.1-mini",
        llm_api_key="key",
    ))
    assert isinstance(openai, OpenAICompatClient)
    assert build_llm_client(HubConfig(
        llm_provider="openai",
        llm_api_url="https://api.openai.com/v1",
        llm_model="gpt-4.1-mini",
        llm_api_key="",
    )) is None


def test_config_never_stores_secret_value(isolated_config, monkeypatch):
    secret = "very-private-key-value"
    monkeypatch.setenv("MODEL_A_KEY", secret)
    config = HubConfig(
        llm_provider="qwen_local",
        llm_servers=[{
            "name": "primary",
            "url": "https://llm-a.example.ts.net/v1",
            "model": "model-a",
            "key_env": "MODEL_A_KEY",
        }],
    )
    save_config(config)
    text = isolated_config.read_text(encoding="utf-8")
    assert "MODEL_A_KEY" in text
    assert secret not in text
    assert secret not in repr(config)
    assert secret not in repr(build_llm_client(config))
