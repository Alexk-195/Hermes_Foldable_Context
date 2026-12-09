# @file_purpose Tests of ticket 1017 that import Hermes: notice through the real pre_llm_call collector, in-loop notice as request-only last message of select_context (ticket 1070), engine re-arm and SUM through a fake ctx.llm, register(ctx) wiring
# @keywords test_notices_hermes _collect_pre_llm_call_context _apply_transform_tool_result_hook CallIds sent bytes cache prefix engine SUM fake ctx.llm get_plugin_context_engine llm_handle register ctx collector update_from_response rearm
import json
import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("agent.context_engine")

import block_id
from agent.turn_context import _collect_pre_llm_call_context
from context_ops_tool import EngineConfig
from conv_helpers import Conv
from engine import LynxBlocksEngine
from hooks import LynxHooks
from test_engine import SID, Host, ids_in
import notices as notices_mod
from test_notices import FakeLlm
from tools.calls import _apply_transform_tool_result_hook
from tools.context import CallIds

WINDOW = 1000


def make(**kw):
    llm = kw.pop("llm", None)
    kw.setdefault("cleanup_fraction", 0.5)
    kw.setdefault("keep_users", 0)
    kw.setdefault("keep_pairs", 1)
    kw.setdefault("emergency_in_loop", False)  # these tests are about notices and cache bytes; the fold has its own tests
    eng = LynxBlocksEngine(config=EngineConfig(**dict({"id_style": "prefix"}, **kw)), llm=llm)
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", WINDOW)
    return eng


def fill(host, pairs=4, size=500):
    c = host.conv
    c.user("the task")
    c.user("now continue")
    for i in range(pairs):
        c.call(result=("tool result %d\n" % i) + "y" * size)


def respond(eng, host, prompt_tokens):
    """One model response: select_context ran (host.request), then Hermes reports the usage."""
    req = host.request()
    eng.update_from_response({"prompt_tokens": prompt_tokens, "completion_tokens": 5, "total_tokens": prompt_tokens + 5})
    return req


@pytest.fixture
def wired(monkeypatch):
    """Hermes' hook entry points dispatch to our callbacks (what the plugin manager does after register(ctx))."""
    hooks = LynxHooks(EngineConfig(cleanup_fraction=0.5, keep_users=0, keep_pairs=1))
    table = {"pre_llm_call": hooks.pre_llm_call, "transform_tool_result": hooks.transform_tool_result}
    import hermes_cli.lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "has_hook", lambda name: name in table)
    monkeypatch.setattr(lifecycle, "invoke_hook", lambda name, **kw: [table[name](**kw)] if name in table else [])
    return hooks


def turn_start(user_message):
    agent = SimpleNamespace(session_id=SID, model="test/model", platform="cli", _persist_disabled=False)
    return _collect_pre_llm_call_context(agent, effective_task_id="t", turn_id="turn", original_user_message=user_message,
                                         messages=[], conversation_history=[])


def tool_result(text, name="read_file"):
    return _apply_transform_tool_result_hook(name, {}, text, 1, CallIds(session_id=SID, tool_call_id="c1"))


def test_notice_at_turn_start_through_the_hermes_collector_once(wired):
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)  # 70 % of the window, line at 50 %
    first = turn_start("next question")
    assert "context cleanup" in first and "Largest foldable blocks" in first and "context_ops" in first
    assert turn_start("next question") == ""  # once per crossing


def loop_step(host, raw, call_id="cx"):
    """One tool round: the model calls a tool, Hermes runs the result through transform_tool_result and appends the row."""
    host.conv.assistant("", tool_calls=[{"id": call_id, "type": "function", "function": {"name": "read_file", "arguments": "{}"}}])
    host.conv.add("tool", tool_result(raw), tool_call_id=call_id)


def test_notice_in_a_tool_loop_is_a_request_only_message_after_the_last_tool_result(wired):
    """Ticket 1070: last message of the request, role user, marked as from the context engine; no tool content carries it."""
    eng = make()
    host = Host(eng)
    fill(host)
    a = respond(eng, host, 400)  # below the line
    assert tool_result("small") == "small"
    sent = json.dumps(a, sort_keys=True)
    raw = "fresh result " + "q" * 2000
    loop_step(host, raw)
    assert host.conv.rows[-1]["content"] == raw  # the hook did not touch the result
    b = host.request()
    assert b[-1]["role"] == "user" and b[-2]["role"] == "tool" and raw in b[-2]["content"] and "Operator request" not in b[-2]["content"]
    assert b[-1]["content"].startswith("Operator request: context cleanup")
    assert "Example call: context_ops" in b[-1]["content"] and "context_ops" in b[-1]["content"] and "Largest foldable blocks" in b[-1]["content"]
    assert all("Operator request" not in str(m.get("content")) for m in b[:-1])
    assert json.dumps(b[:len(a)], sort_keys=True) == sent  # cache prefix: the earlier request is untouched
    assert eng.store().last_notice(SID)["place"] == "tool_loop"


def test_loop_notice_is_never_stored_nor_registered_and_the_rest_renders_identically(wired):
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    loop_step(host, "fresh " + "q" * 2000)
    with_notice = host.request()
    blocks_before = eng.store().conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]  # the new rows are leaves now
    assert "Operator request: context cleanup" in with_notice[-1]["content"]
    # nothing was registered for the notice; the stored rows do not contain it
    assert eng.store().conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == blocks_before
    assert all("Operator request" not in str(r.get("content")) for r in host.conv.rows)
    assert all("Operator request: context cleanup" not in n.text for n in eng.store().render(SID))
    # the same crossing is not written twice; the standing notice is shown again, the rest is the same bytes
    again = host.request()
    assert eng.store().conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == blocks_before
    assert eng.store().conn.execute("SELECT COUNT(*) FROM notices WHERE kind='notice'").fetchone()[0] == 1
    assert json.dumps(again[:-1], sort_keys=True) == json.dumps(with_notice[:-1], sort_keys=True)
    assert again[-1]["content"].startswith("Operator request: context cleanup")
    again = again[:-1]
    # a durable commit keeps the notice out of the stored list as well
    out = host.tool("FLD %s..%s done" % tuple(ids_in(again)[2:4]))
    assert "applied" in out
    assert all("Operator request" not in str(r.get("content")) for r in host.conv.rows)


def test_loop_notice_repeats_per_step_and_not_at_the_start_of_a_turn(wired):
    eng = make(notice_step=0.1)
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    loop_step(host, "a" * 2000, "c1")  # 400 + 500: level 1
    first = host.request()[-1]["content"]
    assert "reminder" not in first
    eng.update_from_response({"prompt_tokens": 1000, "completion_tokens": 5, "total_tokens": 1005})
    loop_step(host, "b" * 2000, "c2")  # 1000 + 500: a higher step (line 500, step 100)
    second = host.request()[-1]
    assert second["role"] == "user" and "reminder 1" in second["content"] and "REMINDER" in second["content"]
    # a request that ends in a user message (turn start) gets no loop notice from select_context
    host.conv.assistant("ok")
    host.conv.user("next question")
    assert all("Operator request: context cleanup" not in str(m.get("content")) for m in host.request())


def test_turn_start_notice_extends_only_the_current_user_message(wired):
    """pre_llm_call text is returned to Hermes, which appends it to the user message of this turn (api_content sidecar);
    the hook itself touches no stored row and no earlier message."""
    eng = make()
    host = Host(eng)
    fill(host)
    before = respond(eng, host, 800)
    n_rows = len(host.conv.rows)
    text = turn_start("go on")
    assert text and len(host.conv.rows) == n_rows
    host.conv.user("go on\n\n" + text)  # what Hermes stores: the user row with its context
    after = host.request()
    assert json.dumps(after[:len(before)], sort_keys=True) == json.dumps(before, sort_keys=True)


def test_engine_rearms_after_a_fold_and_notifies_the_next_crossing(wired):
    wired.config.notice_step = 0  # one notice per crossing for the hook (turn start) and the engine (in the loop) alike
    eng = make(notice_step=0)
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)
    assert "context cleanup" in turn_start("a")
    ids = ids_in(host.request())
    out = host.tool("FLD %s..%s done with the reads" % (ids[2], ids[5]))
    assert "1 applied" in out
    assert eng.store().last_notice(SID)["kind"] == "rearm"  # handle_tool_call observed the own size below the line
    assert turn_start("b") == ""
    for i in range(3):
        host.conv.call(result=("big %d\n" % i) + "z" * 800)
    req = respond(eng, host, 900)
    assert req[-1]["role"] == "user" and "context cleanup" in req[-1]["content"]  # given in the loop (request ends in tool rows)
    assert turn_start("c") == ""  # this crossing is notified already
    assert eng.store().conn.execute("SELECT COUNT(*) FROM notices WHERE kind='notice'").fetchone()[0] == 2


def test_update_from_response_rearms_on_real_tokens_and_logs_window(wired):
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)
    assert turn_start("a")
    respond(eng, host, 300)  # the provider reports a small prompt: below the line
    assert eng.store().last_notice(SID)["kind"] == "rearm"
    row = eng.store().last_usage(SID)
    assert row["window_tokens"] == WINDOW and row["source"] == "main" and row["op_id"] == eng.store().latest_op_id(SID)


def test_sum_through_the_engine_uses_ctx_llm_and_logs_usage():
    llm = FakeLlm()
    eng = make(llm=llm)
    host = Host(eng)
    fill(host)
    ids = ids_in(host.request())
    out = host.tool("SUM r=%s..%s keep file names" % (ids[2], ids[5]))
    assert "line 1 SUM applied" in out, out
    assert llm.calls and "tool result 0" in llm.calls[0][0][1]["content"] and "keep file names" in llm.calls[0][0][1]["content"]
    assert any("Summary: kept decision D1" in str(m["content"]) for m in host.request())
    rows = eng.store().conn.execute("SELECT * FROM usage WHERE source='sum'").fetchall()
    assert len(rows) == 1 and rows[0]["prompt_tokens"] == 321 and rows[0]["op_id"] is not None


def test_sum_failure_through_the_engine_rejects(monkeypatch):
    eng = make(llm=FakeLlm(error=RuntimeError("boom")))
    host = Host(eng)
    fill(host)
    ids = ids_in(host.request())
    before = ids_in(host.request())
    out = host.tool("SUM r=%s..%s x" % (ids[2], ids[5]))
    assert "SUM rejected: summariser failed: RuntimeError: boom" in out
    assert ids_in(host.request())[:len(before)] == before  # only the context_ops call and its result were added


def test_engine_loaded_by_the_context_engine_loader_finds_ctx_llm_through_the_plugin_system(monkeypatch):
    llm = FakeLlm()
    registered = SimpleNamespace(llm=llm, name="lynx_blocks")  # the instance the general plugin system registered
    import hermes_cli.plugins as plugins
    monkeypatch.setattr(plugins, "get_plugin_context_engine", lambda: registered)
    eng = make()  # as loaded by the context-engine loader: no llm of its own
    assert eng.llm is None and eng.llm_handle() is llm
    assert eng.clone_for_agent().llm_handle() is llm
    monkeypatch.setattr(plugins, "get_plugin_context_engine", lambda: None)
    assert eng.llm_handle() is None
    host = Host(eng)
    fill(host)
    ids = ids_in(host.request())
    out = host.tool("SUM r=%s..%s x" % (ids[2], ids[5]))
    assert "SUM rejected: summariser failed: RuntimeError: no ctx.llm available" in out and "plugins.enabled" in out


def test_register_wires_engine_llm_and_both_hooks():
    import importlib.util
    from pathlib import Path
    pkg = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("lynx_blocks_plugin_under_test", pkg / "__init__.py",
                                                  submodule_search_locations=[str(pkg)])
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    class Ctx:  # the real context of the general plugin system
        llm = object()

        def __init__(self):
            self.engine, self.hooks = None, {}

        def register_context_engine(self, e):
            self.engine = e

        def register_hook(self, name, cb, **kw):
            self.hooks[name] = cb

    ctx = Ctx()
    mod.register(ctx)
    assert ctx.engine.name == "lynx_blocks" and ctx.engine.llm is ctx.llm
    assert set(ctx.hooks) == {"pre_llm_call", "transform_tool_result", "transform_llm_output"}

    class Collector:  # the context-engine loader's collector: no llm, register_hook is a no-op
        engine = None

        def register_context_engine(self, e):
            self.engine = e

        def register_hook(self, *a, **k):
            pass

    col = Collector()
    mod.register(col)
    assert col.engine.llm is None


def test_standing_notice_repeats_on_every_request_until_an_op_is_applied_or_the_fill_drops(wired):
    """Ticket 1070 (coordinator): above the line and without an applied context_ops op since the crossing, every request
    ends with the notice; the prefix is byte-identical between requests; one notices row only."""
    wired.config.notice_step = 0
    eng = make(notice_step=0)
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    loop_step(host, "a" * 2000, "c1")
    r1 = respond(eng, host, 950)
    assert "Operator request: context cleanup" in r1[-1]["content"]
    r2 = host.request()
    r3 = host.request()
    for r in (r2, r3):
        assert r[-1]["role"] == "user" and "Operator request: context cleanup" in r[-1]["content"]
        assert json.dumps(r[:-1], sort_keys=True) == json.dumps(r1[:-1], sort_keys=True)  # only the trailing notice may differ
    assert eng.store().conn.execute("SELECT COUNT(*) FROM notices WHERE kind='notice'").fetchone()[0] == 1
    assert all("Operator request" not in str(r.get("content")) for r in host.conv.rows)
    # a rejected op does not count; an applied one ends the repetition
    host.tool("FLD B-ZZZZ nothing")
    assert "Operator request: context cleanup" in host.request()[-1]["content"]
    ids = ids_in(host.request()[:-1])
    assert "applied" in host.tool("FLD %s..%s done" % (ids[2], ids[3]))
    host.conv.call(result="next\n" + "n" * 100)
    assert "Operator request: context cleanup" not in str(host.request()[-1].get("content"))


def test_standing_notice_ends_when_the_fill_falls_below_the_line(wired):
    wired.config.notice_step = 0
    eng = make(notice_step=0)
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    loop_step(host, "a" * 2000, "c1")
    assert "Operator request: context cleanup" in respond(eng, host, 950)[-1]["content"]
    assert "Operator request: context cleanup" in host.request()[-1]["content"]
    eng.update_from_response({"prompt_tokens": 200, "completion_tokens": 5, "total_tokens": 205})  # provider: small prompt
    assert eng.store().last_notice(SID)["kind"] == "rearm"
    assert all("Operator request: context cleanup" not in str(m.get("content")) for m in host.request())


def test_notice_size_is_remembered_in_the_usage_row(wired):
    eng = make(notice_step=0)
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    loop_step(host, "a" * 2000, "c1")
    req = host.request()
    assert "Operator request: context cleanup" in req[-1]["content"]
    eng.update_from_response({"prompt_tokens": 900, "completion_tokens": 5, "total_tokens": 905})
    assert eng.store().last_usage(SID)["notice_chars"] == len(req[-1]["content"])


def test_system_prompt_block_is_short_stable_and_names_the_notice_wording():
    from engine import SYSTEM_PROMPT_BLOCK
    assert len(SYSTEM_PROMPT_BLOCK) <= 600
    assert make().system_prompt_block() == SYSTEM_PROMPT_BLOCK
    assert notices_mod.NOTICE_PREFIX in SYSTEM_PROMPT_BLOCK
    for word in ("context_ops", "read_file", "tool_search", "tool_call", "FLD", "LOD", "DRP", "SUM"):
        assert word in SYSTEM_PROMPT_BLOCK
