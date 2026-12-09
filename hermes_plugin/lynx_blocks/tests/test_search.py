# @file_purpose Tests of SRC (ticket 1110): FTS5 index on write and backfill, AND/OR fallback, invalid syntax, ranking, forget-wins, in-context marking, LOD of hits across sessions, ops log, settings
# @keywords test_search SRC blocks_fts index_pending unindexed_count run_search analyse forgotten authorised_by bm25 snippet identifier tier OR fallback invalid syntax max_hits summary_chars cross-session LOD
import sqlite3

import pytest

import search
from block_id import encode as E
from context_ops_tool import EngineConfig, run_context_ops, tool_description
from conv_helpers import Conv, real_user
from ops_parser import SRC_MAX_LINES, SrcOp, parse_ops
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
    assert parse_ops("SRC s=bogus x")[0].message.endswith("(usage: SRC [s=here] <query>)")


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
    from engine import SYSTEM_PROMPT_BLOCK
    assert "SRC searches all stored blocks, also folded and dropped ones" in SYSTEM_PROMPT_BLOCK
    assert DEFAULTS["search"] == {"max_hits": 10, "summary_chars": 300}
    monkeypatch.setenv("LYNX_BLOCKS_SEARCH_MAX_HITS", "3")
    monkeypatch.setenv("LYNX_BLOCKS_SEARCH_SUMMARY_CHARS", "99")
    assert load_settings()["search"] == {"max_hits": 3, "summary_chars": 99}
    cfg = EngineConfig.from_env()
    assert (cfg.search_max_hits, cfg.search_summary_chars) == (3, 99)
