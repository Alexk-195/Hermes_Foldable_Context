# @file_purpose Tests of the optional read-only dashboard (ticket 1160): settings, server lifecycle, routes, read-only access, session selection, full row data, no polling
# @keywords test_viewer viewer dashboard ViewerController blocks_command dashboard_on dashboard_off viewer.enabled viewer.port register singleton mode=ro refresh 1160
import hashlib
import importlib.util
import json
import socket
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import viewer
from block_id import encode as E
from ops_parser import parse_ops
from settings import DEFAULTS, SettingsLoader
from tree_ops import apply_ops
from tree_store import Leaf, Store, blocks_dir_for

PKG = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url, path="", raw=False):
    with urllib.request.urlopen(url.rstrip("/") + path, timeout=5) as r:
        body = r.read().decode("utf-8")
        return body if raw else json.loads(body)


@pytest.fixture(autouse=True)
def fresh_controller():
    viewer.controller().stop()
    yield
    viewer.controller().stop()


def seed(db, session="s1", n=6, extra_ops=0):
    st = Store(str(db))
    ids = st.register_leaves(session, [Leaf("user" if i % 2 == 0 else "assistant", "message %d <b>&</b> %s" % (i, "x" * 50),
                                            "%s-%d" % (session, i)) for i in range(n)])
    apply_ops(st, session, parse_ops("FLD %s..%s early talk" % (E(ids[1]), E(ids[2]))))
    for _ in range(extra_ops):
        apply_ops(st, session, parse_ops("LOD %s" % E(ids[0])))
    st.close()
    return ids


def snapshot(db):
    conn = sqlite3.connect(str(db))
    schema = conn.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    rows = {t: conn.execute("SELECT * FROM %s" % t).fetchall()
            for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    mode = conn.execute("PRAGMA journal_mode").fetchone()
    conn.close()
    files = {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in blocks_dir_for(db).iterdir()}
    return schema, rows, mode, files


# ---------------------------------------------------------------- settings

def test_settings_defaults_validation_and_environment(tmp_path, monkeypatch):
    assert DEFAULTS["viewer"] == {"enabled": False, "port": 8765, "host": "127.0.0.1"}
    assert SettingsLoader().load()["viewer"] == {"enabled": False, "port": 8765, "host": "127.0.0.1"}
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_ENABLED", "true")
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", "9001")
    assert SettingsLoader().load()["viewer"] == {"enabled": True, "port": 9001, "host": "127.0.0.1"}
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", "70000")  # out of range: ignored
    assert SettingsLoader().load()["viewer"]["port"] == 8765
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", "0")
    assert SettingsLoader().load()["viewer"]["port"] == 8765


def test_settings_from_file(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("viewer:\n  enabled: true\n  port: 9100\n")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(cfg))
    assert SettingsLoader().load()["viewer"] == {"enabled": True, "port": 9100, "host": "127.0.0.1"}
    cfg.write_text("viewer:\n  enabled: maybe\n  port: -3\n")
    assert SettingsLoader().load()["viewer"] == {"enabled": False, "port": 8765, "host": "127.0.0.1"}


# ---------------------------------------------------------------- lifecycle and commands

def test_commands_start_stop_idempotent(lynx_blocks_db, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    assert "not running" in viewer.blocks_command("dashboard_off")
    first = viewer.blocks_command("dashboard_on")
    assert "started at http://127.0.0.1:" in first
    assert "already running" in viewer.blocks_command("dashboard_on")
    url = first.split(" at ")[1]
    assert "<html" in get(url, raw=True)
    assert viewer.blocks_command("dashboard_off") == "Dashboard stopped"
    assert "not running" in viewer.blocks_command("dashboard_off")
    with pytest.raises(urllib.error.URLError):
        get(url, raw=True)
    assert viewer.blocks_command("bogus").startswith("Usage")  # bare /blocks shows statistics since 1170


def test_port_conflict_is_reported(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(s.getsockname()[1]))
        msg = viewer.blocks_command("dashboard_on")
    assert "could not start" in msg
    assert not viewer.controller().running


def test_server_binds_loopback_only(lynx_blocks_db, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    viewer.blocks_command("dashboard_on")
    assert viewer.controller()._server.server_address[0] == "127.0.0.1"


class FakeCtx:
    def __init__(self):
        self.commands, self.engines, self.hooks = {}, [], []

    def register_context_engine(self, engine):
        self.engines.append(engine)

    def register_hook(self, name, fn):
        self.hooks.append(name)

    def register_command(self, name, handler, description="", args_hint=""):
        self.commands[name] = handler


def load_package():
    pytest.importorskip("agent.context_engine")  # the engine module needs Hermes (present under scripts/run_tests.sh)
    spec = importlib.util.spec_from_file_location("lynx_blocks_pkg_test", PKG / "__init__.py",
                                                  submodule_search_locations=[str(PKG)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_register_disabled_starts_nothing_but_registers_command(monkeypatch):
    pkg = load_package()
    ctx = FakeCtx()
    pkg.register(ctx)
    assert "blocks" in ctx.commands and len(ctx.engines) == 1
    assert not viewer.controller().running


def test_register_twice_enabled_creates_one_listener(monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_ENABLED", "1")
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    pkg = load_package()
    pkg.register(FakeCtx())
    server = viewer.controller()._server
    pkg.register(FakeCtx())  # the second plugin path
    assert viewer.controller()._server is server
    assert viewer.controller().running


def test_register_survives_port_conflict(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setenv("LYNX_BLOCKS_VIEWER_ENABLED", "1")
        monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(s.getsockname()[1]))
        ctx = FakeCtx()
        load_package().register(ctx)
    assert len(ctx.engines) == 1 and "blocks" in ctx.commands
    assert not viewer.controller().running


def test_commands_leave_config_unchanged_and_enabled_decides_next_start(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("viewer:\n  enabled: false\n  port: %d\n" % free_port())
    before = cfg.read_bytes()
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(cfg))
    viewer.blocks_command("dashboard_on")
    assert viewer.controller().running
    viewer.blocks_command("dashboard_off")
    assert cfg.read_bytes() == before
    viewer.blocks_command("dashboard_on")  # runtime state only; a "restart" re-reads the file
    viewer.controller().stop()
    assert viewer.start_if_enabled() is None and not viewer.controller().running
    cfg.write_text("viewer:\n  enabled: true\n  port: %d\n" % free_port())
    assert viewer.start_if_enabled() and viewer.controller().running


# ---------------------------------------------------------------- data and routes

def test_data_has_all_frontier_blocks_in_order_and_full_text(lynx_blocks_db):
    ids = seed(lynx_blocks_db)
    data = viewer.load_data(str(lynx_blocks_db))
    st = Store(str(lynx_blocks_db))
    frontier = st.frontier("s1")
    texts = {E(i): st.block_path(i).read_text() for i in ids}
    st.close()
    assert [b["id"] for b in data["blocks"]] == [E(i) for i in frontier]
    assert E(ids[1]) not in [b["id"] for b in data["blocks"]]  # folded: not current context
    for b in data["blocks"]:
        if b["id"] in texts:
            assert b["text"] == texts[b["id"]]
    assert any("<b>&</b>" in b["text"] for b in data["blocks"])  # raw text; the page escapes via textContent


def test_ops_newest_20_non_reg_with_full_fields(lynx_blocks_db):
    seed(lynx_blocks_db, extra_ops=25)
    data = viewer.load_data(str(lynx_blocks_db))
    assert len(data["ops"]) == 20
    assert all(o["code"] != "REG" for o in data["ops"])
    assert [o["op_id"] for o in data["ops"]] == sorted((o["op_id"] for o in data["ops"]), reverse=True)
    conn = sqlite3.connect(str(lynx_blocks_db))
    newest = conn.execute("SELECT op_id, raw, parsed, result, reason FROM ops WHERE code != 'REG' ORDER BY op_id DESC").fetchone()
    conn.close()
    top = data["ops"][0]
    assert (top["op_id"], top["raw"], top["parsed"], top["result"], top["reason"]) == (newest[0], newest[1], newest[2] or "", newest[3], newest[4])
    assert {"fill_before", "fill_after", "author", "turn", "time"} <= set(top)


def test_session_selection_default_latest_and_explicit(lynx_blocks_db):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    data = viewer.load_data(str(lynx_blocks_db))
    assert data["session"] == "new" and set(data["sessions"]) == {"old", "new"}
    assert viewer.load_data(str(lynx_blocks_db), "old")["session"] == "old"
    assert viewer.load_data(str(lynx_blocks_db), "missing")["session"] == "new"


def test_http_routes(lynx_blocks_db, monkeypatch):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    url = viewer.blocks_command("dashboard_on").split(" at ")[1]
    assert get(url, "/api/data")["session"] == "new"
    assert get(url, "/api/data?session=old")["session"] == "old"
    with pytest.raises(urllib.error.HTTPError) as exc:
        get(url, "/nope")
    assert exc.value.code == 404
    req = urllib.request.Request(url + "api/data", data=b"x", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 405


def test_missing_database_is_not_created(tmp_path):
    db = tmp_path / "nothing" / "x.db"
    assert viewer.load_data(str(db))["blocks"] == []
    assert not db.parent.exists()


def test_reads_leave_database_and_files_unchanged(lynx_blocks_db):
    seed(lynx_blocks_db)
    before = snapshot(lynx_blocks_db)
    viewer.load_data(str(lynx_blocks_db))
    viewer.load_data(str(lynx_blocks_db), "s1")
    assert snapshot(lynx_blocks_db) == before


def test_viewer_never_uses_store():
    src = (PKG / "viewer.py").read_text() + (PKG / "viewer_blocks.py").read_text()  # ticket 1260: _connect moved
    assert "Store(" not in src and "mode=ro" in src


# ---------------------------------------------------------------- page: manual refresh only

def test_page_fetches_only_on_load_and_refresh_click(lynx_blocks_db, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    page = get(viewer.blocks_command("dashboard_on").split(" at ")[1], raw=True)
    assert page.count("fetch(") == 3  # load(), plus the explicit-submit search and the click-triggered block detail (ticket 1210)
    assert page.count("\nload();") == 1  # the initial page-load call
    assert 'getElementById("refresh").onclick = load;' in page
    assert "onchange" not in page and "addEventListener" not in page  # the session selector triggers nothing
    for forbidden in ("setInterval", "setTimeout", "EventSource", "WebSocket", "requestAnimationFrame", "http-equiv"):
        assert forbidden not in page
    assert "innerHTML" not in page  # content is inserted as text, so it is escaped


def test_viewer_is_loopback_only_and_rejects_untrusted_host(tmp_path, lynx_blocks_db, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(tmp_path / "missing.yaml"))
    assert SettingsLoader().load()["viewer"] == {"enabled": False, "port": 8765, "host": "127.0.0.1"}
    assert viewer.HOST == "127.0.0.1"
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    viewer.blocks_command("dashboard_off")
    url = viewer.blocks_command("dashboard_on").split(" at ")[1]
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/data", headers={"Host": "attacker.example"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 403
    finally:
        viewer.blocks_command("dashboard_off")


def test_viewer_host_setting_binds_all_addresses_and_keeps_the_rebinding_guard(tmp_path, lynx_blocks_db, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(tmp_path / "missing.yaml"))
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_HOST", "0.0.0.0")
    assert SettingsLoader().load()["viewer"]["host"] == "0.0.0.0"
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_HOST", "  ")
    assert SettingsLoader().load()["viewer"]["host"] == "127.0.0.1"
    port = free_port()
    assert viewer._allowed_host("192.168.1.5:%d" % port, port, "0.0.0.0")
    assert viewer._allowed_host("%s:%d" % (viewer.socket.gethostname(), port), port, "0.0.0.0")
    assert not viewer._allowed_host("attacker.example:%d" % port, port, "0.0.0.0")
    assert not viewer._allowed_host("192.168.1.5:%d" % port, port, "127.0.0.1")
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_HOST", "0.0.0.0")
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(port))
    viewer.blocks_command("dashboard_off")
    assert "listening on all addresses" in viewer.blocks_command("dashboard_on")
    try:
        assert urllib.request.urlopen("http://127.0.0.1:%d/api/data" % port, timeout=5).status == 200
    finally:
        viewer.blocks_command("dashboard_off")
