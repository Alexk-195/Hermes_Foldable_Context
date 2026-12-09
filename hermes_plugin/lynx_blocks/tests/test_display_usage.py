# @file_purpose Tests of ticket 1130: LynxBlocksEngine.display_usage, the status bar context figure from the rendered request (last response plus rendered delta)
# @keywords test_display_usage display_usage status bar provider_usage_plus_estimate fold drop drop right after FLD unregistered rows rendered estimate
import pytest

pytest.importorskip("agent.context_engine")

from test_engine import Host, ids_in
from test_notices_hermes import fill, make, respond

SOURCE = "provider_usage_plus_estimate"


def test_none_without_a_response():
    eng = make()
    host = Host(eng)
    fill(host)
    assert eng.display_usage(host.conv.rows) is None
    host.request()  # a request alone is not a response
    assert eng.display_usage(host.conv.rows) is None


def test_none_without_a_session():
    eng = make()
    eng.session_id = None
    assert eng.display_usage([]) is None


def test_equals_the_provider_figure_right_after_a_response():
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)
    assert eng.display_usage(host.conv.rows) == (700, SOURCE)


def test_new_raw_rows_count_as_rendered_estimate_only():
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)
    host.conv.call(result="z" * 400)  # appended after the response, not registered yet
    used, source = eng.display_usage(host.conv.rows)
    assert source == SOURCE
    assert 700 + 100 <= used <= 700 + 130  # 400 chars of result at 4 chars per token, plus call text and tags
    # once select_context registered them, the same rows are counted from the frontier, not twice
    host.request()
    again, _ = eng.display_usage(host.conv.rows)
    assert abs(again - used) <= 10


def test_drops_right_after_a_fold_within_the_turn():
    eng = make(keep_pairs=1)
    host = Host(eng)
    fill(host, pairs=6, size=500)
    respond(eng, host, 1500)
    before, _ = eng.display_usage(host.conv.rows)
    ids = ids_in(host.request())
    assert "applied" in host.tool("FLD %s..%s done with the reads" % (ids[2], ids[7]))
    after, source = eng.display_usage(host.conv.rows)
    assert source == SOURCE
    assert after < before - 300  # the folded results are not part of the next request any more


def test_never_raises(monkeypatch):
    eng = make()
    host = Host(eng)
    fill(host)
    respond(eng, host, 700)

    def boom(*a, **k):
        raise RuntimeError("db gone")

    monkeypatch.setattr(type(eng.store()), "fill_chars", boom)
    assert eng.display_usage(host.conv.rows) is None
