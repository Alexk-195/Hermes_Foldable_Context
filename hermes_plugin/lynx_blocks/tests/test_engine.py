# @file_purpose Engine tests that import Hermes (run with the Hermes test environment): select_context through the host call site, context_ops end to end on a scripted provider, clone sees folds, usage rows, real user helper
# @keywords test_engine LynxBlocksEngine select_context _apply_context_engine_selection context_ops end to end mocked provider clone_for_agent bind_session_state update_from_response usage thread _is_real_user_message
import json
import logging
import re
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("agent.context_engine")

import block_id
from agent.conversation_loop import _apply_context_engine_selection
from agent.message_metadata import PERSISTENCE_ONLY_MESSAGE_FIELDS
from context_ops_tool import EngineConfig
from conv_helpers import Conv
from engine import LynxBlocksEngine, hermes_real_user_message

SID = "20261208_000000_eng"


def make_engine(**kw):
    eng = LynxBlocksEngine(config=EngineConfig(**dict({"id_style": "prefix"}, **kw)), summariser=lambda c, r, f: "tiny summary")
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", 100000)
    return eng


class Host:
    """The Hermes side of a turn: rows with message_uid, the request copy, the real call site of select_context."""

    def __init__(self, engine):
        self.agent = SimpleNamespace(context_compressor=engine, session_id=SID)
        self.conv = Conv()
        self.log = logging.getLogger("host")

    def request(self):
        """Like ``assemble_api_request``: system + stripped copies of the rows, then the host's selection hook."""
        api = [{"role": "system", "content": "SYS"}] + [
            {k: v for k, v in m.items() if k not in PERSISTENCE_ONLY_MESSAGE_FIELDS} for m in self.conv.rows]
        return _apply_context_engine_selection(self.agent, api, self.conv.rows, self.conv.rows[-1], logger=self.log)

    def tool(self, text):
        """The model calls context_ops: append the call row, run the tool with the live list, append the result row."""
        eng = self.agent.context_compressor
        a = self.conv.assistant("", tool_calls=[{"id": "c%d" % len(self.conv.rows), "type": "function", "function": {
            "name": "context_ops", "arguments": json.dumps({"ops": text})}}])
        out = eng.handle_tool_call("context_ops", {"ops": text}, messages=self.conv.rows)
        self.conv.add("tool", out, tool_call_id=a["tool_calls"][0]["id"])
        return out


def ids_in(request):
    """What a model sees: the block IDs at the start of the messages, in order."""
    return [m for m in ((re.match(r"\[(B-\w+)", str(x.get("content") or "")) or [None, None])[1] for x in request) if m]


def fill_history(host, n=6):
    c = host.conv
    c.user("the task " + "x" * 100)
    for i in range(n):
        c.call(result="tool result %d " % i + "y" * 200)
    c.assistant("done")
    for i in range(3):
        c.user("more %d" % i)
        c.assistant("ok %d" % i)
    c.user("current")


def test_engine_surface_and_session_binding(lynx_blocks_db):
    eng = LynxBlocksEngine(config=EngineConfig())
    assert eng.name == "lynx_blocks" and eng.get_tool_schemas()[0]["name"] == "context_ops"
    assert eng.select_context([{"role": "system", "content": "s"}], conversation_messages=[{"role": "user", "content": "x"}]) is None
    eng.bind_session_state(object(), "S1")
    assert eng.session_id == "S1"
    eng.on_session_start("S2", hermes_home="/x", platform="cli")
    assert eng.session_id == "S2"
    eng.bind_session_state(session_db=object(), session_id="S3", persistence=object())
    assert eng.session_id == "S3"
    assert eng.should_compress() is False and eng.emit_automatic_compaction_status is False
    assert json.loads(eng.handle_tool_call("nope", {}))["error"]
    assert not hasattr(eng.store(), "session_state")  # nothing was rebuilt or opened on binding
    assert not (lynx_blocks_db.parent / "lynx_blocks.blocks").exists() or list((lynx_blocks_db.parent / "lynx_blocks.blocks").iterdir()) == []


def test_select_context_through_the_host_call_site(lynx_blocks_db):
    host = Host(make_engine())
    fill_history(host)
    req = host.request()
    assert req[0] == {"role": "system", "content": "SYS"} and len(req) == len(host.conv.rows) + 1
    assert len(ids_in(req)) == len(host.conv.rows)
    assert not any(k in m for m in req for k in PERSISTENCE_ONLY_MESSAGE_FIELDS)
    assert json.dumps(host.request(), sort_keys=True) == json.dumps(req, sort_keys=True)  # deterministic


def test_context_ops_end_to_end_on_a_scripted_model(lynx_blocks_db):
    host = Host(make_engine())
    fill_history(host)
    ids = ids_in(host.request())
    # FLD two pairs (rows 1..4) as a range, plus a group fold later
    out = host.tool("FLD %s..%s first tool work" % (ids[1], ids[4]))
    assert "1 applied" in out
    req = host.request()
    assert any("= FLD" in str(m["content"]) and m["role"] == "user" for m in req)
    assert not any("tool result 0" in str(m.get("content")) for m in req)
    stub = next(i for i in ids_in(req) if i not in ids)
    # LOD: content once, in the tool result
    out = host.tool("LOD %s" % stub)
    assert "line 1 LOD applied" in out and out.count("tool result 0 ") == 1
    req = host.request()
    assert sum(str(m.get("content")).count("tool result 0 ") for m in req) == 1
    # SUM with the (fake) summariser
    live = ids_in(host.request())
    at = live.index(stub)
    out = host.tool("SUM r=%s..%s only the facts" % (live[at + 1], live[at + 4]))
    assert "line 1 SUM applied" in out, out
    assert any("tiny summary" in str(m["content"]) for m in host.request())
    # DRP of the stub
    out = host.tool("DRP %s" % stub)
    assert "line 1 DRP applied" in out
    assert not any(str(m.get("content")).startswith("[%s" % stub) for m in host.request())
    # protected: the current user message
    current = next(m for m in host.request() if m.get("role") == "user" and str(m.get("content", "")).endswith("current"))
    cur = ids_in([current])[0]
    assert "protected as the current" in host.tool("FLD %s no" % cur)


def test_clone_sees_folds_of_another_instance(lynx_blocks_db):
    eng = make_engine()
    host = Host(eng)
    fill_history(host)
    ids = ids_in(host.request())
    clone = eng.clone_for_agent()
    assert clone is not eng and clone.context_length == eng.context_length and clone.session_id is None
    clone.bind_session_state(session_id=SID)
    assert clone.store() is not eng.store() and clone.store().conn is not eng.store().conn
    assert "1 applied" in host.tool("FLD %s..%s shared fold" % (ids[1], ids[2]))
    host2 = Host(clone)
    host2.conv = host.conv
    req = host2.request()
    assert any("shared fold" in str(m["content"]) for m in req)
    assert json.dumps(req, sort_keys=True) == json.dumps(host.request(), sort_keys=True)
    # and the other way round: the clone folds, the original sees it (read cache keyed by MAX(op_id) refreshes)
    ids = ids_in(req)
    assert "1 applied" in host2.tool("FLD %s..%s second fold" % (ids[2], ids[3]))
    assert any("second fold" in str(m["content"]) for m in host.request())


def test_tool_call_from_another_thread_and_cache_refresh(lynx_blocks_db):
    eng = make_engine()
    host = Host(eng)
    fill_history(host)
    ids = ids_in(host.request())
    result = {}

    def worker():
        result["out"] = host.tool("FLD %s..%s from a thread" % (ids[1], ids[2]))

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert "1 applied" in result["out"]
    assert any("from a thread" in str(m["content"]) for m in host.request())


def test_update_from_response_writes_a_usage_row(lynx_blocks_db):
    eng = make_engine()
    host = Host(eng)
    fill_history(host)
    host.request()
    eng.update_from_response({"prompt_tokens": 1000, "completion_tokens": 20, "total_tokens": 1020,
                             "cache_read_tokens": 800, "cache_write_tokens": 100})
    eng.update_from_response({"prompt_tokens": 1100, "completion_tokens": 5, "total_tokens": 1105})
    rows = [dict(r) for r in eng.store().conn.execute("SELECT * FROM usage ORDER BY id")]
    assert [(r["api_call"], r["prompt_tokens"], r["cache_read_tokens"], r["cache_write_tokens"]) for r in rows] == [
        (1, 1000, 800, 100), (2, 1100, 0, 0)]
    assert rows[0]["rendered_size"] > 0 and rows[0]["session"] == SID
    assert eng.last_prompt_tokens == 1100
    eng.session_id = None
    eng.update_from_response({"prompt_tokens": 5})  # no session: only the counters


def test_real_user_helper_tells_injected_rows_apart():
    from agent.conversation_compression import _is_real_user_message  # noqa: F401
    assert hermes_real_user_message({"role": "user", "content": "please do x"})
    assert not hermes_real_user_message({"role": "assistant", "content": "x"})
    assert not hermes_real_user_message({"role": "user", "content": "   "})
    assert not hermes_real_user_message({"role": "user", "content": "x", "_compressed_summary": True})


def test_injected_user_rows_are_not_counted_as_real_user_messages(lynx_blocks_db):
    host = Host(make_engine(keep_users=1))
    c = host.conv
    for i in range(3):
        c.user("real %d" % i)
        c.assistant("a")
    c.user("[CONTEXT COMPACTION] summary", _compressed_summary=True)
    c.user("last real")
    ids = ids_in(host.request())
    # protected: "last real" and the one real row before it (real 2); the compaction summary is not a real user row
    assert "protected" in host.tool("FLD %s x" % ids[4])
    assert "protected" in host.tool("FLD %s x" % ids[-1])
    assert "1 applied" in host.tool("FLD %s x" % ids[6])  # the summary row is not a real user message
    assert "1 applied" in host.tool("FLD %s x" % ids[0])


def test_tools_only_default_through_the_host_call_site(lynx_blocks_db):
    """Ticket 1023: the default style gives assistant rows no ID, the model folds a tool pair by naming the result only,
    and the tool schema the engine offers describes that."""
    eng = LynxBlocksEngine(config=EngineConfig(keep_users=0, keep_pairs=0), summariser=lambda c, r, f: "x")
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", 100000)
    assert eng.config.id_style == "tools_only"
    assert "your own messages carry none" in eng.get_tool_schemas()[0]["description"]
    host = Host(eng)
    host.conv.user("go")
    host.conv.call(name="read", result="file text")
    host.conv.assistant("done")
    host.conv.user("next")
    req = host.request()
    assert req[1]["content"].startswith("[B-") and req[3]["content"].startswith("[B-")
    assert "B-" not in req[2]["content"] and "B-" not in req[4]["content"]  # assistant rows: no ID
    result_id = req[3]["content"].split("]")[0][1:]
    assert "1 applied" in host.tool("FLD %s read stub" % result_id)
    after = host.request()
    assert any("read stub" in m["content"] for m in after) and not any("file text" in m["content"] for m in after)
