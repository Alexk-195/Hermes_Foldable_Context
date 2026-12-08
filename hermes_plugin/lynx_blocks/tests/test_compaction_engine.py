# @file_purpose Engine-level tests of the compaction methods (need Hermes): should_compress, preflight and commit confirmation, update_model line, host threshold lowering, skip marker, overflow mode, host call shape of compress
# @keywords test_compaction_engine should_compress should_compress_info should_compress_preflight compress has_content_to_compress update_model emergency line commit confirmation on_session_start boundary_reason compression _supported_compression_kwargs
import json

import pytest

pytest.importorskip("agent.context_engine")

import compaction
import message_blocks as mb
from agent.conversation_compression import _supported_compression_kwargs
from context_ops_tool import EngineConfig
from conv_helpers import Conv
from engine import LynxBlocksEngine, hermes_estimate

SID = "20261208_000000_cmp"


def make_engine(window=100000, **kw):
    eng = LynxBlocksEngine(config=EngineConfig(**kw))
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", window)
    return eng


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


def start(eng, conv):
    """First request of the session: registers every row. Returns the block numbers in row order."""
    eng.select_context(conv.request(), conversation_messages=conv.rows)
    by_uid = mb.register_messages(eng.store(), SID, conv.rows)
    return [by_uid[r["message_uid"]] for r in conv.rows]


def ops(eng, conv, text):
    out = eng.handle_tool_call("context_ops", {"ops": text}, messages=conv.rows)
    assert "rejected" not in out.splitlines()[0] or ", 0 rejected" in out.splitlines()[0], out
    return out


def fold_early(eng, conv, ids):
    import block_id
    return ops(eng, conv, "FLD %s..%s tools gone" % (block_id.encode(ids[1]), block_id.encode(ids[6])))


def test_surface_flags_and_update_model():
    eng = make_engine(window=200000)
    assert eng.emit_automatic_compaction_status is False
    assert eng.threshold_tokens == 180000 and eng.context_length == 200000
    assert eng.compression_count == 0
    assert eng.protect_first_n == 0 and eng.protect_last_n == 0  # Hermes' preflight gate must not skip short transcripts
    eng2 = make_engine(window=100000, emergency_fraction=0.8)
    assert eng2.threshold_tokens == 80000
    assert make_engine().clone_for_agent().threshold_tokens == 90000


def test_emergency_fraction_is_configurable_from_the_environment(monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_FRACTION", "0.7")
    monkeypatch.setenv("LYNX_BLOCKS_EMERGENCY_TARGET", "0.4")
    cfg = EngineConfig.from_env()
    assert (cfg.emergency_fraction, cfg.emergency_target) == (0.7, 0.4)
    eng = LynxBlocksEngine(config=cfg)
    eng.update_model("m", 1000)
    assert eng.threshold_tokens == 700


def test_should_compress_is_true_only_above_the_emergency_line():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=4000)  # line 3600 tokens
    start(eng, conv)
    own = eng.own_tokens()
    assert 2500 < own < 3600
    assert eng.should_compress(10 ** 9) is False  # the host's figure does not matter
    assert eng.should_compress_info(10 ** 9) == (False, None)
    eng.update_model("m", 3000)  # line 2700
    assert eng.should_compress(0) is False
    eng.update_model("m", 2500)  # line 2250: above
    assert eng.should_compress(0) is True
    assert eng.should_compress_info(0) == (True, None)
    eng.session_id = None
    assert eng.should_compress(10 ** 9) is False


def test_the_host_lowering_threshold_tokens_does_not_move_our_line():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=40000)
    start(eng, conv)
    eng.threshold_tokens = 100  # what conversation_compression._lower_threshold_to_aux_context does
    assert eng.should_compress() is False and eng.emergency_line() == 36000


def test_fold_aware_size_counts_the_overhead_the_provider_measured():
    conv = history()
    eng = make_engine()
    start(eng, conv)
    eng.update_from_response({"prompt_tokens": 5000, "completion_tokens": 1, "total_tokens": 5001})
    # the provider measured 5000 tokens for this frontier: the overhead (system prompt, tool schemas) is that minus the
    # frontier's own estimate, so the fold-aware size of the unchanged frontier is the measured figure (ticket 1017;
    # before, rendered_size included the system prompt and the overhead came out too low)
    assert eng.own_tokens() == 5000


def test_preflight_is_true_only_when_the_stored_rows_differ_from_the_frontier():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    assert eng.should_compress_preflight(conv.rows) is False
    fold_early(eng, conv, ids)
    assert eng.should_compress_preflight(conv.rows) is True
    assert eng.should_compress_preflight([]) is False
    eng.session_id = None
    assert eng.should_compress_preflight(conv.rows) is False


def test_preflight_commit_then_confirmation_records_the_commit():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    fold_early(eng, conv, ids)
    assert eng.should_compress_preflight(conv.rows)
    rows = eng.compress(conv.rows)
    assert rows is not conv.rows and len(rows) == len(conv.rows) - 5
    assert any(mb.is_stub_row(SID, r) for r in rows)
    assert eng.store().last_commit(SID) == 0  # nothing is recorded before Hermes accepted the result
    eng.on_session_start(SID, boundary_reason="compression", old_session_id=SID, platform="cli")
    assert eng.store().last_commit(SID) == eng.store().latest_op_id(SID)
    assert eng.session_id == SID
    assert eng.should_compress_preflight(rows) is False  # one commit is enough until something changes


def test_a_result_hermes_discarded_is_never_recorded():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    fold_early(eng, conv, ids)
    eng.should_compress_preflight(conv.rows)
    eng.compress(conv.rows)  # Hermes refuses it (growth guard, timeout, lease lost): no hook call
    eng.on_session_start(SID)  # an ordinary session start is no confirmation
    assert eng.store().last_commit(SID) == 0
    # the stored rows are unchanged, so the next turn asks again
    assert eng.should_compress_preflight(conv.rows) is True


def test_confirmation_of_a_rotation_is_not_recorded_for_the_new_session():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    fold_early(eng, conv, ids)
    eng.compress(conv.rows)
    eng.on_session_start("child", boundary_reason="compression", old_session_id=SID)
    assert eng.store().last_commit(SID) == 0 and eng.session_id == "child"


def test_a_commit_that_cannot_shrink_is_not_asked_for_again_until_the_difference_changes():
    import block_id
    conv = Conv()
    for t in "abcde":
        conv.user(t)
        conv.assistant(t * 2)
    conv.user("now")
    eng = make_engine()
    ids = start(eng, conv)
    ops(eng, conv, "FLD %s..%s %s" % (block_id.encode(ids[0]), block_id.encode(ids[1]), "very long stub " * 20))
    assert eng.should_compress_preflight(conv.rows) is True
    assert eng.compress(conv.rows) is conv.rows  # would grow: left alone
    assert eng.should_compress_preflight(conv.rows) is False
    ops(eng, conv, "FLD %s..%s %s" % (block_id.encode(ids[2]), block_id.encode(ids[3]), "tiny"))
    assert eng.should_compress_preflight(conv.rows) is True


def test_a_stale_preflight_ticket_does_not_survive_a_request():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    fold_early(eng, conv, ids)
    assert eng.should_compress_preflight(conv.rows)
    assert eng._ticket is not None
    eng.select_context(conv.request(), conversation_messages=conv.rows)
    assert eng._ticket is None


def test_has_content_to_compress():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    assert eng.has_content_to_compress(conv.rows) is True  # old unprotected blocks exist
    assert eng._ticket is None
    tiny = Conv()
    tiny.user("a")
    tiny.user("b")
    tiny.user("c")
    eng2 = make_engine()
    start(eng2, tiny)
    assert eng2.has_content_to_compress(tiny.rows) is False
    assert eng.has_content_to_compress([]) is False


def test_overflow_mode_folds_down_to_the_target_and_manual_compress_too():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=4000)
    start(eng, conv)
    before = hermes_estimate(conv.rows)
    rows = eng.compress(conv.rows, current_tokens=before, bypass_cooldown=True)
    assert hermes_estimate(rows) < before * 0.95
    assert eng.own_tokens() <= 2000 + 10  # target: half of the window
    eng.on_session_start(SID, boundary_reason="compression")
    assert eng.store().last_commit(SID) > 0
    ops_log = eng.store().op_log(SID)
    assert [o["author"] for o in ops_log if o["code"] == "FLD"] == ["emergency_compress"] * sum(
        1 for o in ops_log if o["code"] == "FLD")

    conv2 = history(pairs=12, size=800)
    eng2 = make_engine(window=100000)
    start(eng2, conv2)
    rows2 = eng2.compress(conv2.rows, force=True, focus_topic="anything")
    assert hermes_estimate(rows2) <= hermes_estimate(conv2.rows) * 0.9


def test_without_ladder_conditions_compress_only_commits():
    conv = history(pairs=12, size=800)
    eng = make_engine(window=100000)
    start(eng, conv)
    assert eng.compress(conv.rows) is conv.rows  # nothing pending, far below the line: a hygiene or cache-edge call is a no-op
    assert not [o for o in eng.store().op_log(SID) if o["author"] == "emergency_compress"]


def test_compress_is_fail_open(monkeypatch):
    conv = history()
    eng = make_engine()
    start(eng, conv)

    def boom(*a, **k):
        raise RuntimeError("storage problem")

    monkeypatch.setattr(compaction, "compress_rows", boom)
    assert eng.compress(conv.rows, bypass_cooldown=True) is conv.rows
    assert eng.compress(conv.rows) is conv.rows
    monkeypatch.setattr(compaction, "pending_difference", boom)
    assert eng.should_compress_preflight(conv.rows) is False


def test_stub_rows_are_not_real_user_messages_for_protection():
    conv = history()
    eng = make_engine()
    ids = start(eng, conv)
    fold_early(eng, conv, ids)
    rows = eng.compress(conv.rows)
    stub = next(r for r in rows if mb.is_stub_row(SID, r))
    assert eng.is_real_user_message(stub) is True or eng.is_real_user_message(stub) is False  # Hermes' view is its own
    assert eng._real_user(stub) is False
    assert eng._real_user({"role": "user", "content": "a question"}) is True


def test_host_passes_the_kwargs_our_compress_accepts():
    eng = make_engine()
    kw = _supported_compression_kwargs(eng.compress, current_tokens=5, focus_topic="f", force=True, memory_context="m",
                                       bypass_cooldown=True)
    assert set(kw) == {"current_tokens", "focus_topic", "force", "memory_context", "bypass_cooldown"}


def test_session_change_forgets_the_registration_cache_so_a_branch_copy_gets_its_own_blocks():
    conv = history()
    eng = make_engine()
    ids_a = start(eng, conv)
    eng.bind_session_state(session_db=object(), session_id="branch")  # the same rows, another session
    eng.select_context(conv.request(), conversation_messages=conv.rows)
    ids_b = [eng._known[r["message_uid"]] for r in conv.rows]
    assert set(ids_a).isdisjoint(ids_b)
    assert eng.store().frontier("branch") == ids_b and eng.store().frontier(SID) == ids_a
    fold_early(eng, conv, ids_b)
    assert eng.store().frontier(SID) == ids_a  # the folds of the branch do not touch the original
