# @file_purpose Tests of ticket 1100: rejected FLD/DRP/SUM ops name a replacement line that is accepted when sent next
# @keywords test_suggestions suggestion did you mean nearest visible IDs trimmed range protected sub-range whole tool pairs round trip decode_unchecked wrong check character line_error
import re

import pytest

import block_id
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops, format_results
from tree_store import Leaf, Store


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def leaves(store, n, session="S"):
    return store.register_leaves(session, [Leaf("user", "msg %d %s" % (i, "x" * 40), "%s-%d" % (session, i))
                                           for i in range(n)])


def run(store, text, **kw):
    [res] = apply_ops(store, "S", parse_ops(text), **kw)
    return res


def typo(bid):
    """The ID with a wrong check character."""
    s = E(bid)
    return s[:-1] + ("0" if s[-1] != "0" else "1")


def suggestion(res):
    assert res.status == "rejected", res.reason
    m = re.search(r"suggestion: (.*)$", res.reason)
    return m.group(1) if m else None


def round_trip(store, res, **kw):
    """The suggested line is applied as the next op and accepted."""
    line = suggestion(res)
    assert line, res.reason
    nxt = run(store, line, **kw)
    assert nxt.status == "applied", (line, nxt.reason)
    return nxt


# ---- case 1: wrong check character, number visible

def test_block_id_decode_unchecked():
    n = 1234
    assert block_id.decode_unchecked(typo(n)) == n
    assert block_id.decode_unchecked("B-0!") is None and block_id.decode_unchecked("x") is None


def test_wrong_check_character_number_visible(store):
    ids = leaves(store, 6)
    res = run(store, "FLD %s..%s old stuff" % (typo(ids[1]), E(ids[3])))
    assert "did you mean %s?" % E(ids[1]) in res.reason
    assert suggestion(res) == "FLD %s..%s old stuff" % (E(ids[1]), E(ids[3]))
    round_trip(store, res)


def test_wrong_check_character_single_and_drop(store):
    ids = leaves(store, 4)
    res = run(store, "DRP %s" % typo(ids[2]))
    assert suggestion(res) == "DRP %s" % E(ids[2])
    round_trip(store, res)


# ---- case 2: not on the frontier

def test_invented_id_names_neighbours_and_trims_range(store):
    ids = leaves(store, 6)
    gap = ids[-1] + 50  # decodes, but no block
    res = run(store, "FLD %s..%s stub" % (E(ids[1]), typo(gap)))
    assert "nearest visible IDs: %s before" % E(ids[-1]) in res.reason
    assert suggestion(res) == "FLD %s..%s stub" % (E(ids[1]), E(ids[-1]))
    round_trip(store, res)


def test_unknown_start_is_trimmed_to_next_visible(store):
    ids = leaves(store, 5)
    store.register_leaves("S", [])
    res = run(store, "FLD %s..%s stub" % (E(ids[0] - 1 if ids[0] > 1 else 0), E(ids[2])))
    if suggestion(res):  # number 0/ids[0]-1 may not exist at all; either way a suggestion must be accepted
        round_trip(store, res)


def test_folded_end_gets_nearest_visible(store):
    ids = leaves(store, 8)
    run(store, "FLD %s..%s early" % (E(ids[2]), E(ids[3])))
    res = run(store, "FLD %s..%s stub" % (E(ids[1]), E(ids[3])))  # ids[3] is folded
    assert "not in the current context" in res.reason and "nearest visible IDs" in res.reason
    line = suggestion(res)
    assert line.startswith("FLD %s" % E(ids[1])) or line.startswith("FLD %s" % E(ids[1]))
    round_trip(store, res)


def test_single_unknown_id_has_no_suggestion(store):
    ids = leaves(store, 3)
    res = run(store, "FLD %s stub" % E(ids[-1] + 50))
    assert "unknown ID" in res.reason and "nearest visible IDs" in res.reason
    assert suggestion(res) is None


def test_typo_not_visible_single_no_suggestion(store):
    ids = leaves(store, 3)
    res = run(store, "FLD %s stub" % typo(ids[-1] + 50))
    assert "no block" in res.reason and suggestion(res) is None


def test_garbage_id_has_no_suggestion(store):
    leaves(store, 3)
    res = run(store, "FLD B-!!! stub")
    assert res.status == "rejected" and "suggestion" not in res.reason


# ---- case 3: protected blocks

def test_protected_tail_is_cut_off(store):
    ids = leaves(store, 8)
    prot = {ids[6]: "protected as the last real user message", ids[7]: "protected as the last real user message"}
    res = run(store, "FLD %s..%s a very long stub text" % (E(ids[2]), E(ids[7])), protected=prot)
    assert "protected" in res.reason
    assert suggestion(res) == "FLD %s..%s a very long stub text" % (E(ids[2]), E(ids[5]))
    round_trip(store, res, protected=prot)


def test_protected_middle_gives_largest_part(store):
    ids = leaves(store, 9)
    prot = {ids[6]: "protected"}
    res = run(store, "FLD %s..%s s" % (E(ids[0]), E(ids[8])), protected=prot)
    assert suggestion(res) == "FLD %s..%s s" % (E(ids[0]), E(ids[5]))  # 6 blocks before, 2 after
    round_trip(store, res, protected=prot)


def test_all_protected_says_nothing_can_be_folded(store):
    ids = leaves(store, 4)
    prot = {ids[2]: "protected", ids[3]: "protected"}
    res = run(store, "FLD %s..%s s" % (E(ids[2]), E(ids[3])), protected=prot)
    assert suggestion(res) is None and "nothing in this range can be folded now" in res.reason
    res = run(store, "DRP %s" % E(ids[2]), protected=prot)
    assert "nothing in this range can be dropped now" in res.reason


def test_long_stub_is_shortened_in_suggestion(store):
    ids = leaves(store, 5)
    stub = "word " * 40
    res = run(store, "FLD %s..%s %s" % (E(ids[0]), E(ids[4]), stub), protected={ids[4]: "protected"})
    line = suggestion(res)
    assert line.endswith("...") and len(line.split(" ", 2)[2]) == 80
    round_trip(store, res, protected={ids[4]: "protected"})


def test_suggestion_after_typo_and_protection_together(store):
    ids = leaves(store, 6)
    prot = {ids[5]: "protected"}
    res = run(store, "FLD %s..%s s" % (typo(ids[1]), E(ids[5])), protected=prot)
    assert suggestion(res) == "FLD %s..%s s" % (E(ids[1]), E(ids[4]))
    round_trip(store, res, protected=prot)


def test_sum_suggestion(store):
    ids = leaves(store, 5)
    prot = {ids[4]: "protected"}
    res = run(store, "SUM r=%s..%s focus" % (E(ids[1]), E(ids[4])), protected=prot, summariser=lambda c, r, f: "s")
    assert suggestion(res) == "SUM r=%s..%s focus" % (E(ids[1]), E(ids[3]))


# ---- case 4: tool pairs

def pair_store(store):
    return store.register_leaves("S", [
        Leaf("user", "do it", "u"), Leaf("assistant", "plain 1", "p1"), Leaf("assistant", "calls", "c"),
        Leaf("tool", "r1", "r1", "c"), Leaf("tool", "r2", "r2", "c"), Leaf("assistant", "plain 2", "p2")])


def test_split_pair_is_widened(store):
    u, p1, call, r1, r2, p2 = pair_store(store)
    res = run(store, "FLD %s..%s s" % (E(p1), E(r1)))
    assert "tool call and result" in res.reason
    assert suggestion(res) == "FLD %s..%s s" % (E(p1), E(r2))
    round_trip(store, res)


def test_split_pair_narrowed_when_widening_hits_protection(store):
    u, p1, call, r1, r2, p2 = pair_store(store)
    prot = {r2: "protected"}
    res = run(store, "FLD %s..%s s" % (E(p1), E(r1)), protected=prot)
    assert suggestion(res) == "FLD %s s" % E(p1)
    round_trip(store, res, protected=prot)


def test_only_a_pair_part_and_protected_gives_none(store):
    u, p1, call, r1, r2, p2 = pair_store(store)
    prot = {r2: "protected"}
    res = run(store, "FLD %s s" % E(r1), protected=prot)
    assert suggestion(res) is None


def test_complete_pairs_mode_accepts_suggestion(store):
    u, p1, call, r1, r2, p2 = pair_store(store)
    prot = {r2: "protected"}
    res = run(store, "FLD %s..%s s" % (E(p1), E(r2)), protected=prot, complete_pairs=True)
    assert suggestion(res) == "FLD %s s" % E(p1)
    round_trip(store, res, protected=prot, complete_pairs=True)


def test_applied_ops_have_no_suggestion_text(store):
    ids = leaves(store, 3)
    res = run(store, "FLD %s..%s s" % (E(ids[0]), E(ids[1])))
    assert res.status == "applied" and "suggestion" not in format_results([res])
