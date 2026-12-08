# @file_purpose Test of scripts/watch_ops.py (ticket 1034): --once against a temp store with a few ops rows prints the newest non-REG ops of the latest session, newest first
# @keywords test_watch_ops watch_ops watch ops live once REG skip newest first temp store latest session 1034
import subprocess
import sys
from pathlib import Path

import block_id
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store

S = "sess-watch"
SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "watch_ops.py"


def _seed(db_path):
    st = Store(str(db_path))
    ids = st.register_leaves(S, [Leaf("user" if i % 2 == 0 else "assistant", "message %d %s" % (i, "x" * 80),
                                      "%s-%d" % (S, i)) for i in range(6)])
    apply_ops(st, S, parse_ops("FLD %s..%s early talk" % (E(ids[1]), E(ids[2]))))
    apply_ops(st, S, parse_ops("LOD %s" % E(ids[1])))
    apply_ops(st, S, parse_ops("FLD B-ZZZZ nothing"))  # rejected op, still shown
    st.close()


def test_once_prints_latest_ops_newest_first(lynx_blocks_db):
    _seed(lynx_blocks_db)
    out = subprocess.run([sys.executable, str(SCRIPT), "--db", str(lynx_blocks_db), "--once"],
                         capture_output=True, text=True, check=True).stdout
    assert "session=%s" % S in out
    assert "REG" not in out  # engine bookkeeping rows are skipped
    assert "FLD" in out and "LOD" in out
    assert "->" in out  # fill_before -> fill_after column
    lines = [l for l in out.splitlines() if l[:1].isdigit()]
    assert len(lines) == 3
    op_ids = [int(l.split()[0]) for l in lines]
    assert op_ids == sorted(op_ids, reverse=True)  # newest first


def test_once_respects_n_and_session(lynx_blocks_db):
    _seed(lynx_blocks_db)
    out = subprocess.run([sys.executable, str(SCRIPT), "--db", str(lynx_blocks_db), "--once", "-n", "1"],
                         capture_output=True, text=True, check=True).stdout
    lines = [l for l in out.splitlines() if l[:1].isdigit()]
    assert len(lines) == 1
    out = subprocess.run([sys.executable, str(SCRIPT), "--db", str(lynx_blocks_db), "--once",
                          "--session", "no-such-session"],
                         capture_output=True, text=True, check=True).stdout
    assert "(no ops)" in out
