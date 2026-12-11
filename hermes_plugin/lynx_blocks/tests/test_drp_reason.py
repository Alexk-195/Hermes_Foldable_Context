# @file_purpose Tests of DRP reason= metadata, readable operation time, FLD output lookup and row class whitelists in the dashboard (ticket 1190)
# @keywords test_drp_reason DRP reason= user_reason time_text fold outputs block_files op_id role-user op-DRP rejected whitelist ROLES OPCODES 1190
import json
import sqlite3

import pytest

import viewer
from block_id import encode as E
from ops_parser import DropOp, LineError, OpsLimits, parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store


B1, B2, B3 = E(1), E(2), E(3)


def one(text, **kw):
    for old, new in (("B-1", B1), ("B-2", B2), ("B-3", B3)):
        text = text.replace(old, new)
    r, = parse_ops(text, **kw)
    return r


def test_old_drp_forms_parse():
    a = one("DRP B-1..B-3")
    assert isinstance(a, DropOp) and a.reason is None and a.u is None
    assert one("DRP B-1 u=B-2").message.endswith("DRP no longer takes u=; write DRP <ids> <text>")


def test_reason_multiword():
    r = one("DRP B-1 reason=no longer needed, a = b  done")
    assert isinstance(r, DropOp) and r.reason == "no longer needed, a = b  done" and r.u is None
    assert one("DRP B-1 u=B-2 reason=x").message.endswith("DRP no longer takes u=; write DRP <ids> <text>")
    assert one("drop B-1 REASON = stale").reason == "stale"
    trailing = one("DRP B-1 reason=stale u=B-2")
    assert isinstance(trailing, DropOp) and trailing.u is None and trailing.reason == "stale u=" + E(2)


@pytest.mark.parametrize("line", ["DRP B-1 reason=", "DRP B-1 reason=   ", "DRP B-1 user=B-3 reason=x",
                                  "DRP B-1 reason=x" + "y" * 1500])
def test_reason_errors(line):
    r = one(line)
    assert isinstance(r, LineError) and r.message.startswith("line 1:")


def test_reason_limit_follows_max_text():
    assert isinstance(one("DRP B-1 reason=" + "y" * 10, limits=OpsLimits(max_text=10)), DropOp)
    assert isinstance(one("DRP B-1 reason=" + "y" * 11, limits=OpsLimits(max_text=10)), LineError)


def test_fld_lod_free_text_unchanged():
    assert one("FLD B-1 reason=because it is a stub").text == "reason=because it is a stub"
    assert one("LOD B-1 reason=x").note == "reason=x"  # the text position is a note for LOD (CODE <ids> [fields] [<text>])


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def seed(store, n=6):
    return store.register_leaves("S", [Leaf("user" if i % 2 == 0 else "assistant", "m%d %s" % (i, "x" * 30), "S-%d" % i)
                                       for i in range(n)])


def last_op(store):
    return dict(store.conn.execute("SELECT * FROM ops ORDER BY op_id DESC LIMIT 1").fetchone())


def test_applied_drop_stores_user_reason_not_machine_reason(store):
    ids = seed(store)
    res, = apply_ops(store, "S", parse_ops("DRP %s reason=done with it" % E(ids[1])))
    assert res.status == "applied" and "done with it" not in (res.reason or "")
    row = last_op(store)
    assert json.loads(row["parsed"])["user_reason"] == "done with it"
    assert "reason=done with it" in row["raw"] and "done with it" not in (row["reason"] or "")


def test_rejection_keeps_machine_reason_and_suggestion_keeps_fields(store):
    ids = seed(store)
    apply_ops(store, "S", parse_ops("FLD %s..%s early" % (E(ids[1]), E(ids[2]))))
    res, = apply_ops(store, "S", parse_ops("DRP %s,%s reason=my note" % (E(ids[1]), E(ids[3]))))
    assert res.status == "rejected" and "my note" not in res.reason.split("; suggestion")[0]
    assert "not in the context" in res.reason or "folded" in res.reason or "context" in res.reason
    assert "my note" in res.reason.split("; suggestion")[1]  # suggestion line preserved it
    res, = apply_ops(store, "S", parse_ops("DRP %s,%s n1" % (E(ids[1]), E(ids[3]))))  # bare text, no reason= or u= in the suggestion
    sug = res.reason.split("; suggestion")[1]
    assert res.status == "rejected" and "n1" in sug and "u=" not in sug and "reason=" not in sug


def test_typo_suggestion_keeps_the_reason_bare(store):
    ids = seed(store)
    bad = E(ids[1])[:-1] + ("A" if E(ids[1])[-1] != "A" else "B")
    res, = apply_ops(store, "S", parse_ops("DRP %s why not" % bad))
    assert res.status == "rejected" and "DRP %s why not" % E(ids[1]) in res.reason and "u=" not in res.reason


def test_protected_still_rejects(store):
    ids = seed(store)
    res, = apply_ops(store, "S", parse_ops("DRP %s reason=x" % E(ids[2])), protected={ids[2]})
    assert res.status == "rejected" and "protected" in res.reason


# ---- dashboard
def db_seed(store):
    ids = seed(store)
    apply_ops(store, "S", parse_ops("FLD %s..%s the full summary text <b>&</b>" % (E(ids[1]), E(ids[2]))))
    apply_ops(store, "S", parse_ops("FLD %s stub" % E(ids[1])))  # rejected: not in context
    apply_ops(store, "S", parse_ops("DRP %s reason=cleanup <i>" % E(ids[4])))
    apply_ops(store, "S", parse_ops("DRP B-1 bogus"))  # ERR row
    return ids


def test_load_data_time_outputs_reason(store, lynx_blocks_db):
    db_seed(store)
    path = store.db_path
    store.close()
    data = viewer.load_data(str(path), "S")
    ops = {(o["code"], o["result"]): o for o in data["ops"]}
    fld = ops[("FLD", "applied")]
    assert fld["time"] == pytest.approx(fld["time"]) and isinstance(fld["time"], float)
    assert fld["time_text"][:2] == "20" and ":" in fld["time_text"] and fld["time_text"] != str(fld["time"])
    assert len(fld["outputs"]) == 1 and "the full summary text <b>&</b>" in fld["outputs"][0]["text"]
    assert fld["outputs"][0]["id"].startswith("B-")
    assert ops[("FLD", "rejected")]["outputs"] == []
    assert ops[("DRP", "applied")]["user_reason"] == "cleanup <i>"
    assert ops[("ERR", "rejected")]["user_reason"] == "" and ops[("ERR", "rejected")]["parsed"] == ""
    assert ops[("DRP", "applied")]["outputs"] == []


def test_legacy_rows_render(store):
    db_seed(store)
    store.conn.execute("INSERT INTO ops (session, turn, code, raw, parsed, author, result, reason, fill_before, fill_after, created_at) "
                       "VALUES ('S', 0, 'SUM', 'SUM old', 'not json', 'x', 'applied', '', 0, 0, 0)")
    store.conn.commit()
    path = store.db_path
    store.close()
    ops = viewer.load_data(str(path), "S")["ops"]
    legacy = [o for o in ops if o["code"] == "SUM"][0]
    assert legacy["user_reason"] == "" and legacy["outputs"] == []
    assert viewer.format_time(None) == "" and viewer.format_time("junk") == "junk"


def test_page_has_class_whitelists_and_markers():
    page = viewer.PAGE
    for cls in ("role-user", "role-assistant", "role-tool", "role-other", "op-FLD", "op-LOD", "op-DRP", "op-PRT", "op-SRC",
                "op-ERR", "op-other", ".row.rejected", ".row.sel"):
        assert cls in page
    assert "REJECTED" in page and "ROLES.indexOf" in page and "OPCODES.indexOf" in page
    assert page.count("fetch(") == 3  # load(), runSearch(), openHit() (ticket 1210)
    assert "setInterval" not in page and "setTimeout" not in page
    assert viewer.ROLE_CLASSES == ("user", "assistant", "tool") and "ERR" in viewer.OP_CLASSES
