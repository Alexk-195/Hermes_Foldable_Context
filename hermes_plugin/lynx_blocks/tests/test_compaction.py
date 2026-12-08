# @file_purpose Tests of compaction (pure): stub row uids, pending difference, durable commit rows, rendering unchanged after a commit, emergency ladder with protection and tool pairs, group fold, per-session uids (branch copies)
# @keywords test_compaction compress_rows pending_difference build_rows stub_uid emergency_compress ladder group fold tool pairs protected progress branch copy message_uid shared session rendering unchanged commit
import json

import pytest

import block_id
import compaction as cp
import message_blocks as mb
from context_ops_tool import EngineConfig
from conv_helpers import Conv, real_user
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Store

S = "sess"
CFG = EngineConfig()


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def is_real(msg, session=S):
    return real_user(msg) and not mb.is_stub_row(session, msg)


def history(pairs=6, size=300):
    c = Conv()
    c.user("the task " + "x" * 100)
    for i in range(pairs):
        c.call(result="tool result %d " % i + "y" * size)
    c.assistant("done")
    for i in range(3):
        c.user("more %d" % i)
        c.assistant("ok %d" % i)
    c.user("current")
    return c


def register(store, conv, session=S):
    by_uid = mb.register_messages(store, session, conv.rows)
    return [by_uid[r["message_uid"]] for r in conv.rows]


def fold(store, ids, a, b, text="folded", session=S):
    [res] = apply_ops(store, session, parse_ops("FLD %s..%s %s" % (block_id.encode(ids[a]), block_id.encode(ids[b]), text)))
    assert res.status == "applied", res.reason
    return res


def run(store, rows, session=S, **kw):
    kw.setdefault("config", CFG)
    kw.setdefault("is_real_user", lambda m: is_real(m, session))
    return cp.compress_rows(store, session, rows, **kw)


def request_of(store, rows, session=S, system="SYS"):
    """What select_context makes of these stored rows (the request copy has no message_uid, like Hermes')."""
    api = [{"role": "system", "content": system}] + [
        {k: v for k, v in r.items() if k not in ("message_uid", "_compaction_tail")} for r in rows]
    return mb.build_request(store, session, api, rows)


# ------------------------------------------------------------------------------------------------ stub uids

def test_stub_uid_roundtrip_is_32_hex_and_bound_to_the_session():
    uid = mb.stub_uid("sess-a", 12345)
    assert len(uid) == 32 and int(uid, 16) >= 0
    assert mb.stub_block("sess-a", uid) == 12345
    assert mb.stub_block("sess-b", uid) is None  # a branch copy's stub rows are not ours
    assert mb.stub_block("sess-a", "f" * 32) is None and mb.stub_block("sess-a", None) is None
    assert mb.is_stub_row("sess-a", {"role": "user", "content": "x", "message_uid": uid})
    assert not mb.is_stub_row("sess-b", {"role": "user", "content": "x", "message_uid": uid})


def test_same_message_uid_in_two_sessions_gets_a_block_in_each(store):
    c = history()
    a = register(store, c, "A")
    b = register(store, c, "B")  # branch copy: same rows, other session
    assert set(a).isdisjoint(b) and len(a) == len(b) == len(c.rows)
    assert store.frontier("A") == a and store.frontier("B") == b
    assert store.pair_group(b[2]) == {b[1], b[2]}  # the pair link stays inside the session
    assert register(store, c, "B") == b  # idempotent per session


# ------------------------------------------------------------------------------------------------ pending difference

def test_no_difference_for_fresh_rows_then_difference_after_a_fold(store):
    c = history()
    assert cp.pending_difference(store, S, c.rows) == (False, frozenset())
    ids = register(store, c)
    fold(store, ids, 1, 6)
    differs, sig = cp.pending_difference(store, S, c.rows)
    assert differs and sig
    assert cp.pending_difference(store, S, c.rows) == (differs, sig)  # same difference, same signature


def test_rows_without_uid_at_the_end_do_not_count(store):
    c = history()
    register(store, c)
    c.user("brand new", uid=False)
    assert cp.pending_difference(store, S, c.rows)[0] is False


def test_commit_writes_stub_rows_and_keeps_uids_and_pairs(store):
    c = history()
    ids = register(store, c)
    res = fold(store, ids, 1, 6, "tools 1-3 gone")
    out = run(store, c.rows)
    assert out.plan is not None
    rows = out.plan.rows
    stub = rows[1]
    assert stub["role"] == "user" and stub["content"].startswith("[%s = FLD" % block_id.encode(res.new_block))
    assert mb.stub_block(S, stub["message_uid"]) == res.new_block
    assert len(rows) == len(c.rows) - 5
    # every kept row is the original (uid, content, tool ids)
    kept = [r for r in rows if not mb.is_stub_row(S, r)]
    assert [r["message_uid"] for r in kept] == [r["message_uid"] for r in c.rows if r not in c.rows[1:7]]
    assert cp.tool_pairs_ok(rows)
    # after the commit the stored rows and the frontier agree
    assert cp.pending_difference(store, S, rows)[0] is False


def test_rendering_is_unchanged_by_the_commit(store):
    c = history()
    ids = register(store, c)
    fold(store, ids, 1, 6)
    before = request_of(store, c.rows)
    rows = run(store, c.rows).plan.rows
    after = request_of(store, rows)
    assert before is not None and json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)
    # and again after a second commit attempt that has nothing to do
    assert run(store, rows).plan is None


def test_tail_rows_are_tagged_and_nothing_else(store):
    c = history()
    ids = register(store, c)
    fold(store, ids, 1, 6)
    rows = run(store, c.rows).plan.rows
    tagged = [i for i, r in enumerate(rows) if r.get("_compaction_tail")]
    assert tagged == list(range(2, len(rows)))  # everything after the stub is the carried tail
    assert not rows[0].get("_compaction_tail") and not rows[1].get("_compaction_tail")


def test_persistence_marker_is_not_carried_into_the_new_rows(store):
    c = history()
    ids = register(store, c)
    fold(store, ids, 1, 6)
    for r in c.rows:
        r["_db_persisted"] = True
    rows = run(store, c.rows).plan.rows
    assert all("_db_persisted" not in r for r in rows)
    assert all(r.get("_db_persisted") for r in c.rows)  # the input is not touched


def test_nothing_pending_means_no_plan(store):
    c = history()
    register(store, c)
    out = run(store, c.rows)
    assert out.plan is None and "no shrink" in out.reason


def test_commit_that_would_not_shrink_is_not_made(store):
    c = Conv()
    c.user("a")
    c.assistant("b")
    c.user("c")
    c.assistant("d")
    c.user("e")
    ids = register(store, c)
    fold(store, ids, 0, 1, "a long stub that is longer than the two short rows it replaces " * 3)
    out = run(store, c.rows)
    assert out.plan is None  # Hermes would refuse a candidate that grows; we do not offer one


def test_folded_last_assistant_reply_is_not_a_permanent_difference(store):
    """Hermes re-inserts the newest plain assistant reply at every commit, so a fold of it must not look pending forever."""
    c = Conv()
    c.user("q1")
    a1 = c.assistant("reply " * 40)
    c.user("q2")
    c.assistant("reply2 " * 40)
    c.user("q3")
    c.assistant("reply3 " * 40)  # the newest plain reply
    c.user("q4")
    ids = register(store, c)
    fold(store, ids, 0, 1, "first")  # earlier part
    fold(store, ids, 5, 5, "the newest reply folded")  # fold only the newest reply
    out = run(store, c.rows)
    rows = out.plan.rows
    # the host puts the reply back after the commit
    reply = dict(c.rows[5])
    rows2 = rows[:rows.index(next(r for r in rows if mb.is_stub_row(S, r) and "newest reply folded" in r["content"])) + 1] \
        + [reply] + rows[rows.index(next(r for r in rows if mb.is_stub_row(S, r) and "newest reply folded" in r["content"])) + 1:]
    assert cp.pending_difference(store, S, rows2)[0] is False


def test_row_without_uid_between_rows_with_uid_blocks_the_commit(store):
    c = history()
    ids = register(store, c)
    fold(store, ids, 1, 6)
    c.rows[9].pop("message_uid")
    assert run(store, c.rows).plan is None


def test_stub_rows_of_another_session_are_ordinary_rows_here(store):
    c = history()
    ids = register(store, c)
    fold(store, ids, 1, 6)
    rows = run(store, c.rows).plan.rows
    other = "branch"  # the committed rows copied into another session
    by_uid = mb.register_messages(store, other, rows)
    assert len(by_uid) == len(rows)  # the stub row is a leaf there
    assert cp.pending_difference(store, other, rows) == (False, frozenset())


# ------------------------------------------------------------------------------------------------ ladder

def tokens(rows):
    return cp.default_estimate(rows)


def test_overflow_ladder_shrinks_by_more_than_five_percent_and_keeps_every_block(store):
    c = history(pairs=12, size=800)
    ids = register(store, c)
    before = tokens(c.rows)
    out = run(store, c.rows, estimate=tokens, target_tokens=before // 2, must_shrink=True)
    assert out.plan is not None
    rows = out.plan.rows
    assert tokens(rows) < before * 0.95 and len(rows) < len(c.rows)
    assert cp.tool_pairs_ok(rows)
    # protection: the last three real user rows stay as they are, and so do the newest tool pairs
    users = [r for r in c.rows if real_user(r)]
    kept_uids = {r["message_uid"] for r in rows}
    assert all(u["message_uid"] in kept_uids for u in users[-3:])
    # no block disappeared: every leaf is still known and each folded one has a path up to a stub
    for b in ids:
        assert store.info(b) is not None
    folded = [b for b in ids if store.info(b)["state"] == "folded"]
    assert folded and all(store.info(b)["node"] in {n.block_id for n in store.render(S)} for b in folded)
    ops = [o for o in store.op_log(S) if o["author"] == "emergency_compress"]
    assert ops and all(o["code"] == "FLD" and o["result"] == "applied" for o in ops)
    assert cp.pending_difference(store, S, rows)[0] is False  # the commit contains the folds


def test_ladder_only_above_the_line_or_when_asked(store):
    c = history(pairs=12, size=800)
    register(store, c)
    out = run(store, c.rows, estimate=tokens, line_tokens=10 ** 9, target_tokens=100)
    assert out.plan is None and not [o for o in store.op_log(S) if o["author"] == "emergency_compress"]
    out = run(store, c.rows, estimate=tokens, line_tokens=100, target_tokens=tokens(c.rows) // 2)
    assert out.plan is not None and out.plan.mode == "ladder"
    assert [o for o in store.op_log(S) if o["author"] == "emergency_compress"]


def test_manual_compress_folds_at_least_ten_percent_even_below_target(store):
    c = history(pairs=12, size=800)
    register(store, c)
    before = tokens(c.rows)
    out = run(store, c.rows, estimate=tokens, to_target=True, target_tokens=before * 2)
    assert out.plan is not None and tokens(out.plan.rows) <= before * 0.90


def test_never_folds_protected_blocks_or_splits_a_pair(store):
    c = Conv()
    c.user("old task " + "x" * 400)
    c.assistant("old answer " + "y" * 400)
    c.user("current")
    c.call(result="r1 " + "z" * 2000)
    c.call(result="r2 " + "z" * 2000)
    c.call(result="r3 " + "z" * 2000)
    ids = register(store, c)
    out = run(store, c.rows, estimate=tokens, target_tokens=10, must_shrink=True)
    assert out.plan is not None
    kept = {r["message_uid"] for r in out.plan.rows}
    for r in c.rows[2:]:  # current user message and the three newest pairs are protected
        assert r["message_uid"] in kept
    assert cp.tool_pairs_ok(out.plan.rows)


def test_a_tool_pair_is_folded_as_a_whole_or_not_at_all(store):
    c = Conv()
    c.user("u0")
    for i in range(8):
        c.call(result="r%d " % i + "z" * 500)
    c.user("u1")
    c.user("u2")
    c.user("u3")
    c.assistant("end")
    ids = register(store, c)
    out = run(store, c.rows, estimate=tokens, must_shrink=True, target_tokens=1)
    rows = out.plan.rows
    assert cp.tool_pairs_ok(rows)
    for pair_call, pair_res in ((c.rows[i], c.rows[i + 1]) for i in range(1, 17, 2)):
        in_rows = {pair_call["message_uid"] in {r["message_uid"] for r in rows},
                   pair_res["message_uid"] in {r["message_uid"] for r in rows}}
        assert len(in_rows) == 1


def test_group_fold_when_no_leaf_is_left(store):
    c = history(pairs=3)
    ids = register(store, c)
    # many small stubs the LLM made, nothing else unprotected
    n = len(ids)
    fold(store, ids, 1, 2, "stub one " + "s" * 200)
    fold(store, ids, 3, 4, "stub two " + "s" * 200)
    fold(store, ids, 5, 6, "stub three " + "s" * 200)
    rows = run(store, c.rows).plan.rows
    out = run(store, rows, estimate=tokens, must_shrink=True, target_tokens=1)
    assert out.plan is not None
    group = [r for r in out.plan.rows if mb.is_stub_row(S, r) and "group fold" in r["content"]]
    assert len(group) == 1 and len(out.plan.rows) < len(rows)
    node = mb.stub_block(S, group[0]["message_uid"])
    assert len(store.children(node)) == 3  # the three stubs, reachable by LOD


def test_nothing_foldable_leaves_the_list_alone(store):
    c = Conv()
    c.user("one")
    c.user("two")
    c.user("three")
    register(store, c)
    out = run(store, c.rows, estimate=tokens, must_shrink=True, target_tokens=1)
    assert out.plan is None


def test_tool_pairs_ok_rules():
    call = {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "t", "arguments": "{}"}}]}
    res = {"role": "tool", "tool_call_id": "a", "content": "r"}
    user = {"role": "user", "content": "u"}
    assert cp.tool_pairs_ok([user, call, res, user])
    assert cp.tool_pairs_ok([user, call])  # the call that is still running
    assert not cp.tool_pairs_ok([user, res])
    assert not cp.tool_pairs_ok([call, user, res])
    assert not cp.tool_pairs_ok([call, call, res])


def test_branch_copy_sessions_commit_independently(store):
    c = history()
    ids_a = register(store, c, "A")
    ids_b = register(store, c, "B")
    fold(store, ids_a, 1, 6, session="A")
    # B has no folds: nothing pending there, and A's commit does not depend on B
    assert cp.pending_difference(store, "B", c.rows) == (False, frozenset())
    rows = run(store, c.rows, session="A").plan.rows
    assert cp.pending_difference(store, "B", c.rows) == (False, frozenset())
    assert store.frontier("B") == ids_b
    assert cp.pending_difference(store, "A", rows)[0] is False


def test_persistence_markers_do_not_count_as_shrink(store):
    """Hermes' estimate counts the ``_db_persisted`` marker; the new rows carry none. That must not look like progress."""
    c = history(pairs=12, size=800)
    register(store, c)
    marked = [dict(r, _db_persisted=True) for r in c.rows]
    est = lambda rows: sum(len(json.dumps(r, sort_keys=True)) for r in rows) // 4  # a size that sees every key
    out = run(store, marked, estimate=est, to_target=True, target_tokens=est(marked) * 2)
    assert out.plan is not None and out.plan.new_nodes > 0  # the oldest 10 % were really folded
    untagged = [{k: v for k, v in r.items() if k != "_compaction_tail"} for r in out.plan.rows]  # the tag is dropped by Hermes
    assert est(untagged) <= est(c.rows) * 0.9
