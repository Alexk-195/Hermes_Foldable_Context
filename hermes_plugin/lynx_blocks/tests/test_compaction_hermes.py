# @file_purpose End-to-end tests of the compaction paths against the real Hermes AIAgent (dev worktree): engine preflight commit, overflow recovery, gateway hygiene, compression.enabled false, built-in ContextCompressor never used, rendering unchanged after a durable commit
# @keywords test_compaction_hermes AIAgent run_conversation engine_preflight overflow compression_exhausted gateway hygiene _make_bound_runner compaction_disabled ContextCompressor guard plugins context_engine lynx_blocks durable commit rendering unchanged
import asyncio
import json
import os
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("agent.context_engine")
pytest.importorskip("persistence_assembly")

import message_blocks as mb
from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_read import conversation
from tests.fixtures.storage_seed import seed_messages, seed_session

PLUGIN_DIR = Path(__file__).resolve().parents[1]
SID = "s-compaction"
WINDOW = 64000  # Hermes refuses windows below 64K; the engine's emergency line is scaled down through its environment settings
LINE = int(WINDOW * 0.20)  # 12,800 tokens: above Hermes' fixed overhead (system prompt) so the host's own checks stay quiet
TARGET = int(WINDOW * 0.10)


# ------------------------------------------------------------------------------------------------ environment

def write_config(home, compression=None, window=None):
    cfg = ["context:", "  engine: lynx_blocks", "compression:", "  enabled: true", "  checkpoint_required: false",
           "  in_place: true", "  micro_compact: false", "  prepare_ahead: false", "  idle_compact_after_seconds: 0",
           "  codex_responses_native: false", "  max_attempts: 3", "  model_thresholds: {}"]
    for key, value in (compression or {}).items():
        cfg = [line for line in cfg if not line.startswith("  %s:" % key)] + ["  %s: %s" % (key, value)]
    (home / "config.yaml").write_text("\n".join(cfg) + "\n", encoding="utf-8")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throw-away HERMES_HOME with the plugin linked in and the compaction config of ticket 1010; never the real ones."""
    h = tmp_path / "hermes_home"
    (h / "plugins").mkdir(parents=True)
    (h / "plugins" / "lynx_blocks").symlink_to(PLUGIN_DIR)
    monkeypatch.setenv("HERMES_HOME", str(h))
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_FRACTION", "0.20")
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_TARGET", "0.10")
    write_config(h)
    return h


@pytest.fixture(autouse=True)
def fixed_tools_and_client():
    """No real tool schemas (compaction refreshes them, which would add thousands of tokens to the host's estimates) and no
    real OpenAI client; held for the whole test."""
    with patch("tools.schemas.get_tool_definitions", return_value=[]), \
            patch("tools.schemas.check_toolset_requirements", return_value={}), \
            patch("agent.process_bootstrap.OpenAI"):
        yield


@pytest.fixture
def builtin_calls(monkeypatch):
    """The built-in ContextCompressor must never be built or asked while context.engine is lynx_blocks."""
    from agent import context_compressor as cc

    calls = []
    for name in ("__init__", "compress", "should_compress", "should_compress_preflight", "prune_tool_results_only"):
        if hasattr(cc.ContextCompressor, name):
            def spy(self, *a, _name=name, **k):
                calls.append(_name)
                raise AssertionError("built-in ContextCompressor.%s used" % _name)
            monkeypatch.setattr(cc.ContextCompressor, name, spy)
    yield calls
    assert calls == [], "the built-in ContextCompressor was used: %s" % calls


@pytest.fixture
def store(home):
    handle = open_persistence(profile_scope(home=home), eager=True)
    seed_session(handle, SID, "cli", model="test/model")
    yield handle
    handle.close()


def seed_history(store, session=SID, pairs=8, size=400, last_reply=0):
    """A conversation in the session: a task, tool pairs, a reply, three more exchanges. Returns the replay messages."""
    rows = [{"role": "user", "content": "the task " + "x" * 200}]
    for i in range(pairs):
        cid = "call_%d" % i
        rows.append({"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {
            "name": "web_search", "arguments": json.dumps({"q": i})}}]})
        rows.append({"role": "tool", "tool_call_id": cid, "content": "result %d " % i + "y" * size})
    rows.append({"role": "assistant", "content": "done"})
    for i in range(3):
        rows += [{"role": "user", "content": "more %d" % i},
                 {"role": "assistant", "content": "ok %d" % i + ("r" * last_reply if i == 2 else "")}]
    seed_messages(store, session, *rows)
    return conversation(store, session)


def make_agent(store, session=SID, window=WINDOW):
    """A real AIAgent on the session; the engine is chosen by context.engine from the config (the real plugin loader)."""
    from run_agent import AIAgent

    with patch("agent.model_metadata.get_model_context_length", return_value=window):
        agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1", model="test/model",
                        quiet_mode=True, skip_context_files=True, skip_memory=True, skip_background_review=True,
                        session_db=store, persistence=store, session_id=session)
    agent._use_prompt_caching = False
    agent.save_trajectories = False
    return agent


def reply(text="fine", tokens=500):
    msg = SimpleNamespace(content=text, tool_calls=None, reasoning_content=None, reasoning=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")], model="test/model",
                           usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=5, total_tokens=tokens + 5))


def overflow_error():
    """A provider refusal without a stated limit, so Hermes keeps the window and compresses."""
    err = Exception("context_length_exceeded: the request is too large for the context window")
    err.status_code = 400
    return err


def provider(agent, *responses):
    """Scripted provider: each call takes the next item (an exception is raised); requests are recorded."""
    seen, queue = [], list(responses)

    def create(**kw):
        seen.append(kw)
        item = queue.pop(0) if queue else reply()
        if isinstance(item, Exception):
            raise item
        return item

    agent.client = MagicMock()
    agent.client.chat.completions.create.side_effect = create
    return seen


def spy_compress(agent):
    """Record every ``_compress_context`` call (its trigger) and let it run."""
    calls, original = [], agent._compress_context

    def spy(messages, *a, **k):
        calls.append(k.get("trigger"))
        return original(messages, *a, **k)

    agent._compress_context = spy
    return calls


def blocks_of(engine, rows):
    return mb.register_messages(engine.store(), engine.session_id, rows)


def stub_rows(rows, session=SID):
    return [r for r in rows if mb.is_stub_row(session, r)]


def folded(engine, rows, a, b, text="tool results of the first part"):
    import block_id
    ids = blocks_of(engine, rows)
    order = [ids[r["message_uid"]] for r in rows]
    out = engine.handle_tool_call("context_ops", {"ops": "FLD %s..%s %s" % (
        block_id.encode(order[a]), block_id.encode(order[b]), text)}, messages=rows)
    assert "1 applied, 0 rejected" in out, out
    return out


def request_of(engine, rows):
    """What the engine renders into a request for these stored rows (system prompt excluded: Hermes rebuilds it)."""
    api = [{"role": "system", "content": "SYS"}] + [
        {k: v for k, v in r.items() if k not in ("message_uid", "_db_persisted", "timestamp", "_compaction_tail")}
        for r in rows]
    return mb.build_request(engine.store(), engine.session_id, api, rows)[1:]


# ------------------------------------------------------------------------------------------------ selection

def test_the_configured_engine_is_ours_and_the_builtin_is_never_built(home, store, builtin_calls):
    agent = make_agent(store)
    eng = agent.context_compressor
    assert eng.name == "lynx_blocks" and type(eng).__name__ == "LynxBlocksEngine"
    from agent.context_compressor import ContextCompressor
    assert not isinstance(eng, ContextCompressor)
    assert eng.context_length == WINDOW and eng.threshold_tokens == LINE
    assert agent.compression_enabled is True and agent.compression_in_place is True
    assert eng.session_id == SID


# ------------------------------------------------------------------------------------------------ preflight commit

def test_preflight_commit_writes_the_stub_into_the_stored_rows_and_rendering_is_unchanged(home, store, builtin_calls):
    history = seed_history(store)
    agent = make_agent(store)
    eng = agent.context_compressor
    seen = provider(agent)
    calls = spy_compress(agent)
    folded(eng, history, 1, 6)  # a request-only fold the model made earlier
    assert eng.should_compress_preflight(history) is True
    eng._ticket = None
    before = request_of(eng, history)

    result = agent.run_conversation("a new question", conversation_history=history)

    assert result.get("failed") is not True and result["final_response"] == "fine"
    assert calls == ["engine_preflight"]  # exactly one commit, from the preflight, and nothing else
    stored = conversation(store, SID)
    stubs = stub_rows(stored)
    assert len(stubs) == 1 and stubs[0]["role"] == "user" and "= FLD" in stubs[0]["content"]
    assert len(stored) == len(history) - 5 + 2  # five rows replaced by one stub, plus the new user row and the answer
    # message_uid of every kept row is the original one (the committed rows are the same logical messages)
    old_uids = [r["message_uid"] for r in history]
    assert [r["message_uid"] for r in stored if not mb.is_stub_row(SID, r)][:len(history) - 6] == \
        [u for i, u in enumerate(old_uids) if not 1 <= i <= 6]
    # Hermes confirmed the commit through on_session_start(boundary_reason="compression")
    assert eng.store().last_commit(SID) > 0
    # our rendering of the same messages is unchanged by the commit (system prompt excluded)
    after = request_of(eng, stored)
    assert json.dumps(after[:len(before)], sort_keys=True) == json.dumps(before, sort_keys=True)
    # and the provider saw the stub, not the folded tool results
    sent = json.dumps(seen[0]["messages"])
    assert "tool results of the first part" in sent and "result 2 " not in sent and "result 3 " in sent
    # the next turn needs no commit
    assert eng.should_compress_preflight(conversation(store, SID)) is False
    assert eng.compression_count == 0  # Hermes warns "compressed N times" from this counter


def test_second_turn_does_not_commit_again(home, store, builtin_calls):
    history = seed_history(store)
    agent = make_agent(store)
    eng = agent.context_compressor
    provider(agent)
    calls = spy_compress(agent)
    folded(eng, history, 1, 6)
    agent.run_conversation("first", conversation_history=history)
    agent.run_conversation("second", conversation_history=conversation(store, SID))
    assert calls == ["engine_preflight"]


def test_a_folded_last_reply_costs_one_extra_commit_and_then_converges(home, store, builtin_calls):
    """The host puts the newest plain assistant reply back at each commit. The commit that folded it keeps a stale row of the
    folded block; one more commit (when the reply is no longer the newest) removes it, then the turns are quiet."""
    history = seed_history(store, last_reply=600)
    agent = make_agent(store)
    eng = agent.context_compressor
    provider(agent)
    calls = spy_compress(agent)
    ids = blocks_of(eng, history)
    import block_id
    reply_block = ids[history[-1]["message_uid"]]
    out = eng.handle_tool_call("context_ops", {"ops": "FLD %s %s" % (
        block_id.encode(reply_block), "the last answer, folded")}, messages=history)
    assert "1 applied" in out, out
    agent.run_conversation("q1", conversation_history=history)
    agent.run_conversation("q2", conversation_history=conversation(store, SID))
    agent.run_conversation("q3", conversation_history=conversation(store, SID))
    assert calls == ["engine_preflight", "engine_preflight"]
    stored = conversation(store, SID)
    assert len(stub_rows(stored)) == 1
    assert compaction_diff(eng, stored) is False


def compaction_diff(engine, rows):
    import compaction
    return compaction.pending_difference(engine.store(), engine.session_id, rows)[0]


# ------------------------------------------------------------------------------------------------ overflow

def test_overflow_goes_through_our_compress_and_never_ends_in_compression_exhausted(home, store, builtin_calls):
    history = seed_history(store, pairs=24, size=1500)
    agent = make_agent(store)
    eng = agent.context_compressor
    seen = provider(agent, overflow_error(), reply("after the fold"))
    calls = spy_compress(agent)
    assert eng.should_compress() is False  # the first request is built; the provider refuses it anyway

    result = agent.run_conversation("one more question", conversation_history=history)

    assert result.get("compression_exhausted") is not True and result.get("failed") is not True
    assert result["final_response"] == "after the fold"
    assert calls == ["overflow"]
    assert len(seen) == 2
    first, second = (len(json.dumps(s["messages"])) for s in seen)
    assert second < first * 0.8
    folds = [o for o in eng.store().op_log(SID) if o["author"] == "emergency_compress"]
    assert folds and all(o["code"] == "FLD" and o["result"] == "applied" for o in folds)
    stored = conversation(store, SID)
    assert stub_rows(stored)
    assert len(stored) < len(history)
    assert eng.store().last_commit(SID) > 0
    # no block was lost: every stored leaf row still maps to a block, folded ones are reachable from a stub
    assert all(eng.store().info(b) is not None for b in eng.store().frontier(SID))


def test_above_the_emergency_line_our_own_should_compress_drives_the_ladder(home, store, builtin_calls, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_IN_LOOP", "false")  # the Hermes path; the in-loop fold has test_tool_loop_hermes.py
    history = seed_history(store, pairs=24, size=3000)  # about 18,500 tokens, above the line of 12,800
    agent = make_agent(store)
    eng = agent.context_compressor
    provider(agent, reply("after the ladder"))
    calls = spy_compress(agent)

    result = agent.run_conversation("one more question", conversation_history=history)

    assert result["final_response"] == "after the ladder" and not result.get("compression_exhausted")
    assert calls and set(calls) <= {"turn_start_threshold", "pre_api", "engine_preflight"}
    assert [o for o in eng.store().op_log(SID) if o["author"] == "emergency_compress"]
    assert eng.own_tokens() <= LINE
    assert eng.should_compress() is False


def test_above_the_emergency_line_the_request_is_folded_before_it_is_built_without_a_compression_pass(
        home, store, builtin_calls):
    history = seed_history(store, pairs=24, size=3000)  # about 18,500 tokens, above the line of 12,800
    agent = make_agent(store)
    eng = agent.context_compressor
    sent = provider(agent, reply("after the folds"))
    calls = spy_compress(agent)

    result = agent.run_conversation("one more question", conversation_history=history)

    assert result["final_response"] == "after the folds" and not result.get("compression_exhausted")
    assert [o for o in eng.store().op_log(SID) if o["author"] == "emergency_compress"]
    assert eng.own_tokens() <= LINE and eng.should_compress() is False
    assert "pre_api" not in calls  # the fold ran in select_context, so Hermes' own pass found nothing to do
    assert len(str(sent[0]["messages"])) // 4 < LINE + 2000


def test_overflow_after_everything_was_committed_still_shrinks(home, store, builtin_calls):
    history = seed_history(store, pairs=24, size=1500)
    agent = make_agent(store)
    eng = agent.context_compressor
    provider(agent, reply("one"), overflow_error(), reply("two"))
    calls = spy_compress(agent)
    folded(eng, history, 1, 6)
    agent.run_conversation("first", conversation_history=history)  # commits the fold, no overflow
    result = agent.run_conversation("second", conversation_history=conversation(store, SID))
    assert result["final_response"] == "two" and not result.get("compression_exhausted")
    assert calls == ["engine_preflight", "overflow"]


def test_overflow_with_nothing_left_to_fold_is_the_only_exhausted_case(home, store, builtin_calls):
    """Everything is protected: the engine cannot shrink, Hermes ends the turn. That is the honest answer, not a bug."""
    rows = [{"role": "user", "content": "q1 " + "x" * 3000}, {"role": "user", "content": "q2 " + "x" * 3000},
            {"role": "user", "content": "q3 " + "x" * 3000}, {"role": "user", "content": "q4 " + "x" * 3000}]
    seed_messages(store, SID, *rows)
    agent = make_agent(store)
    provider(agent, overflow_error(), overflow_error(), overflow_error(), overflow_error())
    result = agent.run_conversation("q5", conversation_history=conversation(store, SID))
    assert result.get("failed") is True


# ------------------------------------------------------------------------------------------------ compression disabled

def test_compression_disabled_overflow_fails_the_turn_without_reset_and_without_compress(home, store, builtin_calls):
    write_config(home, {"enabled": "false"})
    history = seed_history(store)
    agent = make_agent(store)
    eng = agent.context_compressor
    assert agent.compression_enabled is False
    provider(agent, overflow_error(), reply())
    calls = spy_compress(agent)
    folded(eng, history, 1, 6)
    ops_before = len(eng.store().op_log(SID))
    stored_before = conversation(store, SID)

    result = agent.run_conversation("a question", conversation_history=history)

    assert result.get("failed") is True and result.get("compaction_disabled") is True
    assert not result.get("compression_exhausted")
    assert calls == []  # not even the durable commit
    assert [o for o in eng.store().op_log(SID)[ops_before:] if o["author"] == "emergency_compress"] == []
    assert [r["message_uid"] for r in conversation(store, SID)][:len(stored_before)] == [r["message_uid"] for r in stored_before]


# ------------------------------------------------------------------------------------------------ gateway hygiene

def hygiene_runner(monkeypatch, tmp_path, rows, cfg_text, window):
    """The gateway scaffolding of the Hermes tests, with the real AIAgent (real engine selection from the config) as the
    hygiene agent. The helper swaps ``sys.modules["run_agent"]`` for a stub; the real module goes back with ``AIAgent``
    replaced by a subclass that records the agents the gateway builds."""
    from tests.gateway.test_session_hygiene import _make_bound_runner

    import run_agent
    real_module, real_class, built = run_agent, run_agent.AIAgent, []
    triggers = []

    class HygieneAgent(real_class):
        def __init__(self, **kw):
            kw.setdefault("base_url", "https://openrouter.ai/api/v1")
            kw.update(skip_context_files=True)
            super().__init__(**kw)
            self._use_prompt_caching = False
            built.append(self)

        def _compress_context(self, messages, *a, **k):
            triggers.append(k.get("trigger"))
            return super()._compress_context(messages, *a, **k)

    db, runner, adapter, event = _make_bound_runner(monkeypatch, tmp_path, HygieneAgent, cfg_text, rows)
    monkeypatch.setitem(sys.modules, "run_agent", real_module)
    monkeypatch.setattr(real_module, "AIAgent", HygieneAgent)
    monkeypatch.setattr("agent.model_metadata.get_model_context_length", lambda *a, **k: window)
    return db, runner, event, built, triggers


def hygiene_cfg(limit=1000000):
    return ("context:\n  engine: lynx_blocks\ncompression:\n  enabled: true\n  checkpoint_required: false\n"
            "  in_place: true\n  hygiene_hard_message_limit: %d\n  hygiene_failure_cooldown_seconds: 300\n" % limit)


@pytest.mark.asyncio
async def test_gateway_hygiene_calls_our_compress_with_a_large_transcript(home, tmp_path, monkeypatch, builtin_calls):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "plugins").mkdir(exist_ok=True)
    if not (tmp_path / "plugins" / "lynx_blocks").exists():
        (tmp_path / "plugins" / "lynx_blocks").symlink_to(PLUGIN_DIR)
    sid = "sess-bound"
    rows = [{"role": "user", "content": "first task"}]
    for i in range(1200):
        rows.append({"role": "assistant", "content": "answer %d " % i + "z" * 120})
        rows.append({"role": "user", "content": "question %d " % i + "q" * 120})
    db, runner, event, built, triggers = hygiene_runner(monkeypatch, tmp_path, [], hygiene_cfg(), window=WINDOW)
    try:
        seed_messages(db, sid, *rows)
        runner.session_store.load_transcript.return_value = conversation(db, sid)

        assert await asyncio.wait_for(runner._handle_message(event), timeout=120) == "ok"
        assert built, "hygiene built no agent"
        assert triggers == ["gateway_hygiene"]
        hyg = built[0]
        assert hyg.context_compressor.name == "lynx_blocks"
        eng = hyg.context_compressor
        ops = eng.store().op_log(sid)
        assert [o for o in ops if o["author"] == "emergency_compress"], "hygiene did not reach our compress()"
        stored = conversation(db, sid)
        assert len(stored) < len(rows) * 0.9 and stub_rows(stored, sid)
        assert eng.store().last_commit(sid) > 0
        # the block map survived: every leaf still exists and the frontier is what the stored rows hold
        import compaction
        assert compaction.pending_difference(eng.store(), sid, stored)[0] is False
    finally:
        db.close()


@pytest.mark.asyncio
async def test_gateway_hygiene_message_count_valve_reaches_our_compress(home, tmp_path, monkeypatch, builtin_calls):
    """5,001 stored rows trip the hard message limit (5000, the default) although tokens are far below the window."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "plugins").mkdir(exist_ok=True)
    if not (tmp_path / "plugins" / "lynx_blocks").exists():
        (tmp_path / "plugins" / "lynx_blocks").symlink_to(PLUGIN_DIR)
    sid = "sess-bound"
    rows = [{"role": "user" if i % 2 == 0 else "assistant", "content": "m%d" % i} for i in range(5001)]
    db, runner, event, built, triggers = hygiene_runner(monkeypatch, tmp_path, [], hygiene_cfg(limit=5000), window=1000000)
    seen = []
    try:
        seed_messages(db, sid, *rows)
        runner.session_store.load_transcript.return_value = conversation(db, sid)
        original = runner._hmwa_hygiene_detached_attempt

        async def spy(*a, **k):
            seen.append(True)
            return await original(*a, **k)

        runner._hmwa_hygiene_detached_attempt = spy
        assert await asyncio.wait_for(runner._handle_message(event), timeout=300) == "ok"
        assert seen and built and built[0].context_compressor.name == "lynx_blocks"
        assert triggers == ["gateway_hygiene"]
        eng = built[0].context_compressor
        # our compress() ran on all 5,001 rows: every row is a block and the frontier holds them all
        assert len(eng.store().frontier(sid)) == 5001
        assert not [o for o in eng.store().op_log(sid) if o["code"] == "ERR"]
    finally:
        db.close()
