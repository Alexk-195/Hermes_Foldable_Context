# @file_purpose Tests of SRC (tickets 1110, 1120): FTS5 index on write and backfill, AND/OR fallback, invalid syntax, ranking, forget-wins, in-context marking, LOD of hits across sessions, ops log, settings, time bounds (since/until, listing mode, now:/range: lines)
# @keywords test_search SRC blocks_fts index_pending unindexed_count run_search analyse forgotten authorised_by bm25 snippet identifier tier OR fallback invalid syntax max_hits summary_chars cross-session LOD since until today yesterday relative dates listing mode now range
import importlib.util
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

import search
from block_id import encode as E
from context_ops_tool import EngineConfig, run_context_ops, tool_description
from conv_helpers import Conv, real_user
from ops_parser import SRC_MAX_LINES, LineError, SrcOp, parse_ops
from settings import DEFAULTS, load_settings
from tree_ops import apply_ops
from tree_store import Leaf, Store


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def reg(store, session, texts, role="user", tag=None):
    tag = tag or "u"
    return store.register_leaves(session, [Leaf(role, t, "%s-%s-%d" % (session, tag, i)) for i, t in enumerate(texts)])


def src(store, query, session="S", **kw):
    res = apply_ops(store, session, parse_ops("SRC " + query), **kw)
    assert len(res) == 1
    return res[0]


def hit_ids(res):
    return [line.split()[0] for line in (res.content or "").splitlines() if line.startswith("B-")]


def indexed(store):
    return {r[0] for r in store.conn.execute("SELECT rowid FROM blocks_fts")}


# ------------------------------------------------------------------ indexing

def test_blocks_are_indexed_when_written(store):
    ids = reg(store, "S", ["alpha text", "beta text"])
    assert indexed(store) == set(ids)
    fold = apply_ops(store, "S", parse_ops("FLD %s stub gamma" % E(ids[0])))[0]
    assert fold.new_block in indexed(store)
    a = store.add_abstract("S", ids[1], "abstract delta")
    assert a in indexed(store)
    lod = apply_ops(store, "S", parse_ops("LOD %s" % E(fold.new_block)))[0]
    assert lod.new_block not in indexed(store)  # loaded copies are not indexed


def test_migration_fills_an_old_database_in_batches(lynx_blocks_db):
    s = Store()
    ids = reg(s, "S", ["text %d wezterm" % i for i in range(25)])
    s.close()
    raw = sqlite3.connect(str(lynx_blocks_db))
    raw.execute("DROP TABLE blocks_fts")  # a database from before ticket 1110
    raw.close()
    s = Store()
    assert s.unindexed_count() == 25 and indexed(s) == set()
    assert s.index_pending(budget=0) == 0  # no time, nothing done, nothing broken
    import tree_store
    old = tree_store.INDEX_BATCH_CHARS
    tree_store.INDEX_BATCH_CHARS = 100  # several small transactions
    try:
        assert s.index_pending(budget=30) == 25
    finally:
        tree_store.INDEX_BATCH_CHARS = old
    assert indexed(s) == set(ids) and s.unindexed_count() == 0
    assert s.index_pending() == 0  # idempotent, resumable
    s.close()
    s = Store()  # reopening an already migrated database changes nothing
    assert s.unindexed_count() == 0


def test_src_indexes_missing_blocks_first(lynx_blocks_db):
    s = Store()
    reg(s, "S", ["the wezterm config"])
    s.close()
    raw = sqlite3.connect(str(lynx_blocks_db))
    raw.execute("DROP TABLE blocks_fts")
    raw.close()
    s = Store()
    assert hit_ids(src(s, "wezterm"))  # the lazy migration ran before the search


def test_unreadable_file_does_not_stop_the_backfill(lynx_blocks_db):
    s = Store()
    ids = reg(s, "S", ["one", "two", "three"])
    s.close()
    raw = sqlite3.connect(str(lynx_blocks_db))
    raw.execute("DROP TABLE blocks_fts")
    raw.close()
    s = Store()
    s.block_path(ids[1]).chmod(0o644)
    s.block_path(ids[1]).unlink()
    assert s.index_pending(budget=5) == 2 and s.unindexed_count() == 0


# ------------------------------------------------------------------ query

def test_and_then_or_fallback(store):
    reg(store, "S", ["emergency fold of the context", "a fold alone", "emergency only"])
    both = src(store, "emergency fold")
    assert len(hit_ids(both)) == 1 and "(OR)" not in both.content
    either = src(store, "fold zebra")
    assert len(hit_ids(either)) == 2 and "(OR)" in either.content and either.reason == "2 hits (OR)"
    none = src(store, "zebra giraffe")
    assert none.status == "applied" and hit_ids(none) == [] and "no hits" in none.content and none.reason == "0 hits"


@pytest.mark.parametrize("query", ['"unterminated', 'foo( "x"', 'a: "x"', '"x" AND', 'x* *', 'NEAR("a" "b" 1'])
def test_invalid_fts_syntax_is_a_rejected_line(store, query):
    reg(store, "S", ["some text"])
    res = src(store, query)
    assert res.status == "rejected" and "invalid search syntax" in res.reason


def test_plain_words_with_syntax_characters_are_safe(store):
    ids = reg(store, "S", ["call foo(bar) with a:b and -dash; see C++ notes"])
    for q in ["foo(bar)", "a:b", "-dash", "C++ notes", "AND OR NOT", "x'y"]:
        assert src(store, q).status == "applied", q
    assert hit_ids(src(store, "foo(bar)")) == [E(ids[0])]


def test_user_syntax_is_passed_through(store):
    ids = reg(store, "S", ["the quick brown fox", "brown quick fox", "folding stuff"])
    assert hit_ids(src(store, '"quick brown"')) == [E(ids[0])]
    assert hit_ids(src(store, "fold*")) == [E(ids[2])]


def test_query_limits(store):
    reg(store, "S", ["x"])
    assert src(store, "").status == "rejected"
    assert src(store, "-- ..").status == "rejected"  # no searchable word
    long = parse_ops("SRC " + "a" * 201)[0]
    assert "limit 200" in long.message
    ops = parse_ops("\n".join("SRC word%d" % i for i in range(SRC_MAX_LINES + 1)))
    assert [isinstance(o, SrcOp) for o in ops] == [True] * SRC_MAX_LINES + [False]
    assert "at most 3 SRC lines" in ops[-1].message
    assert parse_ops("SRC s=bogus x")[0].message.endswith("(usage: SRC [s=here|all] [since=<when>] [until=<when>] <query>)")


def test_scope_here(store):
    a = reg(store, "S", ["shared word apple"], tag="a")[0]
    b = reg(store, "T", ["shared word apple"], tag="b")[0]
    both = src(store, "apple")
    assert set(hit_ids(both)) == {E(a), E(b)}
    only = src(store, "s=here apple")
    assert hit_ids(only) == [E(a)] and "this session" in only.content


# ------------------------------------------------------------------ ranking and result lines

def test_exact_identifier_ranks_first(store):
    texts = ["contexts ops folding is short",  # stemmed/split match, short document: bm25 would prefer it
             "x " * 30 + "the tool context_ops is called here " + "y " * 30,
             "context only; other ops"]
    ids = reg(store, "S", texts)
    assert hit_ids(src(store, "context_ops"))[0] == E(ids[1])
    ids2 = reg(store, "S", ["call fold_for_request now", "fold for request in general words"], tag="v")
    assert hit_ids(src(store, "fold_for_request"))[0] == E(ids2[0])
    assert E(ids2[0]) in hit_ids(src(store, "request"))  # the parts of the identifier are findable too


def test_hit_line_summary_snippet_and_marks(store):
    long = "needle " + "filler " * 100
    ids = reg(store, "S", ["short needle text", long])
    apply_ops(store, "S", parse_ops("FLD %s stub about needle topic" % E(ids[0])))
    a = store.add_abstract("S", ids[1], "ABSTRACT of the long block")
    res = src(store, "needle", search_summary_chars=40)
    lines = {l.split()[0]: l for l in res.content.splitlines() if l.startswith("B-")}
    fold = [b for b in lines if b not in (E(ids[0]), E(ids[1]))][0]
    assert "fold/visible" in lines[fold] and "stub about needle topic" in lines[fold] and "(in context)" in lines[fold]
    assert "leaf/folded" in lines[E(ids[0])] and "(LOD %s to load)" % E(ids[0]) in lines[E(ids[0])]
    # the abstract's hit is shown as its leaf, with the abstract as summary
    assert E(a) not in lines and "ABSTRACT of the long block" in lines[E(ids[1])]
    assert "here 20" in lines[E(ids[1])] and "chars" in lines[E(ids[1])]
    assert "«needle»" in lines[E(ids[1])] and "(in context)" in lines[E(ids[1])]
    assert res.content.rstrip().splitlines()[-1].startswith("Load a hit with `LOD B-x`")
    assert all(len(l.split("  | match:")[0]) < 140 for l in lines.values())  # summary_chars is respected


def test_summary_falls_back_to_headline(store):
    ids = reg(store, "S", ["\n\n{ \nHeadline of the leaf about quokka\nmore"])
    assert "Headline of the leaf about quokka" in src(store, "quokka").content


def test_max_hits(store):
    reg(store, "S", ["pear %d" % i for i in range(15)])
    res = src(store, "pear", search_max_hits=4)
    assert len(hit_ids(res)) == 4 and "showing 4 of 15" in res.content


# ------------------------------------------------------------------ dropped on user request

def test_user_dropped_block_is_found_marked_and_loadable(store):
    ids = reg(store, "S", ["task", "secret password hunter2 in a leaf", "other note"])
    user = ids[0]
    apply_ops(store, "S", parse_ops("DRP %s u=%s" % (E(ids[1]), E(user))), is_real_user={user})
    out = src(store, "hunter2")
    assert hit_ids(out) == [E(ids[1])] and "hunter2" in out.content
    assert "(dropped on user request; LOD %s to load)" % E(ids[1]) in out.content
    lod = apply_ops(store, "S", parse_ops("LOD %s" % E(ids[1])), loaded_to_frontier=False)[0]
    assert lod.status == "applied" and "hunter2" in lod.content  # u= is only a record, LOD works


# ------------------------------------------------------------------ LOD of hits, log, frontier

def test_lod_of_a_hit_round_trip_and_cross_session(store):
    old = reg(store, "OLD", ["important finding about PyYAML versions"], tag="o")[0]
    mine = reg(store, "S", ["current work"], tag="m")
    res = src(store, "PyYAML")
    assert hit_ids(res) == [E(old)] and "other 20" in res.content and "(LOD %s to load)" % E(old) in res.content
    lod = apply_ops(store, "S", parse_ops("LOD %s" % hit_ids(res)[0]), loaded_to_frontier=False)[0]
    assert lod.status == "applied" and "important finding about PyYAML versions" in lod.content
    assert store.info(lod.new_block)["kind"] == "loaded" and store.targets(lod.new_block, "loaded_from") == [old]
    assert store.frontier("S") == mine  # the original stays in its session


def test_src_is_logged_and_leaves_the_frontier_alone(store):
    ids = reg(store, "S", ["one banana", "two banana"])
    before = (store.frontier("S"), store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0],
              store.conn.execute("SELECT COUNT(*) FROM block_state").fetchone()[0],
              store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0])
    res = src(store, "banana")
    after = (store.frontier("S"), store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0],
             store.conn.execute("SELECT COUNT(*) FROM block_state").fetchone()[0],
             store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0])
    assert before == after and store.frontier("S") == ids
    op = store.op_log("S")[-1]
    assert (op["code"], op["raw"], op["reason"], op["result"]) == ("SRC", "SRC banana", "2 hits", "applied")
    bad = src(store, '"x')
    op = store.op_log("S")[-1]
    assert op["code"] == "ERR" or op["result"] == "rejected"
    assert res.op_id == store.op_log("S")[-2]["op_id"]


def test_run_context_ops_delivers_the_hits_in_the_tool_result(store):
    conv = Conv()
    conv.user("task")
    conv.user("remember the dragonfruit recipe")
    conv.assistant("ok")
    conv.user("now")
    cfg = EngineConfig()
    out = run_context_ops(store, "S", {"ops": "SRC s=here dragonfruit"}, conv.clones(), config=cfg, is_real_user_msg=real_user)
    assert "context_ops: 1 applied, 0 rejected" in out and "line 1 SRC applied: 1 hit" in out
    assert "dragonfruit recipe" in out and "(in context)" in out
    assert "fill:" in out


def test_tool_text_and_settings(monkeypatch, tmp_path):
    assert "SRC" in tool_description("tools_only")
    if importlib.util.find_spec("agent") is not None:  # engine.py needs Hermes; the pure suite checks the rest
        from engine import SYSTEM_PROMPT_BLOCK
        assert "SRC searches all stored blocks, also folded and dropped ones" in SYSTEM_PROMPT_BLOCK
    assert DEFAULTS["search"] == {"max_hits": 10, "summary_chars": 300}
    monkeypatch.setenv("LYNX_BLOCKS_SEARCH_MAX_HITS", "3")
    monkeypatch.setenv("LYNX_BLOCKS_SEARCH_SUMMARY_CHARS", "99")
    assert load_settings()["search"] == {"max_hits": 3, "summary_chars": 99}
    cfg = EngineConfig.from_env()
    assert (cfg.search_max_hits, cfg.search_summary_chars) == (3, 99)


# ------------------------------------------------------------------ time range (ticket 1120)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400.0


@pytest.fixture
def utc_clock(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    state = {"now": NOW}
    monkeypatch.setattr(time, "time", lambda: state["now"])
    yield state
    time.tzset()


@pytest.fixture
def berlin_clock(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    time.tzset()


def test_until_day_end_on_dst_days(berlin_clock):
    for day, hours in (("2026-10-25", 25), ("2026-03-29", 23), ("2026-12-05", 24)):
        op = parse_ops("SRC until=%s q" % day, now=NOW)[0]
        y, m, d = map(int, day.split("-"))
        start = datetime(y, m, d).timestamp()
        assert op.until == pytest.approx(start + hours * 3600 - 0.001)
        assert datetime.fromtimestamp(op.until + 0.001) == datetime(y, m, d) + timedelta(days=1)


def src_at(store, query, now, session="S", **kw):
    kw.setdefault("now", now)
    res = apply_ops(store, session, parse_ops("SRC " + query, now=now), **kw)
    assert len(res) == 1
    return res[0]


def reg_at(store, monkeypatch, session, texts, when, tag=None):
    monkeypatch.setattr(time, "time", lambda: when)
    return reg(store, session, texts, tag=tag)


def three_ages(store, monkeypatch):
    old = reg_at(store, monkeypatch, "S", ["wezterm config backup"], NOW - 10 * DAY, tag="old")[0]
    mid = reg_at(store, monkeypatch, "S", ["wezterm config tweak"], NOW - 2 * DAY, tag="mid")[0]
    new = reg_at(store, monkeypatch, "S", ["wezterm config today"], NOW, tag="new")[0]
    monkeypatch.setattr(time, "time", lambda: NOW)
    return old, mid, new


def test_parse_time_bounds(utc_clock):
    op = parse_ops("SRC since=2026-12-01 until=2026-12-04 q", now=NOW)[0]
    assert isinstance(op, SrcOp) and op.query == "q"
    assert op.since == datetime(2026, 12, 1).timestamp()
    assert op.until == datetime(2026, 12, 5).timestamp() - 0.001
    assert (op.since_raw, op.until_raw) == ("2026-12-01", "2026-12-04")
    reordered = parse_ops("SRC until=2026-12-04 s=here since=2026-12-01 q", now=NOW)[0]
    assert reordered.here and reordered.since is not None and reordered.until is not None
    one = parse_ops("SRC since=2026-12-01 q", now=NOW)[0]
    assert one.since is not None and one.until is None
    assert parse_ops("SRC until=2026-12-01 q", now=NOW)[0].until is not None
    rel = parse_ops("SRC since=2d until=12h q", now=NOW)[0]
    assert rel.since == NOW - 2 * DAY and rel.until == NOW - 12 * 3600
    week = parse_ops("SRC since=1w q", now=NOW)[0]
    assert week.since == NOW - 7 * DAY
    today = parse_ops("SRC since=TODAY q", now=NOW)[0]
    assert today.since == datetime(2026, 12, 5).timestamp()
    until_today = parse_ops("SRC until=today q", now=NOW)[0]
    assert until_today.until == datetime(2026, 12, 6).timestamp() - 0.001
    yest = parse_ops("SRC since=Yesterday q", now=NOW)[0]
    assert yest.since == datetime(2026, 12, 4).timestamp()
    listing = parse_ops("SRC since=7d", now=NOW)[0]
    assert isinstance(listing, SrcOp) and listing.query == ""
    plain = parse_ops("SRC since 7d wezterm", now=NOW)[0]  # 'since' without '=' is the query
    assert plain.query == "since 7d wezterm" and plain.since is None
    late = parse_ops("SRC wezterm since=7d", now=NOW)[0]  # fields after the query text are query text
    assert late.query == "wezterm since=7d" and late.since is None
    single = parse_ops("SRC c=5", now=NOW)[0]  # only s/since/until are fields (ticket 1110)
    assert single.query == "c=5" and single.since is None and not single.here
    long_q = parse_ops("SRC since=7d " + "a" * 200, now=NOW)[0]
    assert isinstance(long_q, SrcOp) and len(long_q.query) == 200
    too_long = parse_ops("SRC since=7d " + "a" * 201, now=NOW)[0]
    assert "limit 200" in too_long.message
    assert "duplicate field since" in parse_ops("SRC since=1d since=2d q", now=NOW)[0].message
    assert "not a real date" in parse_ops("SRC until=2026-02-30 q", now=NOW)[0].message
    assert "not a real date" in parse_ops("SRC until=2026-13-01 q", now=NOW)[0].message
    assert "since is after until" in parse_ops("SRC since=2026-12-01 until=2026-11-01 q", now=NOW)[0].message
    assert "not a date" in parse_ops("SRC since=3x q", now=NOW)[0].message
    assert "until= needs a value" in parse_ops("SRC until=", now=NOW)[0].message
    assert "s= takes here or all" in parse_ops("SRC s=elsewhere q", now=NOW)[0].message
    assert isinstance(parse_ops("SRC", now=NOW)[0], LineError)  # a completely empty SRC stays rejected
    assert isinstance(parse_ops("SRC zebra", now=NOW)[0], SrcOp)


def test_src_time_filter(utc_clock, store, monkeypatch):
    old, mid, new = three_ages(store, monkeypatch)
    res = src_at(store, "since=7d wezterm", NOW)
    assert set(hit_ids(res)) == {E(mid), E(new)}
    res = src_at(store, "since=2026-12-01 until=2026-12-03 wezterm", NOW)
    assert hit_ids(res) == [E(mid)]
    res = src_at(store, "until=2026-11-30 wezterm", NOW)
    assert hit_ids(res) == [E(old)]
    res = src_at(store, "until=yesterday wezterm", NOW)
    assert set(hit_ids(res)) == {E(old), E(mid)}
    res = src_at(store, "since=today wezterm", NOW)
    assert hit_ids(res) == [E(new)]
    res = src_at(store, "s=here since=7d wezterm", NOW)
    assert set(hit_ids(res)) == {E(mid), E(new)}
    res = src_at(store, "wezterm", NOW)
    assert res.content.startswith("now: 2026-12-05 12:00 (UTC)") and "range: " not in res.content
    bounded = src_at(store, "since=7d wezterm", NOW)
    assert bounded.content.startswith("now: 2026-12-05 12:00 (UTC)") and "range: 2026-11-28 12:00 .. now" in bounded.content
    full = src_at(store, "wezterm", NOW)
    assert [h for h in hit_ids(full) if h in hit_ids(bounded)] == hit_ids(bounded)  # ranking unchanged
    op = [o for o in store.op_log("S") if o["raw"].startswith("SRC since=7d")][-1]
    assert op["raw"] == "SRC since=7d wezterm" and op["reason"] == "2 hits range: 2026-11-28 12:00 .. now"


def test_src_bounds_or_fallback(utc_clock, store, monkeypatch):
    old, mid, new = three_ages(store, monkeypatch)
    res = src_at(store, "since=7d wezterm zebra", NOW)
    assert "(OR)" in res.content and set(hit_ids(res)) == {E(mid), E(new)} and "2 hits (OR)" in res.reason
    res = src_at(store, "since=7d zebra giraffe", NOW)
    assert hit_ids(res) == [] and "0 hits" in res.reason


def test_src_day_boundary_counts_whole_days(utc_clock, store, monkeypatch):
    late = reg_at(store, monkeypatch, "S", ["wezterm late night"], datetime(2026, 12, 4, 23, 30, tzinfo=timezone.utc).timestamp(), tag="late")[0]
    early = reg_at(store, monkeypatch, "S", ["wezterm early bird"], datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc).timestamp(), tag="early")[0]
    monkeypatch.setattr(time, "time", lambda: NOW)
    assert hit_ids(src_at(store, "until=2026-12-04 wezterm", NOW)) == [E(late)]
    assert set(hit_ids(src_at(store, "since=2026-12-05 wezterm", NOW))) == {E(early)}


def test_src_abstract_hits_use_the_leaf_time(utc_clock, store, monkeypatch):
    old = reg_at(store, monkeypatch, "S", ["plain leaf body"], NOW - 30 * DAY, tag="leaf")[0]
    monkeypatch.setattr(time, "time", lambda: NOW)
    store.add_abstract("S", old, "quantumworm abstract of the old block")
    res = src_at(store, "since=7d quantumworm", NOW)
    assert hit_ids(res) == []
    res = src_at(store, "since=60d quantumworm", NOW)
    assert hit_ids(res) == [E(old)]


def test_src_fold_carries_the_fold_time(utc_clock, store, monkeypatch):
    old = reg_at(store, monkeypatch, "S", ["ancient wezterm saga"], NOW - 30 * DAY, tag="saga")[0]
    monkeypatch.setattr(time, "time", lambda: NOW)
    fold = apply_ops(store, "S", parse_ops("FLD %s stub quantumstub" % E(old), now=NOW), now=NOW)[0].new_block
    assert E(fold) in hit_ids(src_at(store, "since=7d quantumstub", NOW))
    assert hit_ids(src_at(store, "until=2026-11-01 quantumstub", NOW)) == []


def test_src_listing_mode(utc_clock, store, monkeypatch):
    old, mid, new = three_ages(store, monkeypatch)
    monkeypatch.setattr(time, "time", lambda: NOW)
    fold = apply_ops(store, "S", parse_ops("FLD %s stub foldlisted" % E(old), now=NOW), now=NOW)[0].new_block
    shared = reg_at(store, monkeypatch, "T", ["wezterm shared listing copy"], NOW, tag="shared")[0]
    apply_ops(store, "S", parse_ops("LOD %s" % E(shared), now=NOW), now=NOW)  # loads it into S: a loaded copy
    loaded_ids = [r[0] for r in store.conn.execute("SELECT id FROM blocks WHERE kind = 'loaded'")]
    assert loaded_ids
    store.add_abstract("S", old, "listable exclusion wormhole")
    res = src_at(store, "since=60d", NOW)
    ids = hit_ids(res)
    id_of = {E(r[0]): r[0] for r in store.conn.execute("SELECT id FROM blocks")}
    assert [id_of[n] for n in ids] == sorted([id_of[n] for n in ids], reverse=True)  # newest first
    assert E(new) in ids and E(old) in ids and E(fold) in ids and E(shared) in ids
    for lid in loaded_ids:
        assert E(lid) not in ids
    kinds = [r[0] for r in store.conn.execute("SELECT kind FROM blocks WHERE id IN (%s)" % ",".join(str(id_of[n]) for n in ids))]
    assert "abstract" not in kinds and "loaded" not in kinds
    assert "| match:" not in res.content and "newest first" in res.content
    capped = src_at(store, "since=365d", NOW, search_max_hits=2)
    assert len(hit_ids(capped)) == 2
    mine = src_at(store, "since=60d s=here", NOW, session="T")
    assert E(shared) in hit_ids(mine) and E(new) not in hit_ids(mine)


def test_src_narrow_range_does_not_starve_the_pool(utc_clock, store, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW - 30 * DAY)
    reg(store, "S", ["uniqueneedle old %d" % i for i in range(210)])
    monkeypatch.setattr(time, "time", lambda: NOW)
    new1 = reg(store, "S", ["uniqueneedle recent one"], tag="one")[0]
    new2 = reg(store, "S", ["uniqueneedle recent two"], tag="two")[0]
    res = src_at(store, "since=7d uniqueneedle", NOW)
    assert set(hit_ids(res)) == {E(new1), E(new2)}
