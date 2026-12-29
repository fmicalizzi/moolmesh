"""Config [tmux]: defaults, parsing, invalid values and round-trip."""
import hub.config as config_module
from hub.config import (HubConfig, _serialize_toml, load_config, save_config)


def _use_tmp_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    return path


def test_tmux_defaults():
    config = HubConfig()
    assert config.tmux_enabled is False
    assert config.tmux_hosts == []
    assert config.tmux_local_interval == 5.0
    assert config.tmux_remote_interval == 15.0
    assert config.tmux_capture_lines == 300
    assert config.tmux_max_chars == 6000
    assert config.tmux_agent_max_chars == 3000
    assert config.tmux_max_per_server == 2
    assert config.tmux_history_days == 7
    assert config.tmux_feed_hours == 24
    assert config.tmux_denylist_file == "~/.moolmesh/privacy-denylist.txt"
    assert config.tmux_privacy_match == "substring"
    assert config.tmux_dashboard_url == ""
    assert config.tmux_ssh_options == []
    assert config.tmux_llm_servers == []
    assert config.tmux_muted == []
    assert not hasattr(config, "tmux_api_key")


def test_tmux_parse_and_round_trip(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text(
        '''[tmux]
enabled = true
hosts = ["far-a", "far-b"]
local_interval = 2.5
remote_interval = 20
capture_lines = 120
max_chars = 4000
agent_max_chars = 2000
max_per_server = 3
history_days = 14
feed_hours = 36
denylist_file = "~/.moolmesh/deny.txt"
dashboard_url = "http://localhost:5200"
ssh_options = ["-p", "2222"]
muted = ["devbox:lab:w", "far:work:api"]

[[tmux.llm_servers]]
name = "srv-a"
url = "http://localhost:11434/v1"
model = "model-a"
key_file = "~/.moolmesh/key-a"
key_var = "SRV_A_KEY"

[[tmux.llm_servers]]
name = "srv-b"
url = "http://localhost:11434/v1"
model = "model-b"
key_file = ""
key_var = ""
''', encoding="utf-8")
    config = load_config()
    assert config.tmux_enabled is True
    assert config.tmux_hosts == ["far-a", "far-b"]
    assert config.tmux_local_interval == 2.5
    assert config.tmux_remote_interval == 20.0
    assert config.tmux_capture_lines == 120
    assert config.tmux_max_chars == 4000
    assert config.tmux_agent_max_chars == 2000
    assert config.tmux_max_per_server == 3
    assert config.tmux_history_days == 14
    assert config.tmux_feed_hours == 36
    assert config.tmux_denylist_file == "~/.moolmesh/deny.txt"
    assert config.tmux_dashboard_url == "http://localhost:5200"
    assert config.tmux_ssh_options == ["-p", "2222"]
    assert config.tmux_muted == ["devbox:lab:w", "far:work:api"]
    assert [s["name"] for s in config.tmux_llm_servers] == ["srv-a", "srv-b"]
    assert config.tmux_llm_servers[0]["key_file"] == "~/.moolmesh/key-a"
    assert config.tmux_llm_servers[0]["key_var"] == "SRV_A_KEY"

    save_config(config)
    text = path.read_text(encoding="utf-8")
    assert "[tmux]" in text and "[[tmux.llm_servers]]" in text
    tmux_block = text.split("[tmux]", 1)[1]
    assert "api_key" not in tmux_block
    again = load_config()
    assert again.tmux_llm_servers == config.tmux_llm_servers
    for field in ("tmux_enabled", "tmux_hosts", "tmux_local_interval",
                  "tmux_remote_interval", "tmux_capture_lines",
                  "tmux_max_chars", "tmux_agent_max_chars",
                  "tmux_max_per_server", "tmux_history_days",
                  "tmux_feed_hours", "tmux_denylist_file",
                  "tmux_dashboard_url", "tmux_ssh_options", "tmux_muted"):
        assert getattr(again, field) == getattr(config, field)


def test_tmux_invalid_values_fall_back_to_defaults(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text(
        '''[tmux]
enabled = "yes"
hosts = "not-a-list"
local_interval = "fast"
remote_interval = -3
capture_lines = 0
max_chars = true
agent_max_chars = "lots"
max_per_server = -1
history_days = 1.5
feed_hours = "nope"
denylist_file = 42
dashboard_url = ["x"]
ssh_options = [1, 2]
muted = "not-a-list"
llm_servers = "nope"
''', encoding="utf-8")
    config = load_config()
    defaults = HubConfig()
    assert config.tmux_enabled == defaults.tmux_enabled
    assert config.tmux_hosts == defaults.tmux_hosts
    assert config.tmux_local_interval == defaults.tmux_local_interval
    assert config.tmux_remote_interval == defaults.tmux_remote_interval
    assert config.tmux_capture_lines == defaults.tmux_capture_lines
    assert config.tmux_max_chars == defaults.tmux_max_chars
    assert config.tmux_agent_max_chars == defaults.tmux_agent_max_chars
    assert config.tmux_max_per_server == defaults.tmux_max_per_server
    assert config.tmux_history_days == defaults.tmux_history_days
    assert config.tmux_feed_hours == defaults.tmux_feed_hours
    assert config.tmux_denylist_file == defaults.tmux_denylist_file
    assert config.tmux_dashboard_url == defaults.tmux_dashboard_url
    assert config.tmux_ssh_options == defaults.tmux_ssh_options
    assert config.tmux_muted == defaults.tmux_muted
    assert config.tmux_llm_servers == []


def test_tmux_llm_servers_invalid_entry_falls_back(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text('''[tmux]
[[tmux.llm_servers]]
name = "ok"
url = "http://localhost:1"
model = "m"
key_file = ""
key_var = ""

[[tmux.llm_servers]]
name = 5
''', encoding="utf-8")
    assert load_config().tmux_llm_servers == []


def test_config_without_tmux_is_byte_identical(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    assert "[tmux]" not in _serialize_toml(HubConfig())
    original = _serialize_toml(HubConfig(github_handle="ownerhandle"))
    path.write_text(original, encoding="utf-8")
    loaded = load_config()
    save_config(loaded)
    assert path.read_text(encoding="utf-8") == original


def test_tmux_feed_hours_fits_history_days(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text("[tmux]\nhistory_days = 1\nfeed_hours = 48\n",
                    encoding="utf-8")
    config = load_config()
    assert config.tmux_history_days == 1
    assert config.tmux_feed_hours == 24


def test_tmux_strings_are_escaped(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    config = HubConfig(tmux_enabled=True, tmux_hosts=['host "x"'],
                       tmux_dashboard_url='http://x/"q"',
                       tmux_llm_servers=[{
                           "name": "a\\b", "url": "http://x", "model": "m",
                           "key_file": 'C:\\key "a"', "key_var": "K"}])
    save_config(config)
    loaded = load_config()
    assert loaded.tmux_hosts == ['host "x"']
    assert loaded.tmux_dashboard_url == 'http://x/"q"'
    assert loaded.tmux_llm_servers[0]["name"] == "a\\b"
    assert loaded.tmux_llm_servers[0]["key_file"] == 'C:\\key "a"'


def test_tmux_llm_servers_new_fields_round_trip(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text('[tmux]\n[[tmux.llm_servers]]\nname = "cloud"\nurl = "https://openrouter.ai/api/v1"\nmodel = "m"\nkey_env = "OPENROUTER_KEY"\ntimeout = 30\nmax_concurrent = 4\nlocal = false\n', encoding="utf-8")
    config = load_config()
    server = config.tmux_llm_servers[0]
    assert server["key_env"] == "OPENROUTER_KEY"
    assert server["timeout"] == 30.0
    assert server["max_concurrent"] == 4
    assert server["local"] is False
    save_config(config)
    assert load_config().tmux_llm_servers == config.tmux_llm_servers


def test_tmux_llm_servers_invalid_optional_fields_fall_back(
        tmp_path, monkeypatch):
    bad_entries = [
        'timeout = 0', 'timeout = "slow"', 'max_concurrent = 0',
        'max_concurrent = 1.5', 'local = "yes"',
    ]
    path = _use_tmp_config(tmp_path, monkeypatch)
    for extra in bad_entries:
        path.write_text(
            '[tmux]\n[[tmux.llm_servers]]\nname = "s"\n'
            'url = "http://localhost:1"\nmodel = "m"\n' + extra + "\n",
            encoding="utf-8")
        assert load_config().tmux_llm_servers == [], extra


def test_tmux_privacy_keys_parse_and_round_trip(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text('[tmux]\nprivacy = "own"\nprivacy_terms = ["acme"]\n', encoding="utf-8")
    cfg = load_config()
    assert cfg.tmux_privacy == "own" and cfg.tmux_privacy_terms == ["acme"]
    save_config(cfg)
    again = load_config()
    assert again.tmux_privacy == "own" and again.tmux_privacy_terms == ["acme"]
    path.write_text('[tmux]\nprivacy = "everything"\n', encoding="utf-8")
    assert load_config().tmux_privacy == "shared"


def test_tmux_privacy_match_parse_round_trip_and_invalid(tmp_path, monkeypatch):
    path = _use_tmp_config(tmp_path, monkeypatch)
    path.write_text('[tmux]\nprivacy_match = "segment"\n', encoding="utf-8")
    config = load_config()
    assert config.tmux_privacy_match == "segment"
    save_config(config)
    assert 'privacy_match = "segment"' in path.read_text(encoding="utf-8")
    assert load_config().tmux_privacy_match == "segment"
    for raw in ('"whole"', '"SubString"', "3", "true", '""'):
        path.write_text(f"[tmux]\nprivacy_match = {raw}\n", encoding="utf-8")
        assert load_config().tmux_privacy_match == "substring", raw
