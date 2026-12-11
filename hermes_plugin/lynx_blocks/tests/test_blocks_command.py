# @file_purpose Tests of /blocks statistics and the one-shot /blocks cleanup request (ticket 1170): per-session stats, FLD reduction in KiB, injection permission, session targeting, no notice mutation
# @keywords test_blocks_command blocks_command session_stats stats_text cleanup_command make_blocks_command allow_gateway_injection inject_message KiB FLD reduction one-shot notices 1170
import hashlib
import sqlite3

import pytest

import viewer
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store, blocks_dir_for


@pytest.fixture(autouse=True)
def stopped():
    viewer.controller().stop()
    yield
    viewer.controller().stop()


class Ctx:
    def __init__(self, allowed=True, accept=True):
        self.allowed, self.accept, self.calls = allowed, accept, []

    def _gateway_injection_allowed(self):
        return self.allowed

    def inject_message(self, content, role="user", *, session_key=None, origin=None):
        self.calls.append((content, role, session_key))
        return self.accept


def seed(db, session, secret="SECRET-BODY", n=6, fold=True):
    st = Store(str(db))
    ids = st.register_leaves(session, [Leaf("user" if i % 2 == 0 else "assistant", "%s %d %s" % (secret, i, "x" * 800),
                                            "%s-%d" % (session, i)) for i in range(n)])
    if fold:
        apply_ops(st, session, parse_ops("FLD %s..%s early talk" % (E(ids[1]), E(ids[2]))))
    st.close()
    return ids


def digest(db):
    conn = sqlite3.connect(str(db))
    rows = conn.execute("SELECT * FROM notices").fetchall(), conn.execute("SELECT COUNT(*) FROM ops").fetchone()
    conn.close()
    return rows


def test_stats_for_calling_session_only(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    seed(lynx_blocks_db, "other", n=12)
    out = viewer.blocks_command("", session_id="s1")
    conn = sqlite3.connect(str(lynx_blocks_db))
    frontier = conn.execute("SELECT COUNT(*) FROM frontier WHERE session='s1' AND op_id=(SELECT MAX(op_id) FROM frontier "
                            "WHERE session='s1')").fetchone()[0]
    leaves = conn.execute("SELECT COUNT(*) FROM blocks WHERE session='s1' AND kind='leaf'").fetchone()[0]
    folds = conn.execute("SELECT COUNT(*) FROM blocks WHERE session='s1' AND kind='fold'").fetchone()[0]
    conn.close()
    assert "Current frontier blocks: %d" % frontier in out
    assert "leaf %d" % leaves in out and "fold %d" % folds in out
    assert "folded" in out and "visible" in out
    assert "Dashboard: stopped" in out
    assert "SECRET-BODY" not in out and "early talk" not in out  # counts only, never contents


def test_fld_reduction_sums_positive_deltas_of_applied_fld_only(lynx_blocks_db):
    seed(lynx_blocks_db, "s1", fold=False)
    st = Store(str(lynx_blocks_db))
    n = 0
    rows = (("FLD", "applied", 5000, 2952), ("FLD", "applied", 3000, 3500),
                                        ("FLD", "rejected", 9000, 1000), ("DRP", "applied", 9000, 1000),
                                        ("FLD", "applied", 4096, 2048))
    for code, result, before, after in rows:
        n += 1
        with st.transaction() as tx:
            tx.add_op(tx.next_op_id(), "s1", n, code, "r", None, "main_llm", result, "ok", before, after)
    st.close()
    stats = viewer.session_stats(str(lynx_blocks_db), "s1")
    assert stats["fld_chars"] == 2048 + 2048
    assert stats["fld_kib"] == 4.0
    assert "reduced the rendered context by 4.0 KiB" in viewer.blocks_command("", session_id="s1")


def test_fld_reduction_zero_without_reducing_folds(lynx_blocks_db):
    seed(lynx_blocks_db, "s1", fold=False)
    assert viewer.session_stats(str(lynx_blocks_db), "s1")["fld_kib"] == 0
    assert "by 0.0 KiB" in viewer.blocks_command("", session_id="s1")


def test_stats_include_url_when_dashboard_runs(lynx_blocks_db, monkeypatch):
    seed(lynx_blocks_db, "s1")
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(sock.getsockname()[1]))
    viewer.blocks_command("dashboard_on")
    out = viewer.blocks_command("", session_id="s1")
    assert viewer.controller().url in out and "running at http://127.0.0.1:" in out


def test_no_data_does_not_raise(tmp_path, lynx_blocks_db):
    assert "no data" in viewer.blocks_command("", session_id="s1")  # no database file
    assert "no data" in viewer.blocks_command("")  # no session
    assert not lynx_blocks_db.exists()  # reading never creates the database
    seed(lynx_blocks_db, "s1")
    assert "no data" in viewer.blocks_command("", session_id="unknown")


def test_dashboard_commands_unchanged(monkeypatch):
    assert "not running" in viewer.blocks_command("dashboard_off")
    assert viewer.blocks_command("bogus").startswith("Usage")


def test_cleanup_denied_without_permission(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    ctx = Ctx(allowed=False)
    out = viewer.make_blocks_command(ctx)("cleanup", session_id="s1", session_key="k1")
    assert ctx.calls == [] and "allow_gateway_injection: true" in out
    assert viewer.blocks_command("cleanup", session_id="s1", session_key="k1").startswith("Cleanup request not sent")  # no ctx
    class NoCheck:  # a host that cannot tell the permission fails closed
        calls = []
        def inject_message(self, *a, **k):
            self.calls.append(a)
            return True
    nc = NoCheck()
    assert "not sent" in viewer.make_blocks_command(nc)("cleanup", session_id="s1", session_key="k1") and nc.calls == []


def test_cleanup_injects_one_user_message_into_calling_session(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    seed(lynx_blocks_db, "other")
    ctx = Ctx()
    cmd = viewer.make_blocks_command(ctx)
    out = cmd("cleanup", session_id="s1", session_key="key-s1")
    assert "queued" in out and len(ctx.calls) == 1
    text, role, key = ctx.calls[0]
    assert role == "user" and key == "key-s1"
    assert "context_ops" in text and "FLD" in text and "DRP" in text
    assert "SECRET-BODY" not in out
    assert len(ctx.calls) == 1  # one-shot: nothing else is injected
    cmd("", session_id="s1", session_key="key-s1")
    assert len(ctx.calls) == 1  # statistics do not inject


def test_cleanup_needs_session_and_reports_rejection(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    ctx = Ctx()
    assert "unknown" in viewer.make_blocks_command(ctx)("cleanup", session_id="s1", session_key=None)
    assert ctx.calls == []
    refusing = Ctx(accept=False)
    out = viewer.make_blocks_command(refusing)("cleanup", session_id="s1", session_key="k")
    assert "not accepted" in out and "nothing was queued" in out and "one-shot" not in out


def test_cleanup_below_threshold_uses_notice_wording_and_leaves_state_alone(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    st = Store(str(lynx_blocks_db))
    st.log_usage("s1", 1, 100000, 0, 0, 20000, window_tokens=1000000, op_id=st.latest_op_id("s1"))
    st.close()
    before = digest(lynx_blocks_db)
    files = {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in blocks_dir_for(lynx_blocks_db).iterdir()}
    ctx = Ctx()
    viewer.make_blocks_command(ctx)("cleanup", session_id="s1", session_key="k")
    text = ctx.calls[0][0]
    assert text.startswith("Operator request: context cleanup") and "Largest foldable blocks" in text  # 10 % < 50 % line
    assert digest(lynx_blocks_db) == before  # no notice/rearm row, no ops
    assert files == {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in blocks_dir_for(lynx_blocks_db).iterdir()}
    import notices
    from context_ops_tool import EngineConfig
    st = Store(str(lynx_blocks_db))
    cfg = EngineConfig.from_env()
    assert st.last_notice("s1") is None
    assert notices.standing_notice(st, "s1", cfg) is None  # no standing repeat
    assert notices.check_notice(st, "s1", cfg, "turn_start") is None
    st.close()


def test_cleanup_generic_text_without_usage_data(lynx_blocks_db):
    seed(lynx_blocks_db, "s1")
    ctx = Ctx()
    viewer.make_blocks_command(ctx)("cleanup", session_id="s1", session_key="k")
    assert ctx.calls[0][0] == viewer.GENERIC_CLEANUP


def test_register_binds_ctx_for_cleanup(lynx_blocks_db):
    pytest.importorskip("agent.context_engine")
    import test_viewer
    pkg = test_viewer.load_package()
    fake = test_viewer.FakeCtx()
    fake.inject_message = Ctx().inject_message
    pkg.register(fake)
    assert "not sent" in fake.commands["blocks"]("cleanup", session_id="s1", session_key="k")  # FakeCtx has no permission check
