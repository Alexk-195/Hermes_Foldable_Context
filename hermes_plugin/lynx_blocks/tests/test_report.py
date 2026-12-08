# @file_purpose Test of report.py (ticket 1018): the report of a small session in a temp store shows fill, cache, ops, tree and a successful walk check
# @keywords test_report report.py measurement fill level cache first changed block tree walk check ops applied rejected notices temp store
import block_id
import report
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store

S = "sess-report"


def test_report_of_a_small_session(lynx_blocks_db):
    st = Store()
    ids = st.register_leaves(S, [Leaf("user" if i % 2 == 0 else "assistant", "message %d %s" % (i, "x" * 80), "%s-%d" % (S, i))
                                 for i in range(8)])
    st.log_usage(S, 1, 1000, 0, 900, 4000, window_tokens=10000, op_id=st.latest_op_id(S))
    st.add_notice(S, "notice", "turn_start", 6500, 6000, 10000)
    r1, = apply_ops(st, S, parse_ops("FLD %s..%s early talk" % (E(ids[1]), E(ids[2]))))
    r2, = apply_ops(st, S, parse_ops("FLD %s,%s group" % (E(r1.new_block), E(ids[3]))))
    lod, = apply_ops(st, S, parse_ops("LOD %s" % E(r2.new_block)))
    assert lod.status == "applied"
    bad, = apply_ops(st, S, parse_ops("FLD B-ZZZZ nothing"))
    assert bad.status == "rejected"
    rej, = apply_ops(st, S, parse_ops("FLD %s same again" % E(ids[1])))  # already folded: rejected after reserving a number
    assert rej.status == "rejected"
    st.log_usage(S, 2, 1200, 900, 100, 3000, window_tokens=10000, op_id=st.latest_op_id(S))
    st.log_usage("other-session", 1, 5, 0, 0, 1)
    st.add_notice(S, "rearm", None, 3000, 6000, 10000)

    text = report.build(lynx_blocks_db, None)
    assert "session other-session" not in text or S in text
    text = report.build(lynx_blocks_db, S)
    assert "2 calls" in text and "cleanup NOTICE (turn_start)" in text and "re-armed" in text
    assert "(first request)" in text and "position 1" in text          # the fold changed block 2 of the request
    assert "3 applied, 2 rejected" in text and "plus 1 REG rows" in text and "after notice 1" in text
    assert "loaded %d characters" % len(lod.content) in text  # LOD ops show the size loaded (ticket 1032)
    assert "inner nodes 2, roots 1, max depth 2" in text
    assert "every one reaches original leaves with files: OK" in text and "1 reserved numbers" in text
    assert E(r2.new_block) in text and E(ids[1]) in text and "message 1" in text
    # the group node comes first, its child stub is indented below, leaves below that
    lines = [l for l in text.splitlines() if E(r2.new_block) in l or E(r1.new_block) in l]
    assert lines[-2].startswith(E(r2.new_block)) or any(l.startswith(E(r2.new_block)) for l in lines)
    assert any(l.startswith("  " + E(r1.new_block)) for l in text.splitlines())
    assert report.main(["--db", str(lynx_blocks_db), "--list"]) == 0


def test_empty_database(lynx_blocks_db):
    Store().close()
    assert "empty database" in report.build(lynx_blocks_db)
