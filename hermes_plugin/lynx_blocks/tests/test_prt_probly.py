# @file_purpose Opt-in probe: PRT-protected blocks survive a manual /compress (engine.compress with force=True); skipped unless LYNX_BLOCKS_PROBES=1
# @keywords test_prt_probly probe PRT protected permanent protection compress force manual /compress emergency ladder engine opt-in LYNX_BLOCKS_PROBES
"""Engine-level probe of what a manual ``/compress`` does to blocks protected with ``PRT`` (ticket 1180).

``/compress`` reaches ``LynxBlocksEngine.compress(force=True, focus_topic=...)``. This probe protects the tool results of
three pairs, calls it that way and checks that the protected blocks (and their tool calls) stay ``visible`` and in the
returned rows while unprotected neighbours are folded, with a control run without PRT.

It is not part of the normal suite. Run it explicitly:

    LYNX_BLOCKS_PROBES=1 scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests/test_prt_probly.py -q -s
"""
import os

import pytest

pytest.importorskip("agent.context_engine")
pytestmark = pytest.mark.skipif(not os.environ.get("LYNX_BLOCKS_PROBES"),
                                reason="opt-in probe: set LYNX_BLOCKS_PROBES=1 to run it")

import block_id
from engine import hermes_estimate
from test_compaction_engine import history, make_engine, ops, start


def states(eng, ids):
    return {i: eng.store().info(i)["state"] for i in ids}


def test_manual_compress_keeps_prt_blocks_and_folds_the_rest():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=100000)
    ids = start(eng, conv)
    prt = [ids[2], ids[6], ids[10]]  # tool results of pairs 1, 3 and 5; a call and its result are one unit
    ops(eng, conv, "PRT " + ",".join(block_id.encode(i) for i in prt))
    before = hermes_estimate(conv.rows)
    rows = eng.compress(conv.rows, force=True, focus_topic="anything")  # what /compress sends
    after = hermes_estimate(rows)
    st = states(eng, ids)
    print("estimate %d -> %d, rows %d -> %d" % (before, after, len(conv.rows), len(rows)))
    print("PRT blocks:", {i: st[i] for i in prt})
    print("folded:", [i for i, s in st.items() if s == "folded"])
    assert after < before
    assert all(st[i] == "visible" for i in prt)
    uids = {r["message_uid"] for r in rows}
    for i in prt:  # the protected result and the call of its pair are both still in the list
        assert conv.rows[ids.index(i)]["message_uid"] in uids
        assert conv.rows[ids.index(i) - 1]["message_uid"] in uids
    assert any(s == "folded" for s in st.values())


def test_control_without_prt_folds_the_same_blocks():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=100000)
    ids = start(eng, conv)
    eng.compress(conv.rows, force=True, focus_topic="anything")
    st = states(eng, ids)
    assert any(st[ids[k]] == "folded" for k in (2, 6, 10))
