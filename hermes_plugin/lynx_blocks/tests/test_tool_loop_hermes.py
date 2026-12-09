# @file_purpose Ticket 1022 end to end against the real Hermes AIAgent: a scripted long single turn (many tool calls, nobody calls context_ops) grows past the cleanup and emergency lines; notices per step, emergency folds inside the loop, fill back below the target; and the Hermes attempt cap that was the root cause
# @keywords test_tool_loop_hermes tool loop emergency fold select_context fold_for_request notice step reminder compression max_attempts compression_attempts post_tool pre_api scripted provider run_conversation 1022
import json
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("agent.context_engine")
pytest.importorskip("persistence_assembly")

import compaction
from tools.calls import _apply_transform_tool_result_hook
from tools.context import CallIds
from context_ops_tool import EngineConfig
from hooks import LynxHooks
from test_compaction_hermes import (SID, WINDOW, builtin_calls, fixed_tools_and_client, home, make_agent, reply,  # noqa: F401
                                    spy_compress, store)  # fixtures are used by name

LINE = int(WINDOW * 0.20)  # emergency line 12,800 tokens
TARGET = int(WINDOW * 0.10)  # 6,400
CLEANUP = int(WINDOW * 0.12)  # 7,680
STEP = int(WINDOW * 0.04)  # 2,560: levels at 7,680 / 10,240 / 12,800
TOOL_DEFS = [{"type": "function", "function": {"name": "web_search", "description": "x",
                                               "parameters": {"type": "object", "properties": {}}}}]
RESULT_CHARS = 2500  # about 625 tokens per tool pair


def tool_call_response(i, tokens):
    call = SimpleNamespace(id="call_%d" % i, type="function",
                           function=SimpleNamespace(name="web_search", arguments=json.dumps({"q": i})))
    msg = SimpleNamespace(content="", tool_calls=[call], reasoning_content=None, reasoning=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")], model="test/model",
                           usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=5, total_tokens=tokens + 5))


@pytest.fixture
def loop_env(home, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_CLEANUP_FRACTION", "0.12")
    monkeypatch.setenv("LYNX_BLOCKS_NOTICE_STEP", "0.04")
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_IN_LOOP", "true")
    hooks = LynxHooks(EngineConfig.from_env())
    table = {"pre_llm_call": hooks.pre_llm_call, "transform_tool_result": hooks.transform_tool_result}
    import hermes_cli.lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "has_hook", lambda name: name in table)
    monkeypatch.setattr(lifecycle, "invoke_hook", lambda name, **kw: [table[name](**kw)] if name in table else [])
    patcher = patch("tools.schemas.get_tool_definitions", return_value=TOOL_DEFS)
    patcher.start()
    yield home
    patcher.stop()


def run_long_turn(store, calls=45):
    """One user turn of ``calls`` tool calls whose results nobody folds. Returns (agent, result, requests) where requests is
    one dict per provider call: the rows sent (without the system prompt), the engine's own size when the request was
    built, the emergency ops written so far and the tokens the 'provider' reported."""
    agent = make_agent(store)
    eng = agent.context_compressor
    requests, notice_texts = [], []

    def create(**kw):
        n = len(requests) + 1
        sent = [m for m in kw["messages"] if m.get("role") != "system"]
        if sent[-1].get("role") == "user" and "Operator request: context cleanup" in str(sent[-1].get("content")):
            assert sent[-2].get("role") == "tool"  # ticket 1070: after the last tool result, never inside one
            notice_texts.append(sent[-1]["content"])
        tokens = len(json.dumps(kw["messages"], default=str)) // 4
        emergency = sum(1 for o in eng.store().op_log(SID) if o["author"] == "emergency_compress")
        requests.append({"sent": sent, "own": eng.own_tokens(), "emergency_ops": emergency, "tokens": tokens})
        return tool_call_response(n, tokens) if n <= calls else reply("all done", tokens)

    agent.client = MagicMock()
    agent.client.chat.completions.create.side_effect = create
    def dispatch(function_name, function_args, *a, session_id=None, tool_call_id=None, **k):
        """The real dispatcher minus the tool: the result goes through Hermes' transform_tool_result hook like any result."""
        out = "R%s " % uuid.uuid4().hex + "z" * RESULT_CHARS
        out = _apply_transform_tool_result_hook(function_name, function_args, out, 1,
                                                CallIds(session_id=session_id, tool_call_id=tool_call_id))
        assert "Operator request" not in out and len(out) == len("R" + uuid.uuid4().hex + " ") + RESULT_CHARS  # no notice in a result
        return out

    with patch("tools.calls.handle_function_call", side_effect=dispatch):
        result = agent.run_conversation("do the long task")
    result["notice_texts"] = notice_texts  # the notice messages at the end of requests, in order
    return agent, result, requests


def test_long_single_turn_notices_per_step_emergency_fold_in_the_loop_and_fill_back_below_the_target(
        loop_env, store, builtin_calls):
    agent = make_agent(store)
    agent._session_messages = None
    eng = agent.context_compressor
    assert (eng.emergency_line(), eng.config.notice_step) == (LINE, 0.04)
    del agent

    from run_agent import AIAgent
    triggers = []
    original = AIAgent._compress_context

    def counting(self, messages, *a, **k):
        triggers.append(k.get("trigger"))
        return original(self, messages, *a, **k)

    with patch.object(AIAgent, "_compress_context", counting):
        agent, result, requests = run_long_turn(store)
    eng = agent.context_compressor
    assert result["final_response"] == "all done" and result["completed"]
    assert len(requests) == 46

    # 1. the engine's own size never stays above the emergency line: every request was built at or below it
    owns = [r["own"] for r in requests]
    assert max(owns) <= LINE, owns
    assert max(r["tokens"] for r in requests) <= LINE + 800, [r["tokens"] for r in requests]  # one round of growth at most
    # 2. the emergency folds happened inside the loop, as request-only folds (no Hermes compression pass was needed) ...
    assert requests[-1]["emergency_ops"] > 0
    assert len(triggers) <= 1, triggers  # Hermes' own passes are not needed (at most one right at the line, on overhead jitter)
    # 3. ... and every fold brought the fill back below the target
    folded_at = [i for i in range(1, len(requests)) if requests[i]["emergency_ops"] > requests[i - 1]["emergency_ops"]]
    assert len(folded_at) >= 3
    for i in folded_at:
        assert requests[i]["own"] <= TARGET, (i, requests[i]["own"])
    # the running turn's newest K tool pairs stay unfolded, and no request ever splits a tool pair
    assert compaction.tool_pairs_ok(requests[-1]["sent"])
    for r in requests:
        assert compaction.tool_pairs_ok(r["sent"])
    leaves_tool = [n for n in eng.store().render(SID) if n.kind == "leaf" and n.role == "tool"]
    assert len(leaves_tool) >= eng.config.keep_pairs
    # 4. notices: once per step, in ascending steps inside each cycle, worded more urgently each time
    rows = [dict(r) for r in eng.store().conn.execute("SELECT kind, step FROM notices ORDER BY id")]
    cycles, cur = [], []
    for row in rows:
        if row["kind"] == "notice":
            cur.append(row["step"])
        elif row["step"] == 0:
            cycles.append(cur)
            cur = []
    cycles.append(cur)
    cycles = [c for c in cycles if c]
    assert len(cycles) >= 2  # the fill crossed the line again after each emergency fold
    for c in cycles:
        assert c == sorted(set(c)), c  # each step at most once per cycle
        assert c[0] >= 1
    assert any(len(c) >= 2 for c in cycles), cycles  # a second step above the cleanup line was notified
    assert sum(1 for r in rows if r["kind"] == "notice") >= 4


def test_notice_wording_gets_more_urgent_inside_a_cycle(loop_env, store, builtin_calls, monkeypatch):
    # the emergency line is moved up (0.30): a fold just before the third step would end the cycle (notice texts are long since 1024)
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_FRACTION", "0.30")
    agent, result, requests = run_long_turn(store, calls=15)  # grows from 2k to about 13k tokens: steps 1, 2 and 3 (the emergency line)
    texts = result["notice_texts"]  # the standing notice repeats on every request; one text per wording level here
    seen = [t for i, t in enumerate(texts) if i == 0 or t.split(". ")[0] != texts[i - 1].split(". ")[0]]
    assert len(seen) == 3, [t[:120] for t in seen]
    assert "Operator request: context cleanup" in seen[0] and "REMINDER" not in seen[0]
    assert "reminder 1" in seen[1] and "REMINDER" in seen[1] and "URGENT" not in seen[1]
    assert "reminder 2" in seen[2] and "URGENT" in seen[2] and "folds the oldest blocks itself" in seen[2]
    assert all("Largest foldable blocks" in text for text in seen)


def test_without_the_loop_fold_hermes_stops_after_three_compression_passes_and_the_fill_runs_away(
        loop_env, store, builtin_calls, monkeypatch):
    """Root cause of ticket 1022 (kept as a regression guard of the diagnosis): with ``emergency_in_loop`` off only Hermes'
    own passes fold, and the per-turn budget ``compression.max_attempts`` (3) is spent by the first three."""
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_IN_LOOP", "false")
    triggers = []
    original = None

    def counting(self, messages, *a, **k):
        triggers.append(k.get("trigger"))
        return original(self, messages, *a, **k)

    from run_agent import AIAgent
    original = AIAgent._compress_context
    monkeypatch.setattr(AIAgent, "_compress_context", counting)
    agent, result, requests = run_long_turn(store, calls=60)
    print('EXIT', result.get('turn_exit_reason'), result.get('api_calls'), len(requests))
    assert triggers.count("pre_api") + triggers.count("post_tool") == 3
    assert requests[-1]["own"] > LINE  # nothing folded any more: the fill stays above the line to the end of the turn
    assert sum(1 for r in requests if r["own"] > LINE) >= 5
