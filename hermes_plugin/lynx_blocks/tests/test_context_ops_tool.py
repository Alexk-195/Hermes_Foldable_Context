# @file_purpose End-to-end tests of run_context_ops on a fake conversation: FLD LOD DRP SUM with a fake summariser, protection, split pairs, typo and unknown IDs, LOD content once, fill level, op log
# @keywords test_context_ops_tool run_context_ops EngineConfig stub_summariser fill_line protection keep_users keep_pairs LOD once tool result leaf fake summariser room cleanup_fraction
import json

import pytest

import block_id
import message_blocks as mb
from context_ops_tool import TOOL_SCHEMA, EngineConfig, fill_line, run_context_ops, stub_summariser
from conv_helpers import Conv, real_user
from tree_store import Store

S = "sess"


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def fake_sum(context_texts, replace_texts, focus):
    return "short [%s]" % focus


class Session:
    """A fake agent loop: request() is what select_context renders, ops() runs a context_ops call and, like Hermes,
    appends the call row and its tool result row to the conversation."""

    def __init__(self, store, **cfg):
        self.store, self.conv, self.known = store, Conv(), {}
        self.cfg = EngineConfig(**cfg)

    def request(self):
        return mb.build_request(self.store, S, self.conv.request(), self.conv.clones(), known=self.known)

    def names(self, rows):
        by = mb.register_messages(self.store, S, self.conv.clones(), None, self.known)
        return [block_id.encode(by[r["message_uid"]]) for r in rows]

    def ops(self, text, **kw):
        kw.setdefault("summariser", fake_sum)
        a = self.conv.assistant("", tool_calls=[{"id": "ops%d" % len(self.conv.rows), "type": "function", "function": {
            "name": "context_ops", "arguments": json.dumps({"ops": text})}}])
        out = run_context_ops(self.store, S, {"ops": text}, self.conv.clones(), config=self.cfg,
                              is_real_user_msg=real_user, **kw)
        self.conv.add("tool", out, tool_call_id=a["tool_calls"][0]["id"])
        return out


def big(session, n=8):
    """A user message, n tool pairs and a final answer, then 3 more user turns so the early rows are unprotected."""
    c = session.conv
    c.user("task: " + "t" * 200)
    pairs = [c.call(result="result %d " % i + "r" * 300) for i in range(n)]
    c.assistant("answer " + "a" * 100)
    for i in range(3):
        c.user("followup %d" % i)
        c.assistant("reply %d" % i)
    c.user("current question")
    return pairs


def test_schema_is_short_and_names_the_codes():
    desc = TOOL_SCHEMA["description"]
    assert TOOL_SCHEMA["name"] == "context_ops" and TOOL_SCHEMA["parameters"]["required"] == ["ops"]
    assert len(desc) < 1700  # was 1450; SRC and the DRP hint (ticket 1110) added about 250
    for word in ("B-x:<from>-<to>", "replace=", "cleanup line", "FLD", "LOD", "DRP", "SUM", "..", "u=", "optional", "Protection"):
        assert word in desc


def test_fold_range_end_to_end_and_report(store):
    s = Session(store)
    pairs = big(s)
    first, last = s.names([pairs[0][0], pairs[3][1]])
    before = len(json.dumps(s.request()))
    out = s.ops("FLD %s..%s early tool work" % (first, last))
    assert out.startswith("context_ops: 1 applied, 0 rejected")
    assert "line 1 FLD applied (new block B-" in out and "fill: " in out
    req = s.request()
    assert len(json.dumps(req)) < before
    stub = next(m for m in req if "= FLD" in str(m.get("content")))
    assert stub["role"] == "user" and "early tool work" in stub["content"]
    # the call and its result row are ordinary blocks: the call is an assistant leaf, the result a tool leaf after it
    assert req[-2]["role"] == "assistant" and req[-2]["tool_calls"][0]["function"]["name"] == "context_ops"
    assert req[-1]["role"] == "tool" and req[-1]["tool_call_id"] == req[-2]["tool_calls"][0]["id"]
    assert req[-1]["content"].startswith("[B-") and "line 1 FLD applied" in req[-1]["content"]
    ops = store.op_log(S)
    real = [o for o in ops if o["code"] != "REG"]
    assert [o["code"] for o in real] == ["FLD"] and real[0]["raw"].startswith("FLD ") and real[0]["author"] == "main_llm"


def test_load_content_arrives_once_in_the_tool_result(store):
    s = Session(store)
    pairs = big(s)
    a0, t0 = s.names([pairs[0][0], pairs[0][1]])
    stub = s.ops("FLD %s..%s tool work" % (a0, t0))
    node = [r for r in store.render(S) if r.kind == "fold"][0]
    out = s.ops("LOD %s" % block_id.encode(node.block_id))
    assert "line 1 LOD applied" in out
    marker = "result 0 " + "r" * 300
    assert out.count(marker) == 1
    req = s.request()
    assert sum(json.dumps(m).count(marker) for m in req) == 1  # not rendered a second time as a loaded block
    assert all(r.kind != "loaded" for r in store.render(S))
    loaded = store.conn.execute("SELECT id FROM blocks WHERE kind = 'loaded'").fetchall()
    assert len(loaded) == 1 and "[LOD %s]" % a0 in store.content(loaded[0][0])
    assert store.targets(loaded[0][0], "loaded_from")  # traceable to the loaded blocks
    # the result row can be folded again like any tool result
    t_names = s.names([s.conv.rows[-1]])
    s.ops("LOD %s" % block_id.encode(node.block_id))  # something newer so the old call is outside the newest pairs
    for _ in range(3):
        s.ops("LOD B-ZZZZZ")
    out = s.ops("FLD %s folded again" % t_names[0])
    assert "rejected" in out  # a result is folded together with its call, never alone


def test_pair_must_be_folded_together_and_typos_differ_from_unknown(store):
    s = Session(store, id_style="prefix")  # the call has its own visible ID, so a lonely half is a rejection
    pairs = big(s)
    a, t = s.names(pairs[1])
    assert "tool call and result must be handled together" in s.ops("FLD %s lonely" % t)
    assert "tool call and result must be handled together" in s.ops("DRP %s" % a)
    out = s.ops("FLD B-1Z2 bad\nFLD %s unknown" % block_id.encode(99999))
    assert "invalid" in out.lower() and "unknown ID" in out
    assert "2 rejected" in out


def test_protected_blocks_are_rejected(store):
    s = Session(store, keep_users=2, keep_pairs=3)
    pairs = big(s, n=6)
    users = [r for r in s.conv.rows if r["role"] == "user"]
    names = s.names(users)
    for protected in names[-3:]:
        out = s.ops("FLD %s nope" % protected)
        assert "protected as the current or one of the last 2 real user messages" in out
    out = s.ops("FLD %s old user message folded" % names[0])
    assert "line 1 FLD applied" in out  # older user messages can be folded
    s2 = Session(store)
    # newest K pairs of the running turn: the context_ops call itself is protected on top and not counted
    s2.conv.user("task")
    run = [s2.conv.call(result="r%d" % i) for i in range(5)]
    outs = []
    for i, (a, t) in enumerate(run):
        an, tn = s2.names([a, t])
        outs.append("FLD %s..%s pair %d" % (an, tn, i))
    out = s2.ops("\n".join(outs))
    lines = out.splitlines()[1:6]
    assert [("applied" in l) for l in lines] == [True, True, False, False, False], out
    assert all("one of the last 3 tool pairs of the running turn" in l for l in lines[2:])
    assert "one of the last 3 tool pairs of the running turn" in lines[2]


def test_protection_rejections_name_rules_group_blocks_and_explain_way_out(store):
    messages = [{"role": "system", "content": "SYS", "message_uid": "system"}]
    messages.extend({"role": "user", "content": "user %d" % i, "message_uid": "user-%d" % i}
                    for i in range(3))
    for i in range(4):
        call = {"role": "assistant", "content": "", "message_uid": "call-%d" % i,
                "tool_calls": [{"id": "tool-%d" % i, "type": "function", "function": {
                    "name": "read_file", "arguments": "{}"}}]}
        results = [{"role": "tool", "content": "result %d" % i, "message_uid": "result-%d" % i,
                    "tool_call_id": "tool-%d" % i}]
        if i == 2:  # parallel results still make one protected tool pair
            results.append({"role": "tool", "content": "parallel result", "message_uid": "result-2b",
                            "tool_call_id": "tool-2"})
        messages.extend([call, *results])
    running_call = {"role": "assistant", "content": "", "message_uid": "context-ops-call",
                    "tool_calls": [{"id": "context-ops", "type": "function", "function": {
                        "name": "context_ops", "arguments": "{}"}}]}
    messages.append(running_call)
    by_uid = mb.register_messages(store, S, messages)

    def name(uid):
        return block_id.encode(by_uid[uid])
    ops = "\n".join((
        "FLD %s system" % name("system"),
        "FLD %s,%s users" % (name("user-1"), name("user-2")),
        "FLD %s..%s pair" % (name("call-2"), name("result-2b")),
        "FLD %s current call" % name("context-ops-call"),
    ))

    out = run_context_ops(store, S, {"ops": ops}, messages, config=EngineConfig(keep_users=1, keep_pairs=2),
                          is_real_user_msg=real_user)

    rejected = [line for line in out.splitlines() if " rejected:" in line]
    assert len(rejected) == 4, out
    assert "%s: the system prompt is never changed" % name("system") in rejected[0]
    assert "%s, %s:" % (name("user-1"), name("user-2")) in rejected[1]
    assert "current or one of the last 1 real user messages; fold it later" in rejected[1]
    assert all(name(uid) in rejected[2] for uid in ("call-2", "result-2", "result-2b"))
    assert "one of the last 2 tool pairs of the running turn" in rejected[2]
    assert "fold them after more tool calls or in a later turn" in rejected[2]
    assert "%s: the context_ops call in progress cannot be changed" % name("context-ops-call") in rejected[3]


def test_drp_stub_and_originals_with_or_without_user_request(store):
    s = Session(store)
    pairs = big(s)
    names = s.names([pairs[0][0], pairs[0][1]])
    s.ops("FLD %s..%s work" % tuple(names))
    node = [r for r in store.render(S) if r.kind == "fold"][0]
    assert "line 1 DRP applied" in s.ops("DRP %s" % block_id.encode(node.block_id))
    userrows = [r for r in s.conv.rows if r["role"] == "user"]
    un = s.names(userrows)
    out = s.ops("DRP %s" % un[1])
    assert "line 1 DRP applied" in out
    out = s.ops("LOD %s" % un[1])
    assert "line 1 LOD applied" in out and "followup 0" in out
    out = s.ops("DRP %s u=%s" % (un[0], un[-1]))
    assert "line 1 DRP applied" in out
    injected = s.conv.user("steer text", injected=True)
    inj = s.names([injected])[0]
    old = s.names([pairs[1][0], pairs[1][1]])
    out = s.ops("DRP %s..%s u=%s" % (old[0], old[1], inj))
    assert "not a real user message" in out
    assert not any(str(m.get("content")).startswith("[%s]" % un[0]) for m in s.request())  # gone, the file stays
    assert store.info(block_id.decode(un[0])) is not None


def test_sum_with_fake_summariser_and_stub_and_rejections(store):
    s = Session(store)
    pairs = big(s)
    a, t = s.names([pairs[2][0], pairs[4][1]])
    seen = {}

    def summariser(context, replace, focus):
        seen.update(context=context, replace=replace, focus=focus)
        return "tiny summary"

    ctx = s.names([s.conv.rows[0]])[0]
    out = s.ops("SUM c=%s r=%s..%s keep names" % (ctx, a, t), summariser=summariser)
    assert "line 1 SUM applied (new block B-" in out
    assert seen["focus"] == "keep names" and seen["context"][0].startswith("[%s]" % ctx) and len(seen["replace"]) == 6
    req = s.request()
    node = next(m for m in req if "tiny summary" in str(m.get("content")))
    assert node["role"] == "user" and "[sources: " in node["content"]
    # no summariser: clear reason; the stub is opt in
    a2, t2 = s.names([pairs[5][0], pairs[5][1]])
    assert "no summariser available" in s.ops("SUM r=%s..%s x" % (a2, t2), summariser=None)
    s.cfg.sum_stub = True
    out = s.ops("SUM r=%s..%s x" % (a2, t2), summariser=None)
    assert "line 1 SUM applied" in out
    assert stub_summariser([], ["a" * 100], "")[:20] == "Summary (stub, no LL"
    # a summary that is not shorter is rejected
    a3, t3 = s.names([pairs[6][0], pairs[6][1]])
    assert "not shorter" in s.ops("SUM r=%s..%s x" % (a3, t3), summariser=lambda c, r, f: "x" * 5000)


def test_load_room_before_the_cleanup_line_is_the_only_limit(store):
    s = Session(store)
    assert not hasattr(s.cfg, "max_load_chars")
    pairs = big(s)
    a, t = s.names(pairs[0])
    s.ops("FLD %s..%s work" % (a, t))
    node = [r for r in store.render(S) if r.kind == "fold"][0]
    out = s.ops("LOD %s" % block_id.encode(node.block_id), context_length=100)  # a tiny window leaves no room
    assert "line 1 LOD rejected" in out and "room left before the cleanup line" in out and "fold other blocks first" in out
    out = s.ops("LOD %s" % block_id.encode(node.block_id), context_length=1_000_000)
    assert "line 1 LOD applied" in out and "% of the 1000000-token window" in out


def test_op_294_case_through_the_tool_and_partial_lod_with_repeat(store):
    """A fold of a small and a 25 802 character tool result loads when it fits; a big block loads in parts, and lines
    that an earlier LOD result still carries in the context are not loaded again (the carrier is the tool result row)."""
    s = Session(store)
    c = s.conv
    c.user("task")
    small = c.call(result="s" * 91)
    bigtext = "\n".join("x" * (40 if n < 192 else 39) for n in range(640))
    bigpair = c.call(result=bigtext)
    for i in range(4):
        c.user("followup %d" % i)
        c.assistant("reply %d" % i)
    c.user("current")
    first, last = s.names([small[0], bigpair[1]])
    s.ops("FLD %s..%s early work" % (first, last))
    node = block_id.encode([r for r in store.render(S) if r.kind == "fold"][0].block_id)
    out = s.ops("LOD %s" % node, context_length=20_000)  # cleanup line 52 000 characters
    assert "line 1 LOD applied" in out
    assert len(out) > 26000
    call_row, result_row = s.conv.rows[-2], s.conv.rows[-1]
    big_id = block_id.encode(store.children(block_id.decode(node))[-1])
    # the whole fold is in the context now (as the tool result): the big block cannot be loaded again, not even a part
    again = s.ops("LOD %s:1-50" % big_id)
    assert "line 1 LOD rejected" in again and "is already in the context as" in again
    # drop that tool result and its call, then page through the block
    holder, = s.names([result_row])
    call, = s.names([call_row])
    assert "%s:1-50 is already in the context as %s" % (big_id, holder) in again
    for _ in range(3):  # make the old pair unprotected
        s.conv.user("more")
        s.conv.assistant("ok")
    s.ops("DRP %s..%s" % (call, holder))
    part = s.ops("LOD %s:1-3" % big_id)
    assert "line 1 LOD applied" in part and "[LOD %s:1-3 of 640]" % big_id in part
    tail = s.ops("LOD %s:2-5" % big_id)  # 2-3 are in the context: only 4-5 are new
    assert "loading only 4-5" in tail and "[LOD %s:4-5 of 640]" % big_id in tail and "[LOD %s:2-3" % big_id not in tail
    paged = s.ops("LOD %s:600-610 replace=%s..%s" % (big_id, *s.names([s.conv.rows[-4], s.conv.rows[-3]])))
    assert "line 1 LOD rejected" in paged and "protected" in paged  # the newest pairs cannot be replaced yet


def test_bad_arguments_and_empty(store):
    s = Session(store)
    big(s)
    run = lambda args, msgs="live": run_context_ops(store, S, args, s.conv.clones() if msgs == "live" else msgs,
                                                     config=s.cfg, is_real_user_msg=real_user)
    assert "must be a string" in run({"ops": 5})
    assert "must be a string" in run(None)
    assert "no ops given" in run({"ops": "\n\n"})
    assert "not available" in run({"ops": "LOD B-1"}, msgs=None)
    assert "no session" in run_context_ops(store, None, {"ops": "x"}, [], config=s.cfg, is_real_user_msg=real_user)
    assert "rejected" in run({"ops": "nonsense"})


def test_fill_line():
    assert fill_line(4000, 0).startswith("fill: 4000 characters (about 1000 tokens;")
    assert "50% of the 2000-token window" in fill_line(4000, 2000)
