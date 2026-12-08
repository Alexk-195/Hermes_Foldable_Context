# @file_purpose Tests of ticket 1017 that import Hermes: notice through the real pre_llm_call collector and transform_tool_result hook, injection never changes sent bytes, engine re-arm and SUM through a fake ctx.llm, register(ctx) wiring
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


def test_notice_in_a_tool_loop_through_the_hermes_transform_hook(wired):
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 400)
    assert tool_result("small") == "small"
    out = tool_result("r" * 2000)  # 400 + 500 tokens: over the line
    assert out.startswith("r" * 2000 + "\n\n[SYSTEM NOTICE - context cleanup]")
    assert tool_result("more") == "more"


def test_injection_never_changes_bytes_already_sent(wired):
    """Hermes appends the notice to the newest tool result before it is persisted; the next request keeps the whole earlier
    request as its prefix, byte for byte (only the new result differs from what its own raw text would give)."""
    eng = make()
    host = Host(eng)
    fill(host)
    a = respond(eng, host, 400)  # request 1, below the line
    sent = json.dumps(a, sort_keys=True)
    # the model calls a tool; Hermes gets its result through the hook (notice appended), appends and persists the row
    call = host.conv.assistant("", tool_calls=[{"id": "cx", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}])
    raw = "fresh result " + "q" * 2000
    injected = tool_result(raw)
    assert injected != raw and injected.startswith(raw)
    host.conv.add("tool", injected, tool_call_id="cx")
    b = host.request()
    assert json.dumps(b[:len(a)], sort_keys=True) == sent  # the earlier request is an untouched prefix
    new = [m for m in b[len(a):]]
    assert any(raw in str(m.get("content")) and "context cleanup" in str(m.get("content")) for m in new)
    # later requests keep the notice bytes of that row: they render the same, whatever the fill does afterwards
    c = host.request()
    assert json.dumps(c, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert [m["content"] for m in c if "context cleanup" in str(m.get("content"))] == [m["content"] for m in b if "context cleanup" in str(m.get("content"))]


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
    eng = make()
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
    respond(eng, host, 900)
    again = turn_start("c")
    assert "context cleanup" in again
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
