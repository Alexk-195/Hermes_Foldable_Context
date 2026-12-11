# @file_purpose Tests of permanent PRT protection (ticket 1180): parser, persistence, idempotence, FLD/DRP/LOD rejection, emergency folds, notice candidates, dashboard flag, append-only
# @keywords test_protect PRT PROTECT protections permanent protection protected_ids ProtectOp emergency compress_rows notices candidates dashboard protected append-only 1180
import json
import sqlite3

import pytest

import block_id
import compaction as cp
import message_blocks as mb
import notices
import viewer
from block_id import encode as E
from context_ops_tool import EngineConfig
from conv_helpers import Conv, real_user
from ops_parser import LineError, ProtectOp, parse_ops
from tree_ops import apply_ops, format_results
from tree_store import Leaf, Store


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def leaves(store, session, n, role="user"):
    return store.register_leaves(session, [Leaf(role, "msg %d %s" % (i, "x" * 40), "%s-%d" % (session, i)) for i in range(n)])


def run(store, text, session="S", **kw):
    return apply_ops(store, session, parse_ops(text), **kw)


# ------------------------------------------------------------------ parser

@pytest.mark.parametrize("word", ["PRT", "prt", "PROTECT", "Protect"])
def test_parser_accepts_prt_and_protect(word):
    [op] = parse_ops("%s %s, %s, %s..%s" % (word, E(1), E(2), E(3), E(5)))
    assert isinstance(op, ProtectOp) and op.code == "PRT" and len(op.ids) == 3


def test_parser_errors_do_not_raise():
    res = parse_ops("PRT\nPRT nonsense\nPRT B-1Y r=B-2Q\nPROTECTX B-1Y")
    assert len(res) == 4 and all(isinstance(r, LineError) for r in res)


# ------------------------------------------------------------------ semantics

def test_prt_marks_without_changing_content_or_frontier(store, lynx_blocks_db):
    ids = leaves(store, "S", 4)
    before_front = store.frontier("S")
    n_front = store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0]
    texts = [store.content(i) for i in ids]
    [r] = run(store, "PRT %s,%s" % (E(ids[0]), E(ids[2])))
    assert r.status == "applied" and "protected permanently" in r.reason
    assert store.frontier("S") == before_front and [store.content(i) for i in ids] == texts
    assert store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0] == n_front  # no new frontier snapshot
    assert store.protected_ids("S") == {ids[0], ids[2]}
    assert store.protected_ids("OTHER") == set()
    store.conn.close()
    again = Store()
    assert again.protected_ids("S") == {ids[0], ids[2]}


def test_prt_range_and_alias_and_session_scope(store):
    a = leaves(store, "S", 4)
    b = leaves(store, "T", 2)
    [r] = run(store, "PROTECT %s..%s" % (E(a[1]), E(a[3])))
    assert r.status == "applied"
    assert store.protected_ids("S") == set(a[1:]) and store.protected_ids("T") == set()
    [r2] = run(store, "PRT %s" % E(b[0]), session="T")
    assert r2.status == "applied" and store.protected_ids("T") == {b[0]}


def test_repeat_is_idempotent(store):
    ids = leaves(store, "S", 3)
    run(store, "PRT %s" % E(ids[0]))
    [r] = run(store, "PRT %s,%s" % (E(ids[0]), E(ids[1])))
    assert r.status == "applied" and "already protected %s" % E(ids[0]) in r.reason
    [r] = run(store, "PRT %s" % E(ids[0]))
    assert "already protected" in r.reason
    assert store.conn.execute("SELECT COUNT(*) FROM protections").fetchone()[0] == 2


def test_invalid_or_non_frontier_id_marks_nothing_on_that_line(store):
    ids = leaves(store, "S", 4)
    run(store, "FLD %s folded" % E(ids[3]))
    res = run(store, "PRT %s,%s\nPRT %s\nPRT B-ZZZZZ,%s\nPRT %s" % (E(ids[0]), E(ids[3]), E(ids[3]), E(ids[1]), E(ids[2])))
    assert [r.status for r in res] == ["rejected", "rejected", "rejected", "applied"]
    assert store.protected_ids("S") == {ids[2]}


def test_ops_logged_and_failed_prt_leaves_no_record(store):
    ids = leaves(store, "S", 2)
    run(store, "FLD %s gone" % E(ids[1]))
    run(store, "PRT %s\nPRT %s" % (E(ids[0]), E(ids[1])))
    ops = [o for o in store.op_log("S") if o["code"] == "PRT"]
    assert [o["result"] for o in ops] == ["applied", "rejected"]
    rows = store.conn.execute("SELECT block_id, op_id FROM protections").fetchall()
    assert [r[0] for r in rows] == [ids[0]] and rows[0][1] is not None
    assert json.loads(store.conn.execute("SELECT parsed FROM ops WHERE code='PRT' ORDER BY op_id").fetchone()[0])["code"] == "PRT"


def test_fld_drp_lod_replace_reject_protected(store):
    ids = leaves(store, "S", 6)
    run(store, "PRT %s" % E(ids[2]))
    for text in ("FLD %s stub" % E(ids[2]), "FLD %s..%s stub" % (E(ids[1]), E(ids[3])), "FLD %s,%s stub" % (E(ids[0]), E(ids[2])),
                 "DRP %s" % E(ids[2]), "DRP %s..%s" % (E(ids[0]), E(ids[4])), "LOD %s r=%s" % (E(ids[5]), E(ids[2]))):
        [r] = run(store, text)
        assert r.status == "rejected" and "permanently protected" in r.reason, (text, r.reason)
    assert store.frontier("S") == ids
    [r] = run(store, "FLD %s,%s ok" % (E(ids[0]), E(ids[1])))
    assert r.status == "applied"


def test_same_call_prt_then_fld_is_rejected(store):
    ids = leaves(store, "S", 2)
    res = run(store, "PRT %s\nFLD %s stub" % (E(ids[0]), E(ids[0])))
    assert [r.status for r in res] == ["applied", "rejected"]


def test_tool_pair_expansion_is_rejected(store):
    u, call, res = store.register_leaves("S", [Leaf("user", "go", "u"), Leaf("assistant", "calls", "c"), Leaf("tool", "r", "r", "c")])
    run(store, "PRT %s" % E(res))
    for kw in ({}, {"complete_pairs": True}):
        [r] = run(store, "FLD %s stub" % E(call), **kw)
        assert r.status == "rejected" and "permanently protected" in r.reason or "handled together" in r.reason
    [r] = run(store, "DRP %s" % E(call), complete_pairs=True)
    assert r.status == "rejected" and "permanently protected" in r.reason


def test_transient_protection_unchanged_and_can_be_prt(store):
    ids = leaves(store, "S", 3)
    [r] = run(store, "PRT %s" % E(ids[0]), protected={ids[0]})
    assert r.status == "applied"
    [r] = run(store, "FLD %s stub" % E(ids[1]), protected={ids[1]})
    assert r.status == "rejected" and "protected" in r.reason


# ------------------------------------------------------------------ append-only

def test_protections_are_append_only(store):
    ids = leaves(store, "S", 1)
    run(store, "PRT %s" % E(ids[0]))
    for sql in ("UPDATE protections SET block_id = 5", "DELETE FROM protections"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            store.conn.execute(sql)


# ------------------------------------------------------------------ emergency folds

S = "sess"
CFG = EngineConfig()


def is_real(msg, session=S):
    return real_user(msg) and not mb.is_stub_row(session, msg)


def tokens(rows):
    return cp.default_estimate(rows)


def history(pairs=8):
    c = Conv()
    c.user("the task " + "x" * 100)
    for i in range(pairs):
        c.call(result="tool result %d " % i + "y" * 800)
    c.assistant("done")
    for i in range(3):
        c.user("more %d" % i)
        c.assistant("ok %d" % i)
    c.user("current")
    return c


def compress(store, c, **kw):
    return cp.compress_rows(store, S, c.rows, config=CFG, is_real_user=lambda m: is_real(m), estimate=tokens,
                            must_shrink=True, target_tokens=1, **kw)


def test_emergency_fold_skips_permanently_protected_pair(store):
    c = history()
    by_uid = mb.register_messages(store, S, c.rows)
    ids = [by_uid[r["message_uid"]] for r in c.rows]
    kept = ids[1]  # the call of the first tool pair
    run(store, "PRT %s" % E(ids[2]), session=S)  # protect only the result: the whole unit stays
    out = compress(store, c)
    assert out.plan is not None
    uids = {r["message_uid"] for r in out.plan.rows}
    assert c.rows[1]["message_uid"] in uids and c.rows[2]["message_uid"] in uids
    assert store.info(kept)["state"] == "visible" and store.info(ids[2])["state"] == "visible"
    assert any(store.info(b)["state"] == "folded" for b in ids[3:12])


def test_all_candidates_protected_keeps_no_progress_behaviour(store):
    c = Conv()
    c.user("one")
    c.user("two")
    c.user("three")
    by_uid = mb.register_messages(store, S, c.rows)
    run(store, "PRT %s" % ",".join(E(by_uid[r["message_uid"]]) for r in c.rows), session=S)
    assert compress(store, c).plan is None
    c2 = history(pairs=3)
    by_uid = mb.register_messages(store, S, c2.rows)
    all_ids = ",".join(E(by_uid[r["message_uid"]]) for r in c2.rows)
    run(store, "PRT %s" % all_ids, session=S)
    assert compress(store, c2).plan is None
    assert not [o for o in store.op_log(S) if o["author"] == "emergency_compress"]
    assert not cp.foldable(store, S, c2.rows, config=CFG, is_real_user=lambda m: is_real(m))


def test_foldable_false_when_all_inner_frontier_nodes_are_protected(store):
    c = Conv()
    for text in ("a", "b", "c", "d"):
        c.user(text)
    by_uid = mb.register_messages(store, S, c.rows)
    ids = [by_uid[r["message_uid"]] for r in c.rows]
    run(store, "FLD %s summary one" % E(ids[0]), session=S)
    run(store, "FLD %s summary two" % E(ids[1]), session=S)
    frontier = store.frontier(S)
    inner = [bid for bid in frontier if store.info(bid)["kind"] != "leaf"]
    assert len(inner) == 2
    run(store, "PRT " + ",".join(E(bid) for bid in frontier), session=S)
    assert not cp.foldable(store, S, c.rows, config=CFG, is_real_user=lambda m: is_real(m))


# ------------------------------------------------------------------ notices

def test_notice_candidates_omit_permanent_protection(store):
    leaves_ = [Leaf("user", "task", "u0"), Leaf("user", "now", "u1")]
    for i in range(3):
        leaves_.append(Leaf("assistant", "[tool call read_file] {\"path\": \"f%d\"}" % i, "a%d" % i))
        leaves_.append(Leaf("tool", "contents %d\n" % i + "x" * 500, "t%d" % i, pair_uid="a%d" % i))
    store.register_leaves("N", leaves_)
    cfg = EngineConfig(keep_users=0, keep_pairs=0, cleanup_fraction=0.5)
    before = notices.candidates(store, "N", cfg)
    first = block_id.decode(before[0][0].split("..")[0].split(",")[0])
    run(store, "PRT %s" % E(first), session="N")
    after = notices.candidates(store, "N", cfg)
    assert len(after) == len(before) - 1
    assert all(first not in {block_id.decode(x) for x in a[0].replace("..", ",").split(",")} for a in after)


# ------------------------------------------------------------------ dashboard

def test_dashboard_flags_protected_blocks(lynx_blocks_db):
    st = Store(str(lynx_blocks_db))
    ids = leaves(st, "s1", 3)
    run(st, "PRT %s" % E(ids[1]), session="s1")
    st.close()
    data = viewer.load_data(str(lynx_blocks_db))
    flags = {b["id"]: b["protected"] for b in data["blocks"]}
    assert flags == {E(ids[0]): False, E(ids[1]): True, E(ids[2]): False}
    page = viewer.PAGE if hasattr(viewer, "PAGE") else ""
    assert "[protected]" in page and "protection:" in page


def test_dashboard_works_on_database_without_protections_table(lynx_blocks_db):
    st = Store(str(lynx_blocks_db))
    ids = leaves(st, "s1", 2)
    st.close()
    conn = sqlite3.connect(str(lynx_blocks_db))
    conn.execute("DROP TRIGGER IF EXISTS protections_no_update")
    conn.execute("DROP TRIGGER IF EXISTS protections_no_delete")
    conn.execute("DROP TABLE protections")
    conn.commit()
    conn.close()
    data = viewer.load_data(str(lynx_blocks_db))
    assert [b["protected"] for b in data["blocks"]] == [False, False]


def test_docs_mention_prt():
    import context_ops_tool
    from pathlib import Path
    assert "PRT" in context_ops_tool.TOOL_DESCRIPTION
    assert "PRT" in (Path(__file__).resolve().parent.parent / "engine.py").read_text()
    assert "PRT" in notices.SYNTAX_REMINDER
