# @file_purpose Ticket 1220 tests: DRP u= is gone for new drops, legacy u=/authorised_by rows still work (SRC mark, LOD, report, dashboard), regression on the real failing DRP lines
# @keywords test_legacy_drp_u DRP u= authorised_by legacy search report dashboard load_data regression unexpected text 1220
import json

import pytest

import report
import viewer
from block_id import encode as E
from ops_parser import DropOp, LineError, parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store

S = "S"

REAL_FAILED_LINES = [  # raw strings of ops 1523-1528 and 1725-1727 of the live database (only the text)
    "DRP B-6FKY,B-6FMW Raw read-only DB query rows; aggregate findings are preserved in ticket #1190.",
    "DRP B-44BY,B-44CW,B-44DT,B-44ER Old unrelated Lynx index outputs.",
    "DRP B-442G..B-4468 Old unrelated Lynx index outputs.",
    "DRP B-46EP..B-46JD Old Hermes slash-command research.",
    "DRP B-45YP..B-462E Old Hermes hook research.",
    "DRP B-4NKW,B-4NMT,B-4NNR,B-4NPP Ticket creation tool outputs for #1150-#1180; contents are in repo.",
    "DRP B-3ZYY..B-402M Earlier code inspection for dashboard, superseded by current code and tickets.",
    "DRP B-4KH2,B-4KJ0 Old ticket workflow skill output; current commit/review workflow is retained in B-877V/B-88DE.",
]


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def legacy_drop(store, bid, user, raw=None):
    """Write what an old ``DRP B-x u=B-y`` did: state ``dropped``, an ``authorised_by`` edge and an ops row with ``u``."""
    [res] = apply_ops(store, S, parse_ops("DRP %s" % E(bid)))  # the real drop, with frontier snapshot
    assert res.status == "applied"
    with store.transaction() as tx:
        tx.add_edge(bid, user, "authorised_by", 0, res.op_id)
        op_id = tx.next_op_id()
        raw = raw or "DRP %s u=%s reason=old note" % (E(bid), E(user))
        tx.add_op(op_id, S, 1, "DRP", raw, {"code": "DRP", "ids": [E(bid)], "u": E(user), "user_reason": "old note"},
                  "model", "applied", "dropped %s" % E(bid), 0, 0)


@pytest.mark.parametrize("line", REAL_FAILED_LINES)
def test_real_failed_lines_parse_with_a_reason(line):
    [op] = parse_ops(line)
    assert isinstance(op, DropOp) and op.reason == line.split(None, 2)[2] and op.u is None


def test_real_failed_lines_are_never_rejected_for_unexpected_text(store):
    ids = store.register_leaves(S, [Leaf("assistant", "msg %d" % i, "m%d" % i) for i in range(3)])
    for line in REAL_FAILED_LINES:  # the block IDs do not exist here: any rejection is about the blocks
        [res] = apply_ops(store, S, parse_ops(line))
        assert "unexpected text" not in (res.reason or "")


@pytest.mark.parametrize("line", ["DRP B-1Y u=B-2W", "DRP B-1Y u=B-2W because", "DRP B-1Y user=B-2W", "DRP u=B-2W B-1Y",
                                  "DRP B-1Y U = B-2W"])
def test_u_is_rejected_with_one_message(line):
    [r] = parse_ops(line)
    assert isinstance(r, LineError) and r.message == "line 1: DRP no longer takes u=; write DRP <ids> <text>"


def test_text_containing_u_equals_later_is_just_text():
    [r] = parse_ops("DRP B-1Y set menu=B-2W later")
    assert isinstance(r, DropOp) and r.reason == "set menu=B-2W later"


def test_new_drop_writes_no_authorised_by_edge(store):
    a, b = store.register_leaves(S, [Leaf("assistant", "x", "a"), Leaf("assistant", "y", "b")])
    [res] = apply_ops(store, S, parse_ops("DRP %s,%s why" % (E(a), E(b))))
    assert res.status == "applied"
    assert store.authorised_by(a) is None and store.authorised_by(b) is None
    assert store.conn.execute("SELECT count(*) FROM edges WHERE kind = 'authorised_by'").fetchone()[0] == 0


@pytest.mark.parametrize("text", ["LOD", "PRT"])
def test_block_id_in_text_position(text):
    for bad in ("B-1Y B-2W", "B-1Y B-9ZZZ", "B-1Y B-7K3X,B-2W"):
        [r] = parse_ops("%s %s" % (text, bad))
        assert isinstance(r, LineError) and "unexpected block ID" in r.message
    [r] = parse_ops("%s B-1Y the B-tree index" % text)
    assert not isinstance(r, LineError)


def test_legacy_u_drop_is_found_marked_loadable_and_explained(store):
    user, leaf, other = store.register_leaves(S, [Leaf("user", "task", "u"), Leaf("assistant", "secret password hunter2", "l"),
                                                  Leaf("assistant", "plain note hunter2", "o")])
    legacy_drop(store, leaf, user)
    ok_, = apply_ops(store, S, parse_ops("DRP %s no longer needed" % E(other)))  # a new drop: not marked as on request
    assert ok_.status == "applied"
    [hits] = apply_ops(store, S, parse_ops("SRC hunter2"))
    lines = {l.split()[0]: l for l in hits.content.splitlines() if l.startswith("B-")}
    assert "(dropped on user request; LOD %s to load)" % E(leaf) in lines[E(leaf)]
    assert "dropped on user request" not in lines[E(other)]  # SRC output of new drops is unchanged
    [lod] = apply_ops(store, S, parse_ops("LOD %s" % E(leaf)), loaded_to_frontier=False)
    assert lod.status == "applied" and "hunter2" in lod.content
    [rej] = apply_ops(store, S, parse_ops("DRP %s" % E(leaf)))
    assert "dropped on request of %s" % E(user) in rej.reason


def test_legacy_rows_render_in_report_and_dashboard(store, lynx_blocks_db):
    user, leaf = store.register_leaves(S, [Leaf("user", "task", "u"), Leaf("assistant", "old content", "l")])
    legacy_drop(store, leaf, user)
    text = report.build(lynx_blocks_db, S)
    assert "DRP" in text and E(leaf) in text
    data = viewer.load_data(lynx_blocks_db, S)
    drp = [o for o in data["ops"] if o["code"] == "DRP"]
    assert drp and drp[0]["user_reason"] == "old note" and json.loads(drp[0]["parsed"])["u"] == E(user)
    assert "u=" in drp[0]["raw"]
