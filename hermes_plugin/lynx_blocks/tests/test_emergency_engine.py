# @file_purpose Engine and hook level tests of ticket 1024 (need Hermes): compress() and select_context emergency folds as summaries with usage rows and fallback, settings of the emergency section, re-read hint in transform_tool_result, LOD advice in tool description and notice
# @keywords test_emergency_engine emergency summaries compress select_context _emergency_summaries usage source sum emergency settings time_budget loop_budget chunk_tokens keep_task transform_tool_result reread hint do not re-read LOD notice
import json
import types

import pytest

pytest.importorskip("agent.context_engine")

import block_id
import message_blocks as mb
import notices
from context_ops_tool import TOOL_SCHEMA, EngineConfig
from conv_helpers import Conv
from engine import LynxBlocksEngine
from hooks import LynxHooks
from settings import DEFAULTS
from tree_store import Store

SID = "20261208_000000_em"


def session(turns=4, pairs=3, size=1500):
    c = Conv()
    c.user("TASK: refactor the engine in src/engine.py")
    for t in range(turns):
        c.user("turn %d: look at things" % t)
        for p in range(pairs):
            c.call("read_file", {"path": "src/mod_%d_%d.py" % (t, p)}, result='"""doc %d %d"""\n' % (t, p) + "x = 1\n" * (size // 6))
        c.assistant("turn %d done" % t)
    for i in range(3):
        c.user("recent %d" % i)
        c.assistant("ok %d" % i)
    c.user("current question")
    return c


def make_engine(window=20000, summariser=None, **kw):
    eng = LynxBlocksEngine(config=EngineConfig(**kw), summariser=summariser)
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", window)
    return eng


def start(eng, conv):
    eng.select_context(conv.request(), conversation_messages=conv.rows)


def test_compress_ladder_writes_summary_nodes_and_sum_usage_rows():
    calls = []

    def summariser(context, replace, focus, timeout=None):
        calls.append((context, replace, timeout))
        return "SUMMARY: decisions about the engine, files src/mod_*.py"

    c = session()
    eng = make_engine(summariser=summariser, emergency_in_loop=False)
    start(eng, c)
    out = eng.compress(c.rows, bypass_cooldown=True)  # provider-proven overflow: shrink whatever it takes
    stubs = [r for r in out if mb.is_stub_row(SID, r)]
    assert stubs and all("SUMMARY: decisions" in r["content"] for r in stubs)
    assert calls and all(t and t <= 90 for _, _, t in calls)  # the timeout is what is left of the budget (<= 90 s)
    ops = [o for o in eng.store().op_log(SID) if o["author"] == "emergency_compress"]
    assert ops and {o["code"] for o in ops} == {"SUM"}
    assert out[0]["content"].startswith("TASK: refactor")  # the task stays


def test_compress_without_a_model_or_with_summaries_off_gives_headline_stubs():
    c = session()
    eng = make_engine(emergency_in_loop=False)  # no summariser, no ctx.llm
    start(eng, c)
    out = eng.compress(c.rows, bypass_cooldown=True)
    stubs = [r["content"] for r in out if mb.is_stub_row(SID, r)]
    assert stubs and all("no summary; contents:" in s and "read_file src/mod_" in s for s in stubs)

    c2 = session()
    eng2 = make_engine(summariser=lambda *a, **k: "never used", emergency_summaries=False, emergency_in_loop=False)
    eng2.session_id = "other"
    start(eng2, c2)
    out2 = eng2.compress(c2.rows, bypass_cooldown=True)
    assert all("no summary; contents:" in r["content"] for r in out2 if mb.is_stub_row("other", r))


def test_summary_calls_of_an_llm_summariser_are_logged_as_sum_usage(monkeypatch):
    seen = []

    class Llm:
        def complete(self, messages, **kw):
            seen.append(kw)
            return types.SimpleNamespace(text="summary of the turn: files and results",
                                         usage=types.SimpleNamespace(input_tokens=1234, cache_read_tokens=0, cache_write_tokens=0))

    c = session()
    eng = LynxBlocksEngine(config=EngineConfig(emergency_in_loop=False), llm=Llm())
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", 20000)
    start(eng, c)
    out = eng.compress(c.rows, bypass_cooldown=True)
    assert any("summary of the turn" in r["content"] for r in out)
    rows = eng.store().conn.execute("SELECT prompt_tokens, source FROM usage WHERE session = ?", (SID,)).fetchall()
    assert rows and all(r["source"] == "sum" and r["prompt_tokens"] == 1234 for r in rows)
    assert all(kw["purpose"] == "lynx_blocks.sum" and kw["timeout"] <= 90 for kw in seen)


def test_in_loop_fold_uses_the_loop_budget_and_never_raises():
    c = session(turns=3)
    eng = make_engine(window=3000, emergency_loop_budget=0)  # no waiting: headline stubs at once
    out = eng.select_context(c.request(), conversation_messages=c.rows)
    assert out is not None
    text = "\n".join(m["content"] for m in out if isinstance(m.get("content"), str))
    assert "no summary; contents:" in text and "read_file src/mod_0_0.py" in text
    eng2 = make_engine(window=3000, summariser=lambda c_, r, f, timeout=None: "SUMMARY in the loop")
    eng2.session_id = "loop2"
    c2 = session(turns=3)
    out2 = eng2.select_context(c2.request(), conversation_messages=c2.rows)
    assert any("SUMMARY in the loop" in str(m["content"]) for m in out2)


def test_emergency_settings_file_env_and_defaults(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("emergency:\n  summaries: false\n  time_budget: 12\n  loop_budget: 0\n  chunk_tokens: 5000\n"
                   "  parallel: 2\n  keep_task: false\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(cfg))
    c = EngineConfig.from_env()
    assert (c.emergency_summaries, c.emergency_budget, c.emergency_loop_budget, c.emergency_chunk_tokens,
            c.emergency_parallel, c.emergency_keep_task) == (False, 12.0, 0.0, 5000, 2, False)
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_LOOP_BUDGET", "7")
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_SUMMARIES", "yes")
    c = EngineConfig.from_env()
    assert c.emergency_loop_budget == 7.0 and c.emergency_summaries is True
    assert DEFAULTS["emergency"] == {"summaries": True, "time_budget": 90.0, "loop_budget": 30.0, "chunk_tokens": 30000,
                                     "parallel": 3, "keep_task": True}
    cfg.write_text("emergency:\n  parallel: 0\n  time_budget: -1\n", encoding="utf-8")
    monkeypatch.delenv("LYNX_BLOCKS_EMERGENCY_LOOP_BUDGET")
    c = EngineConfig.from_env()
    assert (c.emergency_parallel, c.emergency_budget) == (3, 90.0)  # invalid values are ignored


def test_chunk_size_is_capped_at_forty_percent_of_the_window():
    eng = make_engine(window=10000, emergency_chunk_tokens=30000)
    assert eng._emergency_summaries(10).chunk_chars == 4000 * 4
    eng = make_engine(window=1000000, emergency_chunk_tokens=30000)
    assert eng._emergency_summaries(10).chunk_chars == 30000 * 4
    # Hermes' own limit caps the budget (80 %)
    s = eng._emergency_summaries(90, hermes_limit=50)
    assert s.remaining() <= 40.0


def test_transform_tool_result_adds_the_reread_hint_for_a_folded_file_read():
    c = session(turns=1, pairs=2)
    eng = make_engine()
    start(eng, c)
    store = eng.store()
    by_uid = mb.register_messages(store, SID, c.rows)
    ids = [by_uid[r["message_uid"]] for r in c.rows]
    from tree_ops import apply_ops
    from ops_parser import parse_ops
    [fld] = apply_ops(store, SID, parse_ops("FLD %s..%s read the modules" % (block_id.encode(ids[2]), block_id.encode(ids[5]))))
    assert fld.status == "applied", fld.reason
    hooks = LynxHooks(EngineConfig())
    args = {"path": "src/mod_0_0.py"}
    out = hooks.transform_tool_result(tool_name="read_file", result="file content", session_id=SID, args=args)
    stub = block_id.encode(fld.new_block)
    assert out.startswith("file content\n\n[lynx_blocks] src/mod_0_0.py was read before") and "LOD %s" % stub in out
    assert "do not re-read" in out
    assert hooks.transform_tool_result(tool_name="read_file", result="x", session_id=SID, args={"path": "new.py"}) is None
    assert hooks.transform_tool_result(tool_name="terminal", result="x", session_id=SID, args={"command": "src/mod_0_0.py"}) is None


def test_tool_description_and_notice_say_use_lod_not_the_file():
    assert "use LOD, do not re-read" in TOOL_SCHEMA["description"]
    assert "use LOD, do not re-read" in notices.SYNTAX_REMINDER
    assert "summaries" in notices.EMERGENCY_WARNING and "headlines" in notices.EMERGENCY_WARNING
