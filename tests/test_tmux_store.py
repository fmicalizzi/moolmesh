"""TmuxStore: snapshot, history, prune and no screen content persisted."""
from pathlib import Path

from hub.tmux.model import (LIGHT_AMBER, LIGHT_GREEN, LIGHT_RED,
                            STATE_ACTIVE, STATE_IDLE, STATE_WAITING,
                            AgentLink, HostStatus, PaneRaw, Phrase, Signals)
from hub.tmux.store import TmuxStore


def _raw(pid="%1", host="devbox", session="lab", widx=0, pidx=0,
         command="claude", path="/tmp/acme/widget-services", content="screen",
         top=0, left=0):
    return PaneRaw(host=host, session=session, window_index=widx,
                   window_name="w", window_id="@1", pane_id=pid,
                   pane_index=pidx, pid=100, command=command, path=path,
                   title="t", active=True, dead=False, window_activity=1000,
                   width=80, height=24, content=content, pane_top=top,
                   pane_left=left)


def _sig(state=STATE_ACTIVE, light=LIGHT_GREEN, reasons=None, changed_at=1000.0,
         hash_="h", project="widget-services", private=False, agent=None,
         location="", category="otro"):
    return Signals(state=state, light=light, reasons=reasons or ["trabajando"],
                   content_hash=hash_, changed_at=changed_at, project=project,
                   location=location, category=category, private=private,
                   agent=agent)


def test_default_path_is_evaluated_at_construction(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    store = TmuxStore()
    try:
        assert store.db_path == tmp_path / ".moolmesh" / "tmux.db"
    finally:
        store.close()


def test_save_load_views_hosts_agent_and_phrase(tmp_path):
    db = tmp_path / "tmux.db"
    store = TmuxStore(db)
    link = AgentLink("claude", "sess-1", "acme", "busy")
    host = HostStatus("devbox", True, "ok", "", scanned_at=999.0)
    store.save_sweep(
        [host], [(_raw(), _sig(agent=link, location="proyecto acme",
                               category="servidor"))],
        now=1000.0)
    store.save_phrase("devbox/%1", Phrase(
        text="revisando", light=LIGHT_AMBER, reason="duda", generated_at=1010.0,
        server="srv-a", content_hash="h", error="", detail="87 % CPU, 2 tests"),
        llm_category="agente", llm_category_cmd="claude")
    store.save_summary("devbox/lab/@1", Phrase(
        text="resumen", generated_at=1011.0, server="srv-a", error="boom",
        bullets=["viñeta uno", "viñeta dos"], full_text="texto completo",
        pane_ids=["devbox/%1"], revision=4))
    store.close()

    store = TmuxStore(db)
    try:
        hosts, views = store.load_views()
        assert len(hosts) == 1 and hosts[0].host == "devbox"
        assert hosts[0].local is True and hosts[0].scanned_at == 999.0
        assert len(views) == 1
        view = views[0]
        assert view.raw.key == "devbox/%1" and view.raw.content == ""
        assert view.raw.command == "claude" and view.raw.width == 80
        assert view.raw.active is True and view.raw.dead is False
        assert view.signals.state == STATE_ACTIVE
        assert view.signals.light == LIGHT_GREEN
        assert view.signals.reasons == ["trabajando"]
        assert view.signals.agent == link
        assert view.signals.location == "proyecto acme"
        assert view.signals.category == "servidor"
        assert view.phrase is not None and view.phrase.text == "revisando"
        assert view.phrase.light == LIGHT_AMBER and view.phrase.reason == "duda"
        assert view.phrase.detail == "87 % CPU, 2 tests"
        assert view.phrase.llm_category == "agente"
        assert view.phrase.llm_category_cmd == "claude"
        phrases = store.load_phrases()
        assert phrases["devbox/%1"].content_hash == "h"
        assert phrases["devbox/%1"].detail == "87 % CPU, 2 tests"
        assert phrases["devbox/%1"].llm_category == "agente"
        assert phrases["devbox/%1"].llm_category_cmd == "claude"
        summaries = store.load_summaries()
        assert summaries["devbox/lab/@1"].text == "resumen"
        assert summaries["devbox/lab/@1"].error == "boom"
        assert summaries["devbox/lab/@1"].bullets == ["viñeta uno",
                                                     "viñeta dos"]
        assert summaries["devbox/lab/@1"].full_text == "texto completo"
        assert summaries["devbox/lab/@1"].pane_ids == ["devbox/%1"]
        assert summaries["devbox/lab/@1"].revision == 4
    finally:
        store.close()


def test_save_sweep_replaces_only_those_hosts(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        hosts_a = [HostStatus("a", True, "ok", "", scanned_at=1.0)]
        hosts_b = [HostStatus("b", False, "ok", "", scanned_at=1.0)]
        store.save_sweep(hosts_a, [(_raw("%1", "a"), _sig()),
                                   (_raw("%2", "a"), _sig())], now=10.0)
        store.save_sweep(hosts_b, [(_raw("%1", "b"), _sig())], now=10.0)

        store.save_sweep([HostStatus("a", True, "sin sesiones", "", 2.0)],
                         [(_raw("%1", "a"), _sig())], now=20.0)
        hosts, views = store.load_views()
        assert {h.host: h.status for h in hosts} == {
            "a": "sin sesiones", "b": "ok"}
        assert sorted(v.raw.key for v in views) == ["a/%1", "b/%1"]
        assert {v.raw.key for v in views} >= {"a/%1", "b/%1"}
    finally:
        store.close()


def test_history_only_on_state_or_light_change(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        host = [HostStatus("a", True, "ok", "", scanned_at=1.0)]
        store.save_sweep(host, [(_raw("%1", "a"), _sig())], now=10.0)
        store.save_sweep(host, [(_raw("%1", "a"), _sig())], now=20.0)
        rows = store._conn.execute("SELECT ts, state, light FROM history").fetchall()
        assert len(rows) == 1 and rows[0]["light"] == LIGHT_GREEN

        store.save_sweep(host, [(_raw("%1", "a"),
                                 _sig(STATE_WAITING, LIGHT_RED))], now=30.0)
        store.save_sweep(host, [(_raw("%1", "a"),
                                 _sig(STATE_WAITING, LIGHT_RED))], now=40.0)
        store.save_sweep(host, [(_raw("%1", "a"),
                                 _sig(STATE_IDLE, LIGHT_AMBER))], now=50.0)
        rows = store._conn.execute(
            "SELECT ts, state, light FROM history ORDER BY id").fetchall()
        assert [(r["ts"], r["state"], r["light"]) for r in rows] == [
            (10.0, STATE_ACTIVE, LIGHT_GREEN),
            (30.0, STATE_WAITING, LIGHT_RED),
            (50.0, STATE_IDLE, LIGHT_AMBER),
        ]
    finally:
        store.close()


def test_prune_deletes_only_old_history(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        store._conn.execute(
            "INSERT INTO history (ts, key, state, light) VALUES (?, ?, ?, ?)",
            (100.0, "a/%1", STATE_ACTIVE, LIGHT_GREEN))
        store._conn.execute(
            "INSERT INTO history (ts, key, state, light) VALUES (?, ?, ?, ?)",
            (900000.0, "a/%1", STATE_ACTIVE, LIGHT_GREEN))
        store._conn.commit()
        now = 1000000.0
        removed = store.prune(days=7, now=now)
        assert removed == 1
        left = store._conn.execute("SELECT ts FROM history").fetchall()
        assert [r["ts"] for r in left] == [900000.0]
    finally:
        store.close()


def test_screen_content_never_reaches_the_database_file(tmp_path):
    db = tmp_path / "tmux.db"
    store = TmuxStore(db)
    try:
        secret = "PANTALLA-SECRETA"
        host = [HostStatus("a", True, "ok", "", scanned_at=1.0)]
        store.save_sweep(host, [(_raw("%1", "a", content=secret),
                                 _sig(hash_="abc"))], now=10.0)
    finally:
        store.close()
    assert secret.encode() not in db.read_bytes()


def test_phrase_upsert_overwrites(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        store.save_phrase("k", Phrase("first", generated_at=1.0))
        store.save_phrase("k", Phrase("second", generated_at=2.0))
        store.save_summary("s", Phrase("one", generated_at=1.0))
        store.save_summary("s", Phrase("two", generated_at=2.0, error="e"))
        assert store.load_phrases()["k"].text == "second"
        summary = store.load_summaries()["s"]
        assert summary.text == "two" and summary.error == "e"
    finally:
        store.close()


def test_db_file_is_owner_only(tmp_path):
    import stat
    from hub.tmux.store import TmuxStore
    store = TmuxStore(tmp_path / "tmux.db")
    store.close()
    assert stat.S_IMODE((tmp_path / "tmux.db").stat().st_mode) == 0o600


_OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS hosts (
    host TEXT PRIMARY KEY,
    local INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL,
    scanned_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS panes (
    key TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    session TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    window_name TEXT NOT NULL,
    window_id TEXT NOT NULL,
    pane_id TEXT NOT NULL,
    pane_index INTEGER NOT NULL,
    pid INTEGER NOT NULL,
    command TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    active INTEGER NOT NULL,
    dead INTEGER NOT NULL,
    window_activity INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    state TEXT NOT NULL,
    light TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    changed_at REAL NOT NULL,
    project TEXT NOT NULL,
    private INTEGER NOT NULL,
    agent_json TEXT,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phrases (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    light TEXT,
    reason TEXT NOT NULL,
    generated_at REAL NOT NULL,
    server TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    error TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    generated_at REAL NOT NULL,
    server TEXT NOT NULL,
    error TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    key TEXT NOT NULL,
    state TEXT NOT NULL,
    light TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_ts ON history(ts);
"""


def test_old_database_gains_new_columns_and_keeps_rows(tmp_path):
    import sqlite3
    db = tmp_path / "tmux.db"
    conn = sqlite3.connect(db)
    conn.executescript(_OLD_SCHEMA)
    conn.execute(
        "INSERT INTO hosts (host, local, status, error, scanned_at) "
        "VALUES ('devbox', 1, 'ok', '', 999.0)")
    conn.execute(
        """INSERT INTO panes (key, host, session, window_index, window_name,
               window_id, pane_id, pane_index, pid, command, path, title,
               active, dead, window_activity, width, height, state, light,
               reasons_json, content_hash, changed_at, project, private,
               agent_json, updated_at)
           VALUES ('devbox/%1', 'devbox', 'lab', 0, 'w', '@1', '%1', 0, 100,
                   'claude', '/tmp/acme', 't', 1, 0, 1000, 80, 24, 'QUIETO',
                   'ambar', '["terminó"]', 'h', 1000.0, 'acme', 0, NULL,
                   1100.0)""")
    conn.execute(
        """INSERT INTO phrases (key, text, light, reason, generated_at,
               server, content_hash, error)
           VALUES ('devbox/%1', 'vieja frase', 'ambar', 'ok', 1010.0, 'srv-a',
                   'h', '')""")
    conn.commit()
    conn.close()

    store = TmuxStore(db)
    try:
        panes_cols = {r[1] for r in store._conn.execute("PRAGMA table_info(panes)")}
        phrases_cols = {r[1] for r in store._conn.execute(
            "PRAGMA table_info(phrases)")}
        summaries_cols = {r[1] for r in store._conn.execute(
            "PRAGMA table_info(summaries)")}
        assert "location" in panes_cols and "detail" in phrases_cols
        assert "category" in panes_cols
        assert "llm_category" in phrases_cols
        assert "llm_category_cmd" in phrases_cols
        assert {"bullets_json", "full_text", "pane_ids_json",
                "revision"} <= summaries_cols
        hosts, views = store.load_views()
        assert [h.host for h in hosts] == ["devbox"]
        assert len(views) == 1
        assert views[0].raw.key == "devbox/%1"
        assert views[0].signals.location == ""
        assert views[0].signals.category == "otro"
        assert views[0].phrase.text == "vieja frase"
        assert views[0].phrase.detail == ""
        assert views[0].phrase.llm_category == ""
        assert views[0].phrase.llm_category_cmd == ""
        assert store.load_phrases()["devbox/%1"].text == "vieja frase"
    finally:
        store.close()

    store = TmuxStore(db)
    try:
        store.save_sweep(
            [HostStatus("devbox", True, "ok", "", scanned_at=1.0)],
            [(_raw(), _sig(location="home", category="agente"))], now=20.0)
        store.save_phrase("devbox/%1", Phrase(
            "nueva", generated_at=21.0, detail="detalle nuevo"),
            llm_category="servidor", llm_category_cmd="python")
        _, views = store.load_views()
        assert views[0].signals.location == "home"
        assert views[0].signals.category == "agente"
        assert views[0].phrase.detail == "detalle nuevo"
        assert views[0].phrase.llm_category == "servidor"
        assert views[0].phrase.llm_category_cmd == "python"
    finally:
        store.close()


_OLD_SCHEMA_NO_POSITION = """
CREATE TABLE hosts (
    host TEXT PRIMARY KEY,
    local INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL,
    scanned_at REAL NOT NULL
);
CREATE TABLE panes (
    key TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    session TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    window_name TEXT NOT NULL,
    window_id TEXT NOT NULL,
    pane_id TEXT NOT NULL,
    pane_index INTEGER NOT NULL,
    pid INTEGER NOT NULL,
    command TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    active INTEGER NOT NULL,
    dead INTEGER NOT NULL,
    window_activity INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    state TEXT NOT NULL,
    light TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    changed_at REAL NOT NULL,
    project TEXT NOT NULL,
    private INTEGER NOT NULL,
    agent_json TEXT,
    updated_at REAL NOT NULL
);
"""


def test_old_database_gets_position_columns_and_keeps_rows(tmp_path):
    import sqlite3

    from hub.tmux.store import _ensure_columns

    db = tmp_path / "tmux.db"
    conn = sqlite3.connect(db)
    conn.executescript(_OLD_SCHEMA_NO_POSITION)
    conn.execute("INSERT INTO hosts VALUES (?, ?, ?, ?, ?)",
                 ("devbox", 1, "ok", "", 999.0))
    conn.execute(
        """INSERT INTO panes (
               key, host, session, window_index, window_name, window_id,
               pane_id, pane_index, pid, command, path, title, active, dead,
               window_activity, width, height, state, light, reasons_json,
               content_hash, changed_at, project, private, agent_json,
               updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?, ?, ?)""",
        ("devbox/%1", "devbox", "lab", 0, "w", "@1", "%1", 0, 100, "claude",
         "/tmp/acme", "t", 1, 0, 1000, 80, 24, STATE_ACTIVE, LIGHT_GREEN,
         "[]", "h", 1000.0, "acme", 0, None, 1000.0))
    conn.commit()
    conn.close()

    store = TmuxStore(db)
    try:
        cols = [row[1] for row in store._conn.execute("PRAGMA table_info(panes)")]
        assert "pane_top" in cols and "pane_left" in cols
        hosts, views = store.load_views()
        assert len(hosts) == 1 and len(views) == 1
        assert views[0].raw.key == "devbox/%1"
        assert (views[0].raw.pane_top, views[0].raw.pane_left) == (0, 0)
        for _ in range(2):
            _ensure_columns(store._conn, "panes", {
                "pane_top": "INTEGER NOT NULL DEFAULT 0",
                "pane_left": "INTEGER NOT NULL DEFAULT 0",
            })
        assert [row[1] for row in store._conn.execute(
            "PRAGMA table_info(panes)")].count("pane_top") == 1
        _ensure_columns(store._conn, "hosts", {"extra": "TEXT NOT NULL DEFAULT ''"})
        _ensure_columns(store._conn, "hosts", {"extra": "TEXT NOT NULL DEFAULT ''"})
        assert [row[1] for row in store._conn.execute(
            "PRAGMA table_info(hosts)")].count("extra") == 1
    finally:
        store.close()


def test_save_load_views_keeps_pane_position(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        store.save_sweep([HostStatus("devbox", True, "ok", "", 1.0)],
                         [(_raw("%1", top=20, left=40), _sig())], now=10.0)
        _, views = store.load_views()
        assert (views[0].raw.pane_top, views[0].raw.pane_left) == (20, 40)
    finally:
        store.close()


def test_seen_and_muted_tables_roundtrip_and_prune(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        store.mark_seen("devbox/%1", 100.0, "tmux", 105.0)
        store.mark_seen("devbox/%1", 120.0, "web", 130.0)
        store.mark_seen("devbox/%2", 90.0, "web", 95.0)
        assert store.load_seen() == {"devbox/%1": 120.0, "devbox/%2": 90.0}
        assert store._conn.execute(
            "SELECT source FROM tmux_seen WHERE pane_key = 'devbox/%1' "
            "AND finished_at = 120.0").fetchone()[0] == "web"

        now = 1_000_000.0
        store.mark_seen("devbox/%1", 999_000.0, "web", now - 86400)
        store.mark_seen("devbox/%3", 50.0, "tmux", now - 3 * 86400)
        assert store.load_seen()["devbox/%1"] == 999_000.0
        store.prune(days=7, now=now)
        assert store.load_seen() == {"devbox/%1": 999_000.0}

        store.set_muted("devbox:lab:w", True, 10.0)
        store.set_muted("devbox:lab:u", True, 11.0)
        assert store.load_muted() == {"devbox:lab:w", "devbox:lab:u"}
        store.set_muted("devbox:lab:w", False, 12.0)
        assert store.load_muted() == {"devbox:lab:u"}

        reopened = TmuxStore(tmp_path / "tmux.db")
        try:
            assert reopened.load_muted() == {"devbox:lab:u"}
            assert reopened.load_seen() == {"devbox/%1": 999_000.0}
        finally:
            reopened.close()
    finally:
        store.close()


def test_order_table_roundtrip_update_and_clear(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        assert store.load_orders() == {}
        store.save_order("devbox:lab",
                         ["devbox:lab:w1", "devbox:lab:w2"], 10.0)
        store.save_order("far:work", ["far:work:api"], 11.0)
        assert store.load_orders() == {
            "devbox:lab": ["devbox:lab:w1", "devbox:lab:w2"],
            "far:work": ["far:work:api"],
        }
        store.save_order("devbox:lab", ["devbox:lab:w2"], 20.0)
        assert store.load_orders()["devbox:lab"] == ["devbox:lab:w2"]
        store.clear_order("devbox:lab")
        assert store.load_orders() == {"far:work": ["far:work:api"]}
        store.clear_order("missing")
        reopened = TmuxStore(tmp_path / "tmux.db")
        try:
            assert reopened.load_orders() == {"far:work": ["far:work:api"]}
        finally:
            reopened.close()
    finally:
        store.close()


def test_feed_table_roundtrip_redaction_prune_and_indexes(tmp_path):
    store = TmuxStore(tmp_path / "tmux.db")
    try:
        token = "ghp_" + "a" * 24
        store.add_feed_event(
            10.0, "devbox/%1", "frase", f"token {token}",
            "devbox:lab:w", "agente", "0.0")
        store.add_feed_event(
            20.0, "devbox/%2", "escribiendo", "tú escribiendo",
            "devbox:lab:w", "agente", "0.1")
        rows = store.load_feed()
        assert [row["ts"] for row in rows] == [10.0, 20.0]
        first = rows[0]
        assert first["pane_key"] == "devbox/%1"
        assert first["kind"] == "frase"
        assert token not in first["text"] and "[REDACTADO]" in first["text"]
        assert first["window_key"] == "devbox:lab:w"
        assert first["category"] == "agente"
        assert first["tmux_id"] == "0.0"
        assert rows[1]["kind"] == "escribiendo"

        assert [r["ts"] for r in store.load_feed(since=10.0)] == [20.0]
        assert [r["ts"] for r in store.load_feed(before=20.0)] == [10.0]
        assert [r["ts"] for r in store.load_feed(limit=1)] == [10.0]
        assert store.load_feed_phrase_times() == {"devbox/%1": 10.0}

        now = 1_000_000.0
        store.add_feed_event(
            now - 100.0, "devbox/%1", "frase", "nueva",
            "devbox:lab:w", "agente", "0.0")
        removed = store.prune(days=7, now=now)
        assert removed == 0
        assert [row["ts"] for row in store.load_feed()] == [now - 100.0]

        feed_indexes = {row[1] for row in store._conn.execute(
            "PRAGMA index_list(tmux_feed)")}
        history_indexes = {row[1] for row in store._conn.execute(
            "PRAGMA index_list(history)")}
        assert "idx_tmux_feed_ts" in feed_indexes
        assert "idx_history_ts" in history_indexes
        plan = " ".join(str(row[-1]) for row in store._conn.execute(
            "EXPLAIN QUERY PLAN SELECT ts, key, state, light FROM history "
            "WHERE ts > ? ORDER BY ts", (0.0,)))
        assert "idx_history_ts" in plan
        feed_plan = " ".join(str(row[-1]) for row in store._conn.execute(
            "EXPLAIN QUERY PLAN SELECT ts FROM tmux_feed "
            "WHERE ts > ? ORDER BY ts", (0.0,)))
        assert "idx_tmux_feed_ts" in feed_plan
    finally:
        store.close()
