# @file_purpose Pure tests of ticket 1017: cleanup notice once per crossing (turn start and tool loop, state in the database), notice text, echo stripping, SUM through a fake ctx.llm with failure and timeout paths
# @keywords test_notices LynxHooks pre_llm_call transform_tool_result check_notice observe candidates strip_echo LlmSummariser fake llm timeout failure rejects op usage source sum write lock once per crossing rearm
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

import block_id
import message_blocks
import notices
import tree_ops
from context_ops_tool import TOOL_DESCRIPTION, EngineConfig, run_context_ops
from hooks import LynxHooks
from ops_parser import parse_ops
from summariser import SUM_SYSTEM_PROMPT, LlmSummariser, build_messages
from tree_store import Leaf, Store

S = "sess-1017"
WINDOW = 1000  # tokens; cleanup line 50 % = 500 tokens = 2000 characters at 4 characters per token


def cfg(**kw):
    kw.setdefault("cleanup_fraction", 0.5)
    kw.setdefault("keep_users", 0)
    kw.setdefault("keep_pairs", 1)
    return EngineConfig(**kw)


def bid(n):
    return block_id.encode(n)


def fill_session(store, pairs=4, size=500):
    """Blocks 1-2: user messages (the newest is the current one), then ``pairs`` tool pairs of ``size`` characters (3, 4 = pair 0)."""
    leaves = [Leaf("user", "the task: build the thing", "u0"), Leaf("user", "now continue", "u1")]
    for i in range(pairs):
        leaves.append(Leaf("assistant", "[tool call read_file] {\"path\": \"f%d.py\"}" % i, "a%d" % i))
        leaves.append(Leaf("tool", ("contents of f%d.py\n" % i) + "x" * size, "t%d" % i, pair_uid="a%d" % i))
    store.register_leaves(S, leaves)


def usage(store, prompt_tokens, window=WINDOW):
    """What update_from_response writes after a request: the real prompt tokens for the current frontier."""
    store.log_usage(S, store.usage_count(S) + 1, prompt_tokens, 0, 0, store.fill_chars(S), window_tokens=window,
                    op_id=store.latest_op_id(S))


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def test_notice_at_turn_start_once_per_crossing(store):
    fill_session(store)
    hooks = LynxHooks(cfg())
    assert hooks.pre_llm_call(session_id=S, user_message="hi") is None  # no usage row yet: no window, no notice
    usage(store, 700)
    out = hooks.pre_llm_call(session_id=S, user_message="hi")
    assert out and "context cleanup" in out["context"] and "context_ops" in out["context"]
    assert hooks.pre_llm_call(session_id=S, user_message="again") is None  # still above: not repeated
    # the model folds the old pairs: the fill drops below the line and the engine observes it
    ids = [bid(n) for n in (3, 4, 5, 6, 7, 8)]
    results = tree_ops.apply_ops(store, S, parse_ops("FLD %s..%s done" % (ids[0], ids[-1])))
    assert results[0].status == "applied", results[0].reason
    assert notices.observe(store, S, cfg(), WINDOW)
    assert store.last_notice(S)["kind"] == "rearm"
    assert hooks.pre_llm_call(session_id=S, user_message="x") is None  # below the line
    # the context grows again past the line: the next crossing notifies again
    store.register_leaves(S, [Leaf("tool", "y" * 3000, "t9"), Leaf("user", "more", "u2")])
    again = hooks.pre_llm_call(session_id=S, user_message="x")
    assert again and "context cleanup" in again["context"]
    assert [r["kind"] for r in [store.last_notice(S)]] == ["notice"]
    assert store.conn.execute("SELECT COUNT(*) FROM notices WHERE kind='notice'").fetchone()[0] == 2


def test_state_comes_from_the_database_not_from_the_instance(store, lynx_blocks_db):
    fill_session(store)
    usage(store, 700)
    first, second = LynxHooks(cfg()), LynxHooks(cfg())  # two engine instances / processes
    assert first.pre_llm_call(session_id=S, user_message="a")
    assert second.pre_llm_call(session_id=S, user_message="a") is None
    assert LynxHooks(cfg()).transform_tool_result(tool_name="read_file", result="r", session_id=S) is None


def test_two_instances_racing_notify_once(store):
    fill_session(store)
    usage(store, 700)
    got = []
    hooks = [LynxHooks(cfg()) for _ in range(4)]
    barrier = threading.Barrier(4)

    def run(h):
        barrier.wait()
        got.append(h.pre_llm_call(session_id=S, user_message="a"))

    ts = [threading.Thread(target=run, args=(h,)) for h in hooks]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(1 for g in got if g) == 1


def test_tool_result_hook_no_longer_carries_the_notice(store):
    """Ticket 1070: the in-loop notice is a request-only message of select_context; the hook leaves results alone (and
    writes no notice row), also far above the cleanup line."""
    fill_session(store)
    usage(store, 400)
    hooks = LynxHooks(cfg())
    assert hooks.transform_tool_result(tool_name="read_file", result="x" * 20000, session_id=S) is None
    assert store.last_notice(S) is None
    assert hooks.transform_tool_result(tool_name="context_ops", result="x" * 9999, session_id=S) is None
    assert hooks.transform_tool_result(tool_name="read_file", result={"a": 1}, session_id=S) is None


def test_turn_start_notice_is_not_repeated_by_the_tool_result_hook(store):
    fill_session(store)
    usage(store, 700)
    hooks = LynxHooks(cfg(notice_step=0))  # without steps: one notice per crossing
    assert hooks.pre_llm_call(session_id=S, user_message="go")
    assert hooks.transform_tool_result(tool_name="read_file", result="r" * 5000, session_id=S) is None
    assert store.conn.execute("SELECT COUNT(*) FROM notices WHERE kind='notice'").fetchone()[0] == 1


def test_real_tokens_and_own_estimate_are_combined(store):
    fill_session(store, pairs=2, size=100)
    config = cfg()
    usage(store, 321)
    assert notices.fill_tokens(store, S, config) == (321, "real")  # frontier unchanged since the request
    assert notices.fill_tokens(store, S, config, extra_chars=400) == (421, "real")  # plus what was added since
    tree_ops.apply_ops(store, S, parse_ops("FLD %s..%s f" % (bid(3), bid(4))))
    tokens, source = notices.fill_tokens(store, S, config)
    overhead = 321 - store.conn.execute("SELECT rendered_size FROM usage").fetchone()[0] // 4
    assert source == "own" and tokens == store.fill_chars(S) // 4 + overhead  # a fold since: own size + measured overhead
    assert notices.fill_tokens(store, "empty-session", config) == (None, None)
    config8 = cfg(chars_per_token=8)
    assert notices.fill_tokens(store, S, config8)[0] == store.fill_chars(S) // 8 + (321 - store.conn.execute("SELECT rendered_size FROM usage").fetchone()[0] // 8)


def test_cleanup_fraction_zero_switches_notices_off(store):
    fill_session(store)
    usage(store, 900)
    assert LynxHooks(cfg(cleanup_fraction=0)).pre_llm_call(session_id=S, user_message="a") is None


def test_notice_lists_largest_foldable_blocks_and_leaves_protected_ones_out(store):
    fill_session(store, pairs=4, size=500)
    store.register_leaves(S, [Leaf("tool", "huge result\n" + "z" * 4000, "t-big", pair_uid="a3")])
    usage(store, 900)
    text = LynxHooks(cfg(keep_users=0, keep_pairs=1)).pre_llm_call(session_id=S, user_message="a")["context"]
    assert "about 90% full" in text and "cleanup line is 50%" in text
    assert "Largest foldable blocks" in text
    assert "FLD <ids>" in text and "SUM r=<ids>" in text and "LOD" in text and "DRP" in text
    assert "DRP is a normal way to remove what is no longer needed" in text
    assert "FLD keeps a stub; DRP does not" in text
    assert "never write block IDs" in TOOL_DESCRIPTION or "Do not write block IDs" in text
    listed = [l for l in text.splitlines() if l.startswith("- B-")]
    assert listed
    sizes = [float(l.split()[2].rstrip("k")) * (1000 if "k chars" in l else 1) for l in listed]
    assert sizes == sorted(sizes, reverse=True)  # largest first
    # the newest user message and the newest tool pair (a3 with its results) are protected: not listed
    protected = {bid(2), bid(9), bid(10), bid(11)}  # u1, and a3 with its two results
    assert not any(l.split()[1].split("..")[0].split(",")[0] in protected for l in listed), listed
    assert any("read_file f0.py: contents of f0.py" in l for l in listed)  # headline: tool, path, first line (ticket 1024)
    assert all(len(l) < 200 for l in listed)


def test_notice_does_not_equate_protected_blocks_with_no_candidates(store):
    fill_session(store, pairs=0)
    text = notices.build_notice(store, S, cfg(keep_users=1, keep_pairs=0), 900, WINDOW)
    assert "No foldable blocks are listed right now" in text
    assert "Some blocks may become foldable later" in text
    assert "everything left is protected" not in text


def test_strip_echo_only_at_the_start():
    a, b = bid(5), bid(77)
    assert message_blocks.strip_echo("[%s] hello" % a) == "hello"
    assert message_blocks.strip_echo("[%s] [%s]\nhello" % (a, b)) == "hello"
    assert message_blocks.strip_echo("[B-ZZZZ] not a valid id") == "not a valid id"  # invented ID: an echo too (ticket 1023)
    assert message_blocks.strip_echo("see [%s] here" % a) == "see [%s] here" % a  # not at the start
    assert message_blocks.strip_echo("no tag") == "no tag" and message_blocks.strip_echo(None) is None


def test_echo_is_stripped_from_leaf_text_and_rendering_but_not_from_user_text():
    a = bid(9)
    msg = {"role": "assistant", "content": "[%s] I did it" % a, "message_uid": "u"}
    assert message_blocks.leaf_text(msg) == "I did it"
    assert message_blocks.leaf_text({"role": "user", "content": "[%s] quoted" % a}) == "[%s] quoted" % a
    r = message_blocks.render_leaf(msg, 3)
    assert r["content"] == "[%s] I did it" % bid(3)
    parts = message_blocks.render_leaf({"role": "assistant", "content": [{"type": "text", "text": "[%s] hi" % a}]}, 3)
    assert [p["text"] for p in parts["content"]] == ["[%s]" % bid(3), "hi"]
    anth = message_blocks.render_leaf({"role": "assistant", "content": "x", "anthropic_content_blocks": [
        {"type": "thinking", "thinking": "t"}, {"type": "text", "text": "[%s] hi" % a}]}, 3)
    assert anth["anthropic_content_blocks"][1]["text"] == "[%s] hi" % bid(3)


def test_tool_description_tells_the_model_not_to_write_ids():
    assert "never write block IDs at the start of your own replies" in TOOL_DESCRIPTION


# ------------------------------------------------------------------------------------------------ SUM through ctx.llm

class FakeLlm:
    """Stands in for ``ctx.llm``: records the calls, answers like ``PluginLlm.complete``."""

    def __init__(self, text="Summary: kept decision D1 and file a.py.", delay=0, error=None):
        self.text, self.delay, self.error, self.calls = text, delay, error, []

    def complete(self, messages, **kw):
        self.calls.append((messages, kw))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text, provider="p", model=kw.get("model") or "main-model", usage=SimpleNamespace(
            input_tokens=321, output_tokens=12, total_tokens=333, cache_read_tokens=100, cache_write_tokens=7))


def sum_setup(store):
    fill_session(store, pairs=3, size=600)
    reg = {}

    def live():
        return []
    return reg


def call_sum(store, summariser, ops="SUM r=%s..%s keep paths" % (bid(3), bid(6)), config=None):
    config = config or cfg()
    msgs = []  # run_context_ops registers the live messages; the leaves are in the store already, so none are passed
    return run_context_ops(store, S, {"ops": ops}, msgs, config=config, is_real_user_msg=lambda m: False,
                           summariser=summariser, context_length=WINDOW)


def make_summariser(llm, store, **kw):
    rows = []

    def on_usage(result, chars):
        store.log_usage(S, store.usage_count(S) + 1, result.usage.input_tokens, result.usage.cache_read_tokens,
                        result.usage.cache_write_tokens, chars, op_id=store.latest_op_id(S), source="sum")
        rows.append(chars)
    return LlmSummariser(llm, on_usage=on_usage, **kw), rows


def test_sum_calls_ctx_llm_with_the_prompt_and_logs_a_usage_row(store):
    fill_session(store, pairs=3, size=600)
    llm = FakeLlm()
    summariser, rows = make_summariser(llm, store, model="cheap/model", timeout=5, max_tokens=700)
    out = call_sum(store, summariser)
    assert "line 1 SUM applied" in out, out
    (messages, kw), = llm.calls
    assert messages[0] == {"role": "system", "content": SUM_SYSTEM_PROMPT}
    for must in ("decisions", "file paths", "error messages", "open points", "Invent nothing"):
        assert must in SUM_SYSTEM_PROMPT
    body = messages[1]["content"]
    assert "contents of f0.py" in body and "contents of f1.py" in body and "[%s]" % bid(3) in body  # sources with their IDs
    assert "Focus requested by the agent: keep paths" in body
    assert kw["model"] == "cheap/model" and kw["timeout"] == 5 and kw["max_tokens"] == 700 and kw["purpose"] == "lynx_blocks.sum"
    node = store.render(S)
    assert any(n.kind == "summary" and "Summary: kept decision D1" in n.text and "[sources:" in n.text for n in node)
    row = store.conn.execute("SELECT * FROM usage WHERE source='sum'").fetchone()
    assert row["prompt_tokens"] == 321 and row["cache_read_tokens"] == 100 and row["cache_write_tokens"] == 7
    assert store.last_usage(S) is None  # the SUM call is not a request of the agent: it never feeds the fill level


def test_sum_without_model_override_passes_no_model(store):
    fill_session(store, pairs=3, size=600)
    llm = FakeLlm()
    summariser, _ = make_summariser(llm, store)
    call_sum(store, summariser)
    assert "model" not in llm.calls[0][1] and "provider" not in llm.calls[0][1]  # main model by default


def test_sum_with_background_blocks_marks_them_read_only(store):
    fill_session(store, pairs=3, size=600)
    llm = FakeLlm()
    summariser, _ = make_summariser(llm, store)
    out = call_sum(store, summariser, "SUM c=%s r=%s..%s focus" % (bid(1), bid(3), bid(6)))
    assert "SUM applied" in out
    body = llm.calls[0][0][1]["content"]
    assert body.index("Background blocks") < body.index("the task: build the thing") < body.index("Blocks to summarise")


@pytest.mark.parametrize("error", [RuntimeError("provider down"), PermissionError("not allowed to override the model")])
def test_sum_failure_rejects_the_op_and_changes_nothing(store, error):
    fill_session(store, pairs=3, size=600)
    before = [n.block_id for n in store.render(S)]
    summariser, rows = make_summariser(FakeLlm(error=error), store)
    out = call_sum(store, summariser)
    assert "line 1 SUM rejected: summariser failed: %s" % type(error).__name__ in out and str(error) in out
    assert [n.block_id for n in store.render(S)] == before and not rows
    assert not any(n.kind == "summary" for n in store.render(S))
    assert store.op_log(S)[-1]["result"] == "rejected"


def test_sum_timeout_rejects_the_op(store):
    fill_session(store, pairs=3, size=600)
    before = [n.block_id for n in store.render(S)]
    summariser, _ = make_summariser(FakeLlm(delay=3), store, timeout=0.2)
    started = time.monotonic()
    out = call_sum(store, summariser)
    assert time.monotonic() - started < 2.5  # did not wait for the hung call
    assert "SUM rejected: summariser failed: TimeoutError: no answer within 0.2 seconds" in out
    assert [n.block_id for n in store.render(S)] == before


def test_sum_empty_answer_and_missing_llm_reject(store):
    fill_session(store, pairs=3, size=600)
    summariser, _ = make_summariser(FakeLlm(text="  "), store)
    assert "SUM rejected: summariser failed: NoTextError: the model returned no text" in call_sum(store, summariser)
    nollm = LlmSummariser(lambda: None, timeout=1)
    assert "no ctx.llm available" in call_sum(store, nollm) and "plugins.enabled" in call_sum(store, nollm)


def test_sum_longer_than_its_sources_is_rejected(store):
    fill_session(store, pairs=3, size=100)
    summariser, _ = make_summariser(FakeLlm(text="w" * 5000), store)
    assert "is not shorter than its sources" in call_sum(store, summariser, "SUM r=%s..%s" % (bid(3), bid(6)))


def test_sum_runs_outside_the_database_write_lock(store, lynx_blocks_db):
    fill_session(store, pairs=3, size=600)
    seen = {}

    class Probe(FakeLlm):
        def complete(self, messages, **kw):
            other = sqlite3.connect(str(lynx_blocks_db), timeout=1, isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")  # would fail after 1 s if the summariser ran inside a write transaction
                other.execute("COMMIT")
                seen["free"] = True
            finally:
                other.close()
            return super().complete(messages, **kw)
    summariser, _ = make_summariser(Probe(), store, timeout=10)
    assert "SUM applied" in call_sum(store, summariser) and seen.get("free")


def test_build_messages_without_background_or_focus():
    msgs = build_messages([], ["[B-1] one", "[B-2] two"], "")
    assert "Background" not in msgs[1]["content"] and "Focus" not in msgs[1]["content"]
    assert msgs[1]["content"].index("[B-1] one") < msgs[1]["content"].index("[B-2] two")


def test_own_estimate_after_a_fold_keeps_the_system_prompt_in_the_overhead(store):
    """rendered_size of a usage row includes the system prompt; the overhead must still be measured against the frontier alone
    (manual check 1017: the own size came out ~7k tokens too low and re-armed the notice while the context was still full)."""
    fill_session(store, pairs=4, size=500)
    before = store.fill_chars(S)
    store.log_usage(S, 1, 9000, 0, 0, before + 40000, window_tokens=WINDOW, op_id=store.latest_op_id(S))  # 40k chars of system prompt
    tree_ops.apply_ops(store, S, parse_ops("FLD %s..%s f" % (bid(3), bid(8))))
    tokens, source = notices.fill_tokens(store, S, cfg())
    assert source == "own" and abs(tokens - (9000 - (before - store.fill_chars(S)) // 4)) <= 1
    assert tokens > 5000  # not the ~1k of the bare frontier


# ---------------------------------------------------------------------------------------------- steps (ticket 1022)

def test_notice_levels_follow_the_steps_above_the_line():
    assert [notices.notice_level(f, 500, 100) for f in (0, 499, 500, 599, 600, 799, 800)] == [0, 0, 1, 1, 2, 3, 4]
    assert notices.notice_level(5000, 500, 0) == 1  # no steps: a single notice per crossing
    assert notices.notice_level(None, 500, 100) == 0


def test_notice_repeats_once_per_step_with_more_urgent_wording(store):
    fill_session(store)
    hooks = LynxHooks(cfg(notice_step=0.1))  # line 500 tokens, step 100 tokens
    usage(store, 450)
    assert hooks.pre_llm_call(session_id=S, user_message="x") is None
    texts = []
    for tokens in (520, 560, 610, 640, 700, 705, 905):  # levels 1, 1, 2, 2, 3, 3, 5
        usage(store, tokens)
        out = hooks.pre_llm_call(session_id=S, user_message="x")
        texts.append(out["context"] if out else None)
    given = [t for t in texts if t]
    assert [t is not None for t in texts] == [True, False, True, False, True, False, True]
    rows = store.conn.execute("SELECT kind, step FROM notices ORDER BY id").fetchall()
    assert [(r["kind"], r["step"]) for r in rows] == [("notice", 1), ("notice", 2), ("notice", 3), ("notice", 5)]
    assert "reminder" not in given[0] and "REMINDER" not in given[0]
    assert "reminder 1" in given[1] and "REMINDER" in given[1]
    assert "reminder 2" in given[2] and "URGENT" in given[2]
    assert "URGENT" in given[3]
    for text in given:
        assert "Largest foldable blocks" in text
    assert "folds the oldest blocks itself" in given[1] and "folds the oldest blocks itself" not in given[0]
    # a later step lists the largest blocks of the moment
    assert given[0] != given[3]


def test_notice_steps_come_from_the_database_and_are_given_once_across_instances(store):
    fill_session(store)
    usage(store, 700)  # level 3
    a, b = LynxHooks(cfg()), LynxHooks(cfg())
    assert a.pre_llm_call(session_id=S, user_message="x") and b.pre_llm_call(session_id=S, user_message="x") is None
    usage(store, 800)  # level 4
    assert b.pre_llm_call(session_id=S, user_message="x") and a.pre_llm_call(session_id=S, user_message="x") is None


def test_observe_lowers_the_step_and_a_step_is_given_again_only_after_it_was_left(store):
    fill_session(store)
    hooks = LynxHooks(cfg(notice_step=0.1))
    usage(store, 700)  # level 3
    assert hooks.pre_llm_call(session_id=S, user_message="x")
    usage(store, 560)  # level 1 after some folding: observed, the step is lowered, not fully re-armed
    assert notices.observe(store, S, cfg(notice_step=0.1), WINDOW)
    last = store.last_notice(S)
    assert (last["kind"], last["step"]) == ("rearm", 1)
    assert notices.observe(store, S, cfg(notice_step=0.1), WINDOW) is False
    usage(store, 590)
    assert hooks.pre_llm_call(session_id=S, user_message="x") is None  # still level 1
    usage(store, 640)  # level 2: the next step notifies
    assert hooks.pre_llm_call(session_id=S, user_message="x")
    usage(store, 400)  # below the line: fully re-armed
    assert notices.observe(store, S, cfg(notice_step=0.1), WINDOW)
    assert store.last_notice(S)["step"] == 0


def test_notice_step_zero_gives_one_notice_per_crossing(store):
    fill_session(store)
    hooks = LynxHooks(cfg(notice_step=0))
    usage(store, 520)
    assert hooks.pre_llm_call(session_id=S, user_message="x")
    usage(store, 900)
    assert hooks.pre_llm_call(session_id=S, user_message="x") is None


def test_older_notice_rows_without_a_step_count_as_level_one(store):
    fill_session(store)
    store.add_notice(S, "notice", "tool_loop", 520, 500, WINDOW)  # a row written before ticket 1022: no step
    hooks = LynxHooks(cfg(notice_step=0.1))
    usage(store, 540)
    assert hooks.pre_llm_call(session_id=S, user_message="x") is None
    usage(store, 620)
    assert hooks.pre_llm_call(session_id=S, user_message="x")


def test_syntax_reminder_mentions_partial_lod():
    assert "B-x:<from>-<to>" in notices.SYNTAX_REMINDER  # ticket 1020


def test_request_only_notice_size_is_left_out_of_fill_and_overhead(store):
    """Ticket 1070: the usage row remembers the characters of the notice that request carried; they are not frontier."""
    fill_session(store)
    chars = store.fill_chars(S)
    store.log_usage(S, 1, 1000, 0, 0, chars, window_tokens=WINDOW, op_id=store.latest_op_id(S), notice_chars=400)
    usage_row = store.last_usage(S)
    assert notices.overhead_tokens(store, S, usage_row, 4) == 1000 - 100 - chars // 4
    assert notices.fill_tokens(store, S, cfg()) == (900, "real")
    store.log_usage(S, 2, 1000, 0, 0, chars, window_tokens=WINDOW, op_id=store.latest_op_id(S))
    assert notices.fill_tokens(store, S, cfg()) == (1000, "real")


def test_standing_notice_needs_a_notice_row_the_line_and_no_applied_main_op(store):
    fill_session(store)
    usage(store, 700)
    assert notices.standing_notice(store, S, cfg()) is None  # nothing was given yet: only check_notice starts a crossing
    assert notices.check_notice(store, S, cfg(), "tool_loop")
    assert "Operator request: context cleanup" in notices.standing_notice(store, S, cfg())
    assert "Operator request: context cleanup" in notices.standing_notice(store, S, cfg())  # again and again
    usage(store, 300)
    assert notices.standing_notice(store, S, cfg()) is None  # below the line
    usage(store, 700)
    store.conn.execute("INSERT INTO ops (session, code, raw, author, result, reason, created_at) "
                       "VALUES (?, 'FLD', 'x', 'main_llm', 'applied', '', 9999999999)", (S,))
    assert notices.standing_notice(store, S, cfg()) is None  # the model tidied up


def test_notice_is_an_operator_request_with_example_from_listed_ids(store):
    """Ticket 1080: plain operator wording, no bracket header, an example op with a listed block ID span, direct-call hint."""
    fill_session(store, pairs=4)
    text = notices.build_notice(store, S, cfg(keep_users=1, keep_pairs=0), 900, WINDOW)
    assert text.startswith(notices.NOTICE_PREFIX + ".") and "[CONTEXT ENGINE NOTICE" not in text
    first_id = text.split("Largest foldable blocks (ID, size, first line):\n- ")[1].split()[0]
    assert 'Example call: context_ops with ops = "FLD %s ' % first_id in text
    assert "call it by name, not through tool_search or tool_call" in text
    for level, marker in ((2, "reminder 1"), (3, "reminder 2")):
        assert marker in notices.build_notice(store, S, cfg(keep_users=1, keep_pairs=0), 900, WINDOW, level)

