# @file_purpose Tests of ticket 1024 (pure): headlines of leaves, emergency folds as fold nodes with generated or headline stub text, chunking and time budget, task kept, in-loop fold, DRP leaves no trace, re-read hint
# @keywords test_emergency_summaries headlines headline_stub Summaries summariser failing timeout budget chunk keep_task fold_for_request DRP hidden reread_hint folded_reads emergency_compress fold edges sources 5 percent
import json
import threading
import time

import pytest

import block_id
import compaction as cp
import emergency
import headlines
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


def is_real(msg):
    return real_user(msg) and not mb.is_stub_row(S, msg)


def tokens(rows):
    return sum(len(mb.leaf_text(m)) + 4 for m in rows) // 4


def register(store, conv):
    by_uid = mb.register_messages(store, S, conv.rows)
    return [by_uid[r["message_uid"]] for r in conv.rows]


def big_session(turns=4, pairs=3, size=1500):
    """The task, then ``turns`` older turns each with ``pairs`` file reads, then three recent user messages and the current one."""
    c = Conv()
    c.user("TASK: refactor the engine in src/engine.py")
    for t in range(turns):
        c.user("turn %d: please look at things" % t)
        for p in range(pairs):
            c.call("read_file", {"path": "src/mod_%d_%d.py" % (t, p)},
                   result='"""module %d %d docstring"""\n' % (t, p) + "x = 1\n" * (size // 6))
        c.assistant("turn %d done, found the bug in mod_%d_0" % (t, t))
    for i in range(3):
        c.user("recent %d" % i)
        c.assistant("ok %d" % i)
    c.user("current question")
    return c


def run(store, conv, summaries=None, **kw):
    kw.setdefault("estimate", tokens)
    kw.setdefault("must_shrink", True)
    kw.setdefault("target_tokens", tokens(conv.rows) // 3)  # the leaf round gets there; the group fold stays out
    return cp.compress_rows(store, S, conv.rows, config=CFG, is_real_user=is_real, summaries=summaries, **kw)


def fake_summariser(calls=None):
    def f(context, replace, focus, timeout=None):
        if calls is not None:
            calls.append((context, replace, focus, timeout))
        return "SUMMARY of %d blocks: decisions kept, see src/engine.py" % len(replace)
    return f


def summary_nodes(store):
    return [b for b in range(1, 10 ** 4) if store.info(b) and store.info(b)["kind"] == "fold"]


# ------------------------------------------------------------------------------------------------ headlines

def test_tool_result_headline_names_tool_path_first_line_and_size(store):
    c = Conv()
    c.user("go")
    a, t = c.call("read_file", {"path": "src/engine.py"}, result='{\n  "content": "\\"\\"\\"Hermes context engine\\"\\"\\"\\nimport os"\n}')
    c.call("terminal", {"command": "pytest -q hermes_plugin"}, result="\n\n===== 5 passed =====\nmore\n" * 40)
    c.call("search_files", {"query": "stub_uid", "limit": 5}, result="src/a.py:1: stub_uid\n")
    ids = register(store, c)
    assert headlines.leaf_headline(store, ids[2]).startswith('read_file src/engine.py: "')
    assert "Hermes context engine" in headlines.leaf_headline(store, ids[2])
    term = headlines.leaf_headline(store, ids[4])
    assert term.startswith("terminal pytest -q hermes_plugin: ===== 5 passed =====") and "k chars" in term and "lines" in term
    assert headlines.leaf_headline(store, ids[6]).startswith("search_files stub_uid: src/a.py:1")
    assert headlines.leaf_headline(store, ids[1]) == "assistant: calls read_file src/engine.py"
    assert headlines.leaf_headline(store, ids[0]) == "user: go"


def test_headline_of_inner_nodes_and_parallel_calls(store):
    c = Conv()
    c.user("go")
    a = c.assistant("", tool_calls=[
        {"id": "p1", "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"path": "a.py"})}},
        {"id": "p2", "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"path": "b.py"})}}])
    c.add("tool", "alpha\n", tool_call_id="p1")
    c.add("tool", "beta\n", tool_call_id="p2")
    ids = register(store, c)
    assert headlines.leaf_headline(store, ids[2]).startswith("read_file a.py: alpha")
    assert headlines.leaf_headline(store, ids[3]).startswith("read_file b.py: beta")
    [res] = apply_ops(store, S, parse_ops("FLD %s..%s the stub text" % (block_id.encode(ids[1]), block_id.encode(ids[3]))))
    assert headlines.leaf_headline(store, res.new_block) == "the stub text"
    listed = headlines.list_headlines(store, ids[1:4])  # the call row is covered by its results
    assert [b for b, _ in listed] == [ids[2], ids[3]]


# ------------------------------------------------------------------------------------------------ emergency folds

def test_emergency_folds_become_fold_nodes_per_turn_with_sources_and_edges(store):
    c = big_session()
    ids = register(store, c)
    calls = []
    out = run(store, c, emergency.Summaries(fake_summariser(calls), budget=30))
    assert out.plan is not None and out.plan.new_nodes >= 3
    nodes = [mb.stub_block(S, r["message_uid"]) for r in out.plan.rows if mb.is_stub_row(S, r)]
    texts = [store.render_block(n) for n in nodes]
    assert all(store.info(n)["kind"] == "fold" for n in nodes), texts
    assert all("SUMMARY of" in t for t in texts)
    assert any("Tool results folded here: read_file src/mod_0_0.py" in t and "use LOD" in t for t in texts)
    ops = [o for o in store.op_log(S) if o["author"] == "emergency_compress"]
    assert ops and all(o["code"] == "FLD" and o["result"] == "applied" for o in ops)
    for n in nodes:  # fold edges to the sources
        assert store.targets(n, "fold")
    # one section per turn: the sources of one fold never cross a real user message
    for n in nodes:
        users = [b for b in store.targets(n, "fold") if is_real(c.rows[ids.index(b)])]
        assert len(users) <= 1
    # the task is background of every call, never folded
    assert all(ctx and "TASK: refactor" in ctx[0] for ctx, _, _, _ in calls)
    assert c.rows[0]["message_uid"] in {r["message_uid"] for r in out.plan.rows}
    assert tokens(out.plan.rows) < tokens(c.rows) * 0.9
    assert cp.tool_pairs_ok(out.plan.rows)


def test_long_summary_text_is_kept_whole_and_a_too_long_one_falls_back_to_the_headline_stub(store):
    """Ticket 1140: the stub limit of the parser (1500 characters) is for the model only; a ladder fold keeps the whole
    summary text. A text not shorter than its sources becomes the headline stub instead."""
    c = big_session(size=3000)
    register(store, c)
    long_text = "LONG SUMMARY " + "d" * 2500

    def summariser(context, replace, focus, timeout=None):
        return long_text if sum(len(t) for t in replace) > len(long_text) + 100 else "x" * 10 ** 6

    out = run(store, c, emergency.Summaries(summariser, budget=30))
    assert out.plan is not None
    nodes = [mb.stub_block(S, r["message_uid"]) for r in out.plan.rows if mb.is_stub_row(S, r)]
    texts = [store.content(n) for n in nodes]
    assert all(store.info(n)["kind"] == "fold" for n in nodes)
    assert any(t.startswith(long_text) and len(t) > 1500 for t in texts), [t[:40] for t in texts]
    assert all("x" * 1000 not in t for t in texts)  # never a text as long as its sources


def test_failing_summariser_gives_headline_stubs_and_still_shrinks_more_than_5_percent(store):
    c = big_session()
    register(store, c)

    def boom(context, replace, focus, timeout=None):
        raise RuntimeError("model unavailable")

    summaries = emergency.Summaries(boom, budget=30)
    out = run(store, c, summaries)
    assert out.plan is not None
    stubs = [r["content"] for r in out.plan.rows if mb.is_stub_row(S, r)]
    assert stubs and all("no summary; contents:" in s for s in stubs)
    assert any("read_file src/mod_0_0.py" in s and "docstring" in s for s in stubs)  # tool, path, first line
    assert all(store.info(mb.stub_block(S, r["message_uid"]))["kind"] == "fold" for r in out.plan.rows if mb.is_stub_row(S, r))
    assert tokens(out.plan.rows) < tokens(c.rows) * 0.95
    assert len(out.plan.rows) < len(c.rows)
    assert summaries.stats["failed"] >= 1 and summaries.stats["headline_stubs"] >= 3


def test_without_a_summariser_or_budget_the_ladder_uses_headline_stubs(store):
    for summaries in (None, emergency.Summaries(fake_summariser(), budget=0), emergency.Summaries(None, budget=60)):
        c = big_session()
        s2 = Store()
        by_uid = mb.register_messages(s2, "x" + str(id(c)), c.rows)
        out = cp.compress_rows(s2, "x" + str(id(c)), c.rows, config=CFG, is_real_user=lambda m: real_user(m),
                               estimate=tokens, must_shrink=True, target_tokens=tokens(c.rows) // 3, summaries=summaries)
        assert out.plan is not None and tokens(out.plan.rows) < tokens(c.rows) * 0.95
        assert any("no summary; contents:" in r["content"] for r in out.plan.rows), summaries


def test_a_summary_that_is_not_shorter_falls_back_to_the_headline_stub(store):
    c = big_session(turns=2)
    register(store, c)
    out = run(store, c, emergency.Summaries(lambda ctx, rep, f: "long " * 5000, budget=30))
    assert out.plan is not None
    assert any("no summary; contents:" in r["content"] for r in out.plan.rows)
    assert tokens(out.plan.rows) < tokens(c.rows) * 0.95


def test_slow_summariser_is_given_up_at_the_budget_and_the_fold_still_happens(store):
    c = big_session(turns=2)
    register(store, c)
    release = threading.Event()

    def slow(context, replace, focus, timeout=None):
        release.wait(20)
        return "late summary"

    summaries = emergency.Summaries(slow, budget=3.2)  # just above MIN_CALL_SECONDS
    t0 = time.monotonic()
    out = run(store, c, summaries)
    waited = time.monotonic() - t0
    release.set()
    assert waited < 6, waited
    assert out.plan is not None and tokens(out.plan.rows) < tokens(c.rows) * 0.95
    assert summaries.stats["timed_out"] >= 1
    assert any("no summary; contents:" in r["content"] for r in out.plan.rows)


def test_big_sections_are_chunked_and_one_call_never_exceeds_the_chunk_size(store):
    c = Conv()
    c.user("TASK")
    c.user("one long turn")
    for i in range(12):
        c.call("read_file", {"path": "f%d.py" % i}, result="line\n" * 700)  # 3.5k chars each
    for i in range(3):
        c.user("recent %d" % i)
    c.user("current")
    register(store, c)
    calls = []
    out = run(store, c, emergency.Summaries(fake_summariser(calls), budget=30, chunk_chars=10000, parallel=2))
    assert out.plan is not None
    assert len(calls) >= 4  # 42k characters in pieces of at most 10k
    assert all(sum(len(t) for t in rep) <= 10000 + 2000 for _, rep, _, _ in calls)
    assert all(rep for _, rep, _, _ in calls)


def test_an_oversized_single_block_is_clipped_for_the_call_but_folded_whole(store):
    c = Conv()
    c.user("TASK")
    c.user("big read")
    c.call("read_file", {"path": "huge.txt"}, result="word " * 20000)  # 100k chars
    for i in range(3):
        c.user("recent %d" % i)
    c.call("terminal", {"command": "ls"}, result="ok")  # protected pair
    c.user("current")
    ids = register(store, c)
    calls = []
    out = run(store, c, emergency.Summaries(fake_summariser(calls), budget=30, chunk_chars=8000))
    assert out.plan is not None and calls
    assert all(len(t) <= 8000 for _, rep, _, _ in calls for t in rep)
    assert any("characters omitted" in t for _, rep, _, _ in calls for t in rep)
    assert store.info(ids[3])["state"] == "folded"


def test_the_first_user_message_is_kept_by_the_emergency_ladder_unless_switched_off(store):
    c = big_session(turns=2)
    c.rows[0]["content"] = "TASK: " + "describe everything the user wants " * 30
    register(store, c)
    out = run(store, c, emergency.Summaries(fake_summariser(), budget=30))
    assert c.rows[0]["message_uid"] in {r["message_uid"] for r in out.plan.rows}
    cfg = EngineConfig(emergency_keep_task=False)
    s2 = Store()
    c2 = big_session(turns=2)
    c2.rows[0]["content"] = c.rows[0]["content"]
    mb.register_messages(s2, "other", c2.rows)
    out2 = cp.compress_rows(s2, "other", c2.rows, config=cfg, is_real_user=lambda m: real_user(m), estimate=tokens,
                            must_shrink=True, target_tokens=tokens(c2.rows) // 3,
                            summaries=emergency.Summaries(fake_summariser(), budget=30))
    assert c2.rows[0]["message_uid"] not in {r["message_uid"] for r in out2.plan.rows}


def test_group_fold_of_old_folds_is_a_headline_list_when_no_summary_text_is_available(store):
    c = big_session()
    register(store, c)
    first = run(store, c, emergency.Summaries(fake_summariser(), budget=30))
    rows = first.plan.rows
    second = cp.compress_rows(store, S, rows, config=CFG, is_real_user=is_real, estimate=tokens, must_shrink=True,
                              target_tokens=1, summaries=emergency.Summaries(
                                  lambda c_, r, f: (_ for _ in ()).throw(RuntimeError("down")), budget=30))
    assert second.plan is not None and len(second.plan.rows) < len(rows)
    group = [r["content"] for r in second.plan.rows if "group fold" in r["content"]]
    assert group and "contents: B-" in group[0]


def test_fold_for_request_waits_at_most_the_loop_budget_for_summary_text(store):
    c = big_session(turns=3)
    register(store, c)
    release = threading.Event()

    def slow(context, replace, focus, timeout=None):
        release.wait(20)
        return "late"

    cfg = EngineConfig()
    t0 = time.monotonic()
    made = cp.fold_for_request(store, S, c.rows, config=cfg, is_real_user=is_real, estimate=tokens, line_tokens=10,
                               target_tokens=10, summaries=emergency.Summaries(slow, budget=3.3))
    waited = time.monotonic() - t0
    release.set()
    assert made >= 1 and waited < 7, waited
    nodes = [n.text for n in store.render(S) if n.kind == "fold"]
    assert nodes and all("no summary; contents:" in t for t in nodes)  # headline stubs at once, request goes on
    made2_summaries = emergency.Summaries(fake_summariser(), budget=30)
    c2 = big_session(turns=3)
    mb.register_messages(store, "s2", c2.rows)
    made2 = cp.fold_for_request(store, "s2", c2.rows, config=cfg, is_real_user=lambda m: real_user(m), estimate=tokens,
                                line_tokens=10, target_tokens=10, summaries=made2_summaries)
    assert made2 >= 1 and any(n.kind == "fold" for n in store.render("s2"))


# ------------------------------------------------------------------------------------------------ DRP and re-read hint

def _no_trace(store, res, fld, words):
    """The result names the dropped ID only; no text or headline of the dropped blocks, nowhere in the next context."""
    assert res.status == "applied" and res.reason.startswith("dropped %s" % block_id.encode(fld.new_block))
    assert "findable with SRC" in res.reason
    texts = " ".join(r.text for r in store.render(S))
    for word in words:
        assert word not in res.reason and word not in texts, word
    assert block_id.encode(fld.new_block) not in texts  # no placeholder for the dropped block
    assert store.fill_chars(S) == sum(len(r.text) for r in store.render(S))
    assert word not in store.op_log(S)[-1]["reason"]


def _docs_session(store):
    c = Conv()
    c.user("go")
    c.call("read_file", {"path": "README.md"}, result="# Lynx Blocks\nintro\n")
    c.call("read_file", {"path": "NOTES.md"}, result="# Notes\nx\n")
    c.user("please forget it")
    ids = register(store, c)
    [fld] = apply_ops(store, S, parse_ops("FLD %s..%s read the docs" % (block_id.encode(ids[1]), block_id.encode(ids[4]))))
    return ids, fld


WORDS = ("NOTES.md", "README.md", "Lynx Blocks", "read the docs", "was a stub", "hid:")


def test_drp_of_a_stub_leaves_no_trace_in_result_or_context(store):
    ids, fld = _docs_session(store)
    [res] = apply_ops(store, S, parse_ops("DRP %s" % block_id.encode(fld.new_block)))
    _no_trace(store, res, fld, WORDS)


def test_drp_with_u_leaves_no_trace_in_result_or_context(store):
    ids, fld = _docs_session(store)
    [res] = apply_ops(store, S, parse_ops("DRP %s u=%s" % (block_id.encode(fld.new_block), block_id.encode(ids[5]))),
                      is_real_user={ids[5]})
    _no_trace(store, res, fld, WORDS)


def test_drp_of_leaves_names_only_the_ids(store):
    c = Conv()
    c.user("go")
    c.call("terminal", {"command": "ls"}, result="a-secret-listing\n")
    ids = register(store, c)
    [res] = apply_ops(store, S, parse_ops("DRP %s,%s" % (block_id.encode(ids[1]), block_id.encode(ids[2]))))
    assert res.status == "applied" and "dropped" in res.reason and "a-secret-listing" not in res.reason
    assert "a-secret-listing" not in " ".join(r.text for r in store.render(S))


def test_reread_hint_names_the_file_and_the_stub_only_for_folded_reads(store):
    c = Conv()
    c.user("go")
    c.call("read_file", {"path": "src/engine.py"}, result="engine source\n" * 50)
    c.call("write_file", {"path": "src/engine.py"}, result="ok")
    ids = register(store, c)
    assert headlines.reread_hint(store, S, "read_file", {"path": "src/engine.py"}) == ""  # still in the context
    [fld] = apply_ops(store, S, parse_ops("FLD %s..%s read engine" % (block_id.encode(ids[1]), block_id.encode(ids[2]))))
    hint = headlines.reread_hint(store, S, "read_file", json.dumps({"path": "src/engine.py"}))
    stub = block_id.encode(fld.new_block)
    assert "src/engine.py" in hint and stub in hint and "LOD %s" % stub in hint and "do not re-read" in hint
    assert headlines.reread_hint(store, S, "read_file", {"path": "other.py"}) == ""
    assert headlines.reread_hint(store, S, "terminal", {"command": "src/engine.py"}) == ""
    assert headlines.reread_hint(store, S, "write_file", {"path": "src/engine.py"}) == ""
    # after the stub is folded again the hint names the newest node
    [grp] = apply_ops(store, S, parse_ops("FLD %s,%s group" % (block_id.encode(ids[0]), stub)))
    assert block_id.encode(grp.new_block) in headlines.reread_hint(store, S, "read_file", {"path": "src/engine.py"})


def test_headline_stub_is_smaller_than_its_sources_and_lists_ids_that_load_one_child(store):
    c = Conv()
    c.user("go")
    for i in range(30):
        c.call("read_file", {"path": "p%d.py" % i}, result="body\n" * 300)
    ids = register(store, c)
    run_ids = ids[1:]
    chars = sum(len(store.render_block(b)) for b in run_ids)
    stub = emergency.headline_stub(store, run_ids, chars)
    assert len(stub) <= emergency.STUB_MAX and "and " in stub and "more" in stub  # not all of the 30 fit
    assert block_id.encode(ids[2]) in stub and "read_file p0.py" in stub
    assert emergency.headline_stub(store, run_ids[:1], 100) is None  # tiny source: no stub that is not smaller
