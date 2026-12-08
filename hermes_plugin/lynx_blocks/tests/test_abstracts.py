# @file_purpose Tests of ticket 1025: abstracts of large leaves (abstract block, abstract_of edge) made by a background worker, never blocking, failure paths, shutdown, use in headlines, stubs and emergency summaries, settings
# @keywords test_abstracts AbstractWorker add_abstract pending_abstracts abstract_of kind abstract usage source abstract wait_idle stop schema_widen headline_stub summary_input min_chars background write lock failure retry shutdown finish_reason length budget
import sqlite3
import threading
import time
import types

import pytest

import abstracts
import block_id
import emergency
import headlines
import tree_store
from tree_store import Store

SID = "abs-session"


def big(n, tag="x"):
    return ("line %s of a large tool result\n" % tag) * (n // 30 + 1)


class Abstracter:
    """Fake model: ``abstract(text, timeout, on_usage)``; ``gate`` holds the call until set, ``fail`` raises, ``reply`` is the text."""

    def __init__(self, reply="ABSTRACT: a short summary", fail=None, gate=None):
        self.reply, self.fail, self.gate, self.calls = reply, fail, gate, []
        self.lock = threading.Lock()

    def abstract(self, text, timeout=None, on_usage=None):
        with self.lock:
            self.calls.append(len(text))
        if self.gate is not None:
            self.gate.wait(10)
        if on_usage is not None:
            on_usage(types.SimpleNamespace(text=self.reply, usage=types.SimpleNamespace(input_tokens=77)), len(text))
        if self.fail:
            raise self.fail
        return self.reply


def usage_recorder(store, session, result, chars):
    store.log_usage(session, store.usage_count(session) + 1, result.usage.input_tokens, 0, 0, chars, source="abstract")


def worker_for_test(path):
    return abstracts.AbstractWorker(lambda: Store(path), idle_wait=0.2)


def run_worker(store, abstracter, min_chars=5000, parallel=2, worker=None):
    worker = worker or worker_for_test(store.db_path)
    worker.poke(SID, min_chars, parallel, abstracter, 5.0, usage_recorder)
    assert worker.wait_idle(10)
    return worker


def test_large_leaves_get_an_abstract_block_small_ones_do_not(lynx_blocks_db):
    s = Store()
    ids = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1"), tree_store.Leaf("user", "short question", "u2"),
                                  tree_store.Leaf("tool", "y" * 5000, "u3"), tree_store.Leaf("tool", big(20000, "z"), "u4")])
    ab = Abstracter()
    w = run_worker(s, ab)
    assert sorted(ab.calls) == sorted([len(big(6000)), len(big(20000, "z"))])  # exactly 5000 characters is not above the threshold
    for leaf in (ids[0], ids[3]):
        a = s.abstract_of(leaf)
        assert a is not None and s.info(a)["kind"] == "abstract" and s.info(a)["state"] == "visible"
        assert s.targets(a, "abstract_of") == [leaf]
        assert s.content(a) == "ABSTRACT: a short summary"  # content only, no front matter
        assert oct(s.block_path(a).stat().st_mode)[-3:] == "444"
        assert a not in s.frontier(SID)
    assert s.abstract_of(ids[1]) is None and s.abstract_of(ids[2]) is None
    assert s.frontier(SID) == ids and s.find_broken() == []
    assert w.stats["created"] == 2
    # nothing is pending any more: a second poke makes no call
    w.poke(SID, 5000, 2, ab, 5.0, usage_recorder)
    assert w.wait_idle(10) and len(ab.calls) == 2


def test_abstract_does_not_change_the_rendered_context_or_walks(lynx_blocks_db):
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    before = [r.text for r in s.render(SID)]
    ops_before = s.latest_op_id(SID)
    run_worker(s, Abstracter())
    assert [r.text for r in s.render(SID)] == before and s.latest_op_id(SID) == ops_before
    assert s.walk_leaves(leaf) == [leaf] and s.children(leaf) == []


def test_every_abstract_call_is_logged_as_usage_with_its_own_source(lynx_blocks_db):
    s = Store()
    s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1"), tree_store.Leaf("tool", big(7000), "u2")])
    run_worker(s, Abstracter())
    rows = s.conn.execute("SELECT source, prompt_tokens FROM usage WHERE session = ?", (SID,)).fetchall()
    assert [(r["source"], r["prompt_tokens"]) for r in rows] == [("abstract", 77)] * 2
    assert s.last_usage(SID) is None  # not a request of the agent


def test_creation_never_blocks_or_holds_the_write_lock(lynx_blocks_db):
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    gate = threading.Event()
    ab = Abstracter(gate=gate)
    w = worker_for_test(s.db_path)
    t0 = time.monotonic()
    w.poke(SID, 5000, 2, ab, 5.0, usage_recorder)
    assert time.monotonic() - t0 < 0.5  # poke returns at once
    for _ in range(100):  # the model call is running (and blocked)
        if ab.calls:
            break
        time.sleep(0.02)
    assert ab.calls and not w.wait_idle(0.05)
    other = Store()  # a second connection can write while the model works
    other.conn.execute("PRAGMA busy_timeout = 300")
    t0 = time.monotonic()
    other.register_leaves(SID, [tree_store.Leaf("user", "written meanwhile", "u2")])
    other.log_usage(SID, 1, 1, 0, 0, 1)
    assert time.monotonic() - t0 < 1.0
    assert s.abstract_of(leaf) is None
    gate.set()
    assert w.wait_idle(10) and s.abstract_of(leaf) is not None
    w.stop()


@pytest.mark.parametrize("make", [
    lambda: Abstracter(fail=RuntimeError("provider down")),
    lambda: Abstracter(fail=TimeoutError("no answer within 1 seconds")),
    lambda: Abstracter(reply=""),
    lambda: Abstracter(reply="z" * 9000),  # not shorter than the block
])
def test_failed_calls_leave_the_leaf_without_abstract_and_are_retried_a_limited_number_of_times(lynx_blocks_db, monkeypatch, make):
    monkeypatch.setattr(abstracts, "RETRY_SECONDS", 0.0)
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    ab = make()
    # an empty answer is raised by the real summariser; the fake returns it, the worker must refuse it too
    w = worker_for_test(s.db_path)
    for _ in range(6):
        run_worker(s, ab, worker=w)
    assert s.abstract_of(leaf) is None and s.find_broken() == []
    assert len(ab.calls) == abstracts.MAX_FAILURES and w.stats["failed"] == abstracts.MAX_FAILURES
    assert s.conn.execute("SELECT COUNT(*) FROM blocks WHERE kind = 'abstract'").fetchone()[0] == 0


def test_backoff_between_retries(lynx_blocks_db):
    s = Store()
    s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    ab = Abstracter(fail=RuntimeError("down"))
    w = run_worker(s, ab)
    run_worker(s, ab, worker=w)
    assert len(ab.calls) == 1  # the second poke is inside the back-off


def test_pending_work_comes_from_the_database_a_new_worker_finishes_it(lynx_blocks_db):
    s = Store()
    ids = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000, str(i)), "u%d" % i) for i in range(4)])
    first = Abstracter()
    w1 = run_worker(s, first, parallel=1)
    w1.stop()
    assert all(s.abstract_of(i) is not None for i in ids)
    more = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000, "later"), "late")])
    second = Abstracter()
    run_worker(s, second)  # a fresh worker (a restart): finds only the new leaf
    assert second.calls == [len(big(6000, "later"))] and s.abstract_of(more[0]) is not None


def test_add_abstract_twice_keeps_the_first(lynx_blocks_db):
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    a = s.add_abstract(SID, leaf, "first")
    assert a and s.add_abstract(SID, leaf, "second") is None
    assert s.abstract_text(leaf) == "first" and s.find_broken() == []


def test_shutdown_leaves_no_half_written_block_and_drops_late_results(lynx_blocks_db):
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    gate = threading.Event()
    ab = Abstracter(gate=gate)
    w = worker_for_test(s.db_path)
    w.poke(SID, 5000, 2, ab, 5.0, usage_recorder)
    for _ in range(100):
        if ab.calls:
            break
        time.sleep(0.02)
    w.stop(wait=5)  # the call is abandoned
    gate.set()
    time.sleep(0.3)
    assert s.abstract_of(leaf) is None and s.find_broken() == []
    assert s.conn.execute("SELECT COUNT(*) FROM blocks WHERE kind = 'abstract'").fetchone()[0] == 0
    w.poke(SID, 5000, 2, Abstracter(), 5.0, usage_recorder)  # a stopped worker ignores pokes
    assert len(ab.calls) == 1


def test_stop_all_stops_registered_workers(lynx_blocks_db):
    s = Store()
    w = abstracts.worker_for(s.db_path, lambda: Store(s.db_path))
    assert abstracts.worker_for(s.db_path, lambda: Store(s.db_path)) is w
    abstracts.stop_all()
    assert abstracts.worker_for(s.db_path, lambda: Store(s.db_path)) is not w
    abstracts.stop_all()


def test_database_from_before_the_ticket_is_widened_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old" / "lynx_blocks.db"
    path.parent.mkdir()
    old_schema = tree_store.SCHEMA.replace(", 'abstract')", ")").replace(", 'abstract_of')", ")")
    assert old_schema != tree_store.SCHEMA
    conn = sqlite3.connect(str(path))
    conn.executescript(old_schema + tree_store.TRIGGERS)
    conn.execute("INSERT INTO blocks (session, message_uid, role, kind, created_at) VALUES ('S', 'u', 'tool', 'leaf', 1.0)")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO blocks (session, kind, created_at) VALUES ('S', 'abstract', 1.0)")
    conn.close()
    s = Store(path)
    assert s.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 1
    a = s.add_abstract("S", 1, "abstract of the old leaf")
    assert a and s.abstract_text(1) == "abstract of the old leaf"
    s.close()
    again = Store(path)  # opening a widened database again changes nothing
    assert again.abstract_text(1) == "abstract of the old leaf"
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        again.conn.execute("DELETE FROM edges")


def test_only_the_schema_widening_module_rewrites_a_schema_row():
    import re
    from pathlib import Path
    for path in Path(abstracts.__file__).parent.glob("*.py"):
        if path.name != "schema_widen.py":
            assert not re.search(r"\bUPDATE\s+\w+\s+SET\b", path.read_text(), re.I), path.name


# ---------------------------------------------------------------- use of abstracts


def make_tool_pair(store, n, uid, text, args='{"path": "src/big.py"}'):
    call, result = store.register_leaves(SID, [
        tree_store.Leaf("assistant", "[tool call read_file] " + args, "c" + uid),
        tree_store.Leaf("tool", text, "r" + uid, pair_uid="c" + uid)])
    return call, result


def test_headlines_show_the_abstract_when_there_is_one(lynx_blocks_db):
    s = Store()
    call, result = make_tool_pair(s, 0, "1", big(6000))
    plain = headlines.leaf_headline(s, result)
    assert "read_file src/big.py" in plain and "line x of a large" in plain
    s.add_abstract(SID, result, "Python module src/big.py: defines Engine, 40 functions, no errors")
    shown = headlines.leaf_headline(s, result)
    assert "read_file src/big.py: Python module src/big.py: defines Engine" in shown and "line x of a large" not in shown
    msg = s.register_leaves(SID, [tree_store.Leaf("user", "q " * 4000, "uq")])[0]
    s.add_abstract(SID, msg, "the user pastes a long log")
    assert headlines.leaf_headline(s, msg) == "user: the user pastes a long log"


def test_headline_stub_fallback_uses_the_abstracts(lynx_blocks_db):
    s = Store()
    _, r1 = make_tool_pair(s, 0, "1", big(6000), '{"path": "a.py"}')
    _, r2 = make_tool_pair(s, 1, "2", big(6000), '{"path": "b.py"}')
    s.add_abstract(SID, r1, "module a: parser with 3 classes")
    run = [1, 2, 3, 4]
    stub = emergency.headline_stub(s, run, sum(len(s.content(b)) for b in run))
    assert "module a: parser with 3 classes" in stub and "read_file b.py" in stub and "line x" in stub


def test_summary_input_is_the_abstract_for_large_leaves_only(lynx_blocks_db):
    s = Store()
    [big_leaf, small_leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(9000), "u1"), tree_store.Leaf("tool", "small " * 100, "u2")])
    text_big, text_small = s.render_block(big_leaf), s.render_block(small_leaf)
    assert emergency.summary_input(s, big_leaf, text_big) == text_big  # no abstract yet
    s.add_abstract(SID, big_leaf, "the gist")
    s.add_abstract(SID, small_leaf, "never used for a small block")
    out = emergency.summary_input(s, big_leaf, text_big)
    assert "the gist" in out and len(out) < 300 and block_id.encode(big_leaf) in out and "9" in out
    assert emergency.summary_input(s, small_leaf, text_small) == text_small


def test_abstract_settings_file_env_and_defaults(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    from context_ops_tool import EngineConfig
    c = EngineConfig.from_env()
    assert (c.abstract_enabled, c.abstract_min_chars, c.abstract_parallel, c.abstract_timeout, c.abstract_model) == (True, 5000, 2, 60.0, "")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("abstract:\n  enabled: false\n  min_chars: 9000\n  model: small\n  timeout: 5\n  max_tokens: 100\n  parallel: 4\n",
                   encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(cfg))
    c = EngineConfig.from_env()
    assert (c.abstract_enabled, c.abstract_min_chars, c.abstract_model, c.abstract_timeout, c.abstract_max_tokens,
            c.abstract_parallel) == (False, 9000, "small", 5.0, 100, 4)
    monkeypatch.setenv("LYNX_BLOCKS_ABSTRACT_ENABLED", "1")
    monkeypatch.setenv("LYNX_BLOCKS_ABSTRACT_PARALLEL", "0")  # invalid: keeps the file value
    c = EngineConfig.from_env()
    assert c.abstract_enabled is True and c.abstract_parallel == 4


def test_summariser_abstract_call_uses_its_own_purpose_and_logs_usage():
    from summariser import LlmSummariser
    seen, usage = [], []

    class Llm:
        def complete(self, messages, **kw):
            seen.append((messages, kw))
            return types.SimpleNamespace(text=" the abstract ", usage=None)

    s = LlmSummariser(Llm(), model="m", timeout=30, max_tokens=300)
    assert s.abstract(big(80000), on_usage=lambda r, c: usage.append(c)) == "the abstract"
    messages, kw = seen[0]
    assert kw["purpose"] == "lynx_blocks.abstract" and kw["model"] == "m" and kw["max_tokens"] == 300
    assert "characters omitted" in messages[1]["content"] and usage and usage[0] < 70000
    with pytest.raises(ValueError):
        LlmSummariser(types.SimpleNamespace(complete=lambda m, **k: types.SimpleNamespace(text="  ", usage=None))).abstract("x")


def test_empty_answer_with_finish_reason_length_names_the_exhausted_budget():
    from summariser import LlmSummariser
    calls = []

    class Llm:
        def complete(self, messages, **kw):
            calls.append(kw)
            if len(calls) == 1:  # reasoning used the whole budget, no answer text left
                return types.SimpleNamespace(text="", finish_reason="length", usage=None)
            return types.SimpleNamespace(text="abstract ok", finish_reason="stop", usage=None)

    s = LlmSummariser(Llm(), timeout=5, max_tokens=4000)
    with pytest.raises(ValueError) as exc:
        s.abstract("some text")
    message = str(exc.value)
    assert "the model returned no text" in message
    assert "finish_reason=length" in message and "4000" in message
    assert s.abstract("some text") == "abstract ok"  # the next try can succeed


def test_empty_answer_with_finish_reason_length_in_audit_dict_is_named_too():
    from summariser import LlmSummariser
    llm = types.SimpleNamespace(complete=lambda m, **k: types.SimpleNamespace(
        text="", audit={"finish_reason": "length"}, usage=None))
    with pytest.raises(ValueError) as exc:
        LlmSummariser(llm, timeout=5, max_tokens=123)(["bg"], ["target"], None)
    assert "finish_reason=length" in str(exc.value) and "123" in str(exc.value)


def test_empty_answer_without_finish_reason_names_the_budget():
    from summariser import LlmSummariser
    llm = types.SimpleNamespace(complete=lambda m, **k: types.SimpleNamespace(text="", usage=None))
    with pytest.raises(ValueError) as exc:
        LlmSummariser(llm, timeout=5, max_tokens=100).abstract("x")
    assert str(exc.value).startswith("the model returned no text (budget ")
    assert "finish_reason" not in str(exc.value)


# ---------------------------------------------------------------- ticket 1036


class SeqLlm:
    """Fake LLM: returns the queued replies (empty string = no text, finish_reason length); captures (messages, kwargs)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages, **kw):
        self.calls.append((messages, kw))
        text = self.replies.pop(0)
        return types.SimpleNamespace(text=text, finish_reason="length" if text == "" else "stop",
                                     usage=types.SimpleNamespace(input_tokens=10))


def test_too_long_abstract_is_shortened_by_one_retry(lynx_blocks_db):
    from summariser import LlmSummariser
    too_long = "Fact about the block. " * 200  # about 4400 characters, above the 1500 hard limit
    llm = SeqLlm([too_long, "short abstract of the block"])
    usage = []
    s = LlmSummariser(llm, timeout=5, max_tokens=4000)
    block = "UNIQUEBLOCKCONTENT " * 500
    out = s.abstract(block, on_usage=lambda r, c: usage.append(c))
    assert out == "short abstract of the block"
    assert len(llm.calls) == 2
    first_messages, first_kw = llm.calls[0]
    assert "Block (%d characters)" % len(block) in first_messages[1]["content"]
    assert "1500" in first_messages[1]["content"] and "1000" in first_messages[0]["content"]
    shorten_messages, shorten_kw = llm.calls[1]
    assert too_long.strip() in shorten_messages[1]["content"]  # the too-long abstract is sent, not the block
    assert "UNIQUEBLOCKCONTENT" not in shorten_messages[1]["content"]
    assert len(usage) == 2  # usage rows for both calls, also the shorten retry
    assert first_kw["max_tokens"] == shorten_kw["max_tokens"] == 4000


def test_still_too_long_after_the_shorten_retry_is_cut_at_a_boundary(lynx_blocks_db):
    from summariser import LlmSummariser
    too_long = "Sentence number %d of the abstract. " * 100  # well above the hard limit
    still_long = "".join("Sentence number %d with some extra words here. " % i for i in range(80))
    assert len(still_long) > 1500
    llm = SeqLlm([too_long, still_long])
    s = LlmSummariser(llm, timeout=5, max_tokens=4000)
    out = s.abstract("the block itself")
    assert out.endswith(" [...]") and len(out) <= 1500
    assert out[:-len(" [...]")].rstrip().endswith(".")  # cut at a sentence boundary
    assert len(llm.calls) == 2


def test_shorten_retry_that_fails_falls_back_to_cutting_the_long_answer(lynx_blocks_db):
    from summariser import LlmSummariser
    too_long = "".join("Fact %d of the abstract, with words. " % i for i in range(120))
    assert len(too_long) > 1500
    llm = SeqLlm([too_long, ""])  # the retry exhausts its budget: no text
    s = LlmSummariser(llm, timeout=5, max_tokens=4000)
    out = s.abstract("the block")
    assert out.endswith(" [...]") and len(out) <= 1500


def test_no_text_failure_doubles_the_budget_on_the_next_try(lynx_blocks_db, monkeypatch):
    monkeypatch.setattr(abstracts, "RETRY_SECONDS", 0.0)
    from summariser import LlmSummariser
    s = Store()
    [leaf] = s.register_leaves(SID, [tree_store.Leaf("tool", big(6000), "u1")])
    llm = SeqLlm(["", "", "abstract ok"])
    summariser = LlmSummariser(llm, timeout=5, max_tokens=4000)
    w = worker_for_test(s.db_path)
    # with no back-off the worker retries inside one poked run: try 1 (4000) -> try 2 (8000) -> try 3 (cap 16000)
    run_worker(s, summariser, worker=w)
    assert [c[1]["max_tokens"] for c in llm.calls] == [4000, 8000, 16000]
    assert s.abstract_of(leaf) is not None
    rows = s.conn.execute("SELECT COUNT(*) FROM usage WHERE session = ? AND source = 'abstract'", (SID,)).fetchone()
    assert rows[0] == 3  # usage rows for every call, also the failed ones


def test_abstract_max_chars_setting_default_file_and_env(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    from context_ops_tool import EngineConfig
    c = EngineConfig.from_env()
    assert c.abstract_max_chars == 1500
    cfg = tmp_path / "c.yaml"
    cfg.write_text("abstract:\n  max_chars: 900\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(cfg))
    c = EngineConfig.from_env()
    assert c.abstract_max_chars == 900
    monkeypatch.setenv("LYNX_BLOCKS_ABSTRACT_MAX_CHARS", "1200")
    c = EngineConfig.from_env()
    assert c.abstract_max_chars == 1200
    monkeypatch.setenv("LYNX_BLOCKS_ABSTRACT_MAX_CHARS", "0")  # invalid: keeps the file value
    c = EngineConfig.from_env()
    assert c.abstract_max_chars == 900


def test_cut_at_boundary_prefers_sentence_and_line_boundaries():
    from summariser import cut_at_boundary
    text = ("First sentence. Second sentence! Third sentence?\nFourth line continues here with more words " * 30)
    out = cut_at_boundary(text, 1500)
    assert len(out) <= 1500 and out.endswith(" [...]")
    assert out[:-len(" [...]")].rstrip().endswith((".", "!", "?", "\n")) or "\n" not in text  # boundary cut, not mid-word when a boundary exists
    no_boundaries = "x" * 5000
    out = cut_at_boundary(no_boundaries, 1500)
    assert len(out) == 1500 and out.endswith(" [...]")
