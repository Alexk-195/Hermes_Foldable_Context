# @file_purpose Engine level tests of ticket 1025 (need Hermes): select_context starts the background abstracts without waiting, abstract usage rows with purpose lynx_blocks.abstract, switch off, emergency summaries and fallback stubs use abstracts
# @keywords test_abstracts_engine select_context _kick_abstracts abstract_worker wait_idle usage source abstract emergency summary input abstract stub fallback abstract_enabled
import threading
import time
import types

import pytest

pytest.importorskip("agent.context_engine")

import abstracts
from context_ops_tool import EngineConfig
from conv_helpers import Conv
from engine import LynxBlocksEngine

SID = "20261208_000000_ab"


@pytest.fixture(autouse=True)
def _stop_workers():
    yield
    abstracts.stop_all()


def conv(size=7000, pairs=2):
    c = Conv()
    c.user("TASK: refactor src/engine.py")
    for t in range(2):
        c.user("turn %d" % t)
        for p in range(pairs):
            c.call("read_file", {"path": "src/m_%d_%d.py" % (t, p)}, result='"""doc"""\n' + "x = 1\n" * (size // 6))
        c.assistant("done %d" % t)
    for i in range(3):
        c.user("recent %d" % i)
        c.assistant("ok %d" % i)
    c.user("current question")
    return c


class Llm:
    def __init__(self, gate=None):
        self.purposes, self.gate = [], gate

    def complete(self, messages, **kw):
        self.purposes.append(kw["purpose"])
        if self.gate is not None:
            self.gate.wait(10)
        text = "abstract of a large read" if kw["purpose"] == "lynx_blocks.abstract" else "SUMMARY of the turn"
        return types.SimpleNamespace(text=text, usage=types.SimpleNamespace(input_tokens=555, cache_read_tokens=0, cache_write_tokens=0))


def make(llm=None, summariser=None, window=100000, **kw):
    eng = LynxBlocksEngine(config=EngineConfig(emergency_in_loop=False, **kw), llm=llm, summariser=summariser)
    eng.bind_session_state(session_db=object(), session_id=SID)
    eng.update_model("test/model", window)
    return eng


def start(eng, c):
    return eng.select_context(c.request(), conversation_messages=c.rows)


def test_select_context_starts_abstracts_without_waiting_for_the_model():
    gate = threading.Event()
    llm = Llm(gate)
    eng = make(llm)
    c = conv()
    t0 = time.monotonic()
    assert start(eng, c) is not None
    assert time.monotonic() - t0 < 2.0  # the request does not wait for the model calls
    store = eng.store()
    assert store.conn.execute("SELECT COUNT(*) FROM blocks WHERE kind = 'abstract'").fetchone()[0] == 0
    other = type(store)(store.db_path)  # no write lock is held while the model works
    other.conn.execute("PRAGMA busy_timeout = 300")
    other.log_usage(SID, 99, 1, 0, 0, 1)
    gate.set()
    assert eng.abstract_worker().wait_idle(10)
    rows = store.conn.execute("SELECT b.id FROM blocks b WHERE kind = 'abstract'").fetchall()
    assert len(rows) == 4  # one per large tool result
    assert set(llm.purposes) == {"lynx_blocks.abstract"}
    usage = store.conn.execute("SELECT source, prompt_tokens FROM usage WHERE source = 'abstract'").fetchall()
    assert len(usage) == 4 and all(r["prompt_tokens"] == 555 for r in usage)
    # the rendered context is unchanged by the abstracts: same frontier, no abstract node in it
    again = start(eng, c)
    assert all("abstract of a large read" not in str(m.get("content")) for m in again)


def test_small_leaves_and_disabled_setting_make_no_abstract():
    llm = Llm()
    eng = make(llm, abstract_enabled=False)
    start(eng, conv())
    assert llm.purposes == []
    llm2 = Llm()
    eng2 = make(llm2, abstract_min_chars=50000)
    eng2.session_id = "other"
    start(eng2, conv())
    eng2.abstract_worker().wait_idle(5)
    assert llm2.purposes == []


def test_no_llm_no_abstracts_and_no_error():
    eng = make(None)
    assert start(eng, conv()) is not None
    assert eng.store().conn.execute("SELECT COUNT(*) FROM blocks WHERE kind = 'abstract'").fetchone()[0] == 0


def test_failing_model_does_not_disturb_the_request():
    class Bad:
        def complete(self, messages, **kw):
            raise RuntimeError("provider down")

    eng = make(Bad())
    assert start(eng, conv()) is not None
    assert eng.abstract_worker().wait_idle(10)
    assert eng.store().conn.execute("SELECT COUNT(*) FROM blocks WHERE kind = 'abstract'").fetchone()[0] == 0


def test_emergency_summary_gets_the_abstract_as_input():
    seen = []

    def summariser(context, texts, focus, timeout=None):
        seen.append(texts)
        return "SUMMARY of the section"

    eng = make(Llm(), summariser=summariser)
    c = conv()
    start(eng, c)
    assert eng.abstract_worker().wait_idle(10)
    out = eng.compress(c.rows, bypass_cooldown=True)
    assert any("SUMMARY of the section" in str(r["content"]) for r in out)
    flat = [t for texts in seen for t in texts]
    assert any("abstract of a large read" in t and "abstract of a block of" in t for t in flat)
    assert all(len(t) < 2000 for t in flat if "abstract of a large read" in t)


def test_emergency_summary_without_abstracts_still_gets_the_full_text():
    seen = []
    eng = make(None, summariser=lambda c_, texts, f, timeout=None: seen.append(texts) or "SUMMARY")
    c = conv()
    start(eng, c)
    eng.compress(c.rows, bypass_cooldown=True)
    assert any(len(t) > 6000 for texts in seen for t in texts)


def test_fallback_stub_without_summariser_lists_the_abstracts():
    eng = make(Llm(), emergency_summaries=False)
    c = conv()
    start(eng, c)
    assert eng.abstract_worker().wait_idle(10)
    out = eng.compress(c.rows, bypass_cooldown=True)
    text = "\n".join(str(r["content"]) for r in out)
    assert "no summary; contents:" in text and "read_file src/m_0_0.py: abstract of a large read" in text


def test_notice_candidates_show_the_abstract():
    import notices
    eng = make(Llm())
    c = conv()
    start(eng, c)
    assert eng.abstract_worker().wait_idle(10)
    cands = notices.candidates(eng.store(), SID, eng.config)
    assert cands and any("abstract of a large read" in first for _, _, first in cands)
