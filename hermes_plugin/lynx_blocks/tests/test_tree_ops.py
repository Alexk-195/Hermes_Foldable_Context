# @file_purpose Tests of tree_ops: FLD LOD DRP SUM applied and rejected, group folds, ranges in frontier order, protection, tool pairs, size limits, tree walk, frontier history
# @keywords test_tree_ops pytest apply_ops FLD LOD DRP SUM group fold range frontier order protected tool pair summariser LOD size limit room authorised_by walk_leaves frontier_at rebuild ops log
import json

import pytest

import block_id
import tree_ops
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops, format_results
from tree_store import Leaf, Store


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def leaves(store, session, n, prefix="msg", role="user", start=0):
    return store.register_leaves(session, [Leaf(role, "%s %d %s" % (prefix, i, "x" * 40), "%s-%s-%d" % (session, prefix, i))
                                           for i in range(start, start + n)])


def run(store, text, session="S", **kw):
    return apply_ops(store, session, parse_ops(text), **kw)


def ok(store, text, **kw):
    res = run(store, text, **kw)
    assert [r.status for r in res] == ["applied"] * len(res), format_results(res)
    return res


def rej(store, text, fragment, **kw):
    res = run(store, text, **kw)
    assert len(res) == 1 and res[0].status == "rejected", format_results(res)
    assert fragment in res[0].reason, res[0].reason
    return res[0]


def shorten(context, replace, focus):
    return "short summary " + focus


# ------------------------------------------------------------------ FLD

def test_fold_single_list_range_and_render(store):
    ids = leaves(store, "S", 8)
    r, = ok(store, "FLD %s only one" % E(ids[0]))
    assert store.frontier("S") == [r.new_block] + ids[1:]
    assert store.render("S")[0].text == "[%s = FLD %s] only one" % (E(r.new_block), E(ids[0]))
    r2, = ok(store, "FLD %s,%s,%s two three" % (E(ids[5]), E(ids[1]), E(ids[3])))  # list: node at first position
    assert store.frontier("S") == [r.new_block, r2.new_block, ids[2], ids[4], ids[6], ids[7]]
    assert store.render("S")[1].text == "[%s = FLD %s,%s,%s] two three" % (E(r2.new_block), E(ids[1]), E(ids[3]), E(ids[5]))
    r3, = ok(store, "FLD %s..%s many" % (E(ids[2]), E(ids[7])))  # range in frontier order, crosses the earlier fold
    assert store.frontier("S") == [r.new_block, r2.new_block, r3.new_block]
    assert store.targets(r3.new_block, "fold") == [ids[2], ids[4], ids[6], ids[7]]
    assert store.info(ids[2])["state"] == "folded" and store.info(ids[2])["node"] == r3.new_block
    assert store.render("S")[2].text.startswith("[%s = FLD %s,%s,%s,%s] many" % (E(r3.new_block), *[E(i) for i in (ids[2], ids[4], ids[6], ids[7])]))
    big = ok(store, "FLD %s..%s all" % (E(r.new_block), E(r3.new_block)))[0]  # group fold of stubs
    assert store.frontier("S") == [big.new_block]
    assert store.render("S")[0].text == "[%s = FLD %s,%s,%s] all" % (E(big.new_block), E(r.new_block), E(r2.new_block), E(r3.new_block))


def test_range_resolves_in_frontier_order_with_foreign_blocks_between(store):
    a = leaves(store, "A", 2, "a")
    leaves(store, "B", 3, "b")  # numbers between the blocks of session A
    c = leaves(store, "A", 2, "c")
    assert c[0] - a[-1] > 1
    r, = ok(store, "FLD %s..%s mine" % (E(a[0]), E(c[1])), session="A")
    assert store.targets(r.new_block, "fold") == a + c  # only session A's frontier nodes
    assert store.frontier("B") == [b for b in store.frontier("B")] and len(store.frontier("B")) == 3


def test_range_errors_and_max_ids_after_resolution(store):
    ids = leaves(store, "S", 6)
    rej(store, "FLD %s..%s s" % (E(ids[4]), E(ids[1])), "comes before")
    rej(store, "FLD %s..%s s" % (E(ids[1]), E(ids[4] + 50)), "not in the current context")
    rej(store, "FLD %s..%s s" % (E(ids[1]), E(ids[4])), "limit 2", max_ids=2)  # 4 blocks after resolution
    other = leaves(store, "O", 1, "o")
    rej(store, "FLD %s..%s s" % (E(ids[0]), E(other[0])), "not in the current context")
    assert apply_ops(store, "S", parse_ops("FLD %s..%s s" % (E(ids[0]), E(ids[1]))), max_ids=2)[0].status == "applied"


def test_fold_rejections(store):
    ids = leaves(store, "S", 5)
    rej(store, "FLD %s stub" % E(ids[0] + 100), "unknown ID")
    rej(store, "FLD B-7K3X stub", "invalid ID")  # parser error is logged as a rejected op
    r, = ok(store, "FLD %s,%s s" % (E(ids[0]), E(ids[1])))
    rej(store, "FLD %s stub" % E(ids[0]), "not in the current context (folded into %s)" % E(r.new_block))
    rej(store, "FLD %s stub" % E(ids[2]), "protected", protected={ids[2]})
    rej(store, "FLD %s..%s stub" % (E(ids[2]), E(ids[4])), "protected", protected={ids[3]})
    assert store.frontier("S")[1:] == ids[2:]


def test_tool_pairs_are_never_split(store):
    u, call, res1, res2, after = store.register_leaves("S", [
        Leaf("user", "do it", "u"), Leaf("assistant", "calls", "c"), Leaf("tool", "r1", "r1", "c"),
        Leaf("tool", "r2", "r2", "c"), Leaf("assistant", "done", "d")])
    rej(store, "FLD %s stub" % E(call), "tool call and result must be handled together")
    rej(store, "FLD %s,%s stub" % (E(call), E(res1)), "%s missing" % E(res2))
    rej(store, "FLD %s stub" % E(res2), "tool call and result")
    rej(store, "DRP %s" % E(call), "tool call and result")
    rej(store, "SUM r=%s,%s" % (E(call), E(res1)), "tool call and result", summariser=shorten)
    rej(store, "FLD %s..%s stub" % (E(call), E(res2)) + "", "protected", protected={res1})
    r, = ok(store, "FLD %s..%s pair" % (E(call), E(res2)))
    assert store.targets(r.new_block, "fold") == [call, res1, res2]


# ------------------------------------------------------------------ LOD

def test_load_children_group_and_originals(store):
    ids = leaves(store, "S", 6)
    f1, f2 = ok(store, "FLD %s..%s one\nFLD %s..%s two" % (E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])))
    big, = ok(store, "FLD %s..%s group" % (E(f1.new_block), E(f2.new_block)))
    lod, = ok(store, "LOD %s" % E(big.new_block))  # group node gives the member stubs, one level
    assert store.frontier("S")[-1] == lod.new_block and big.new_block in store.frontier("S")
    assert lod.content == "[LOD %s = FLD %s,%s] one\n\n[LOD %s = FLD %s,%s] two" % (
        E(f1.new_block), E(ids[0]), E(ids[1]), E(f2.new_block), E(ids[2]), E(ids[3]))
    assert store.targets(lod.new_block, "loaded_from") == [f1.new_block, f2.new_block]
    assert store.info(lod.new_block)["kind"] == "loaded"
    lod2, = ok(store, "LOD %s" % E(f1.new_block))  # a member gives the originals
    assert lod2.content == "[LOD %s] %s\n\n[LOD %s] %s" % (E(ids[0]), store.content(ids[0]), E(ids[1]), store.content(ids[1]))
    lod3, = ok(store, "LOD %s" % E(ids[3]))  # original of a folded block
    assert lod3.content == "[LOD %s] %s" % (E(ids[3]), store.content(ids[3]))
    assert store.info(ids[3])["state"] == "folded"  # loading does not change the original


def test_load_several_ranges_and_partial_skip(store):
    ids = leaves(store, "S", 6)
    f = ok(store, "FLD %s..%s a\nFLD %s..%s b" % (E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])))
    res, = ok(store, "LOD %s..%s,%s,%s,%s" % (E(f[0].new_block), E(f[1].new_block), E(ids[4]), E(ids[5] + 99), E(ids[0])))
    assert "skipped" in res.reason and "unknown ID" in res.reason and "already in the current context" in res.reason
    assert res.content.count("[LOD") == 4  # the originals of both stubs; ids[0] named twice is loaded once
    assert E(ids[0]) in res.content and E(ids[4]) not in res.content


def test_load_rejections(store):
    ids = leaves(store, "S", 3)
    rej(store, "LOD %s" % E(ids[0]), "already in the current context")
    rej(store, "LOD %s" % E(ids[0] + 100), "unknown ID")
    rej(store, "LOD B-7K3X", "invalid ID")
    rej(store, "LOD %s..%s" % (E(ids[2]), E(ids[0])), "comes before")


def numbered(store, session, name, count, start=0, role="tool"):
    """One leaf of ``count`` lines ``name line 1`` .. ``name line N`` (lines are numbered from 1)."""
    text = "\n".join("%s line %d" % (name, n) for n in range(1, count + 1))
    return store.register_leaves(session, [Leaf(role, text, "%s-%s" % (session, name))], None)[0]


def test_load_room_is_the_only_limit_and_names_the_ways_out(store):
    ids = leaves(store, "S", 4)
    ok(store, "FLD %s..%s a\nFLD %s b" % (E(ids[0]), E(ids[2]), E(ids[3])))
    before = store.frontier("S")
    lod = "LOD %s,%s,%s" % (E(ids[0]), E(ids[1]), E(ids[2]))
    r = rej(store, lod, "room left before the cleanup line (100 characters", room_chars=100)
    assert all("%s %d characters, 1 lines" % (E(i), len(store.render_block(i, "LOD "))) in r.reason for i in ids[:3])  # sizes
    assert "fold other blocks first" in r.reason and "load fewer blocks" in r.reason
    assert store.frontier("S") == before  # nothing loaded
    assert apply_ops(store, "S", parse_ops(lod), room_chars=10000)[0].status == "applied"
    assert not hasattr(tree_ops, "DEFAULT_MAX_LOAD_CHARS")


def test_load_room_is_cumulative_per_call(store):
    ids = leaves(store, "S", 4)
    ok(store, "FLD %s,%s a\nFLD %s,%s b" % (E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])))
    one = len(store.render_block(ids[0], "LOD "))
    res = run(store, "LOD %s\nLOD %s\nLOD %s" % (E(ids[0]), E(ids[1]), E(ids[2])), room_chars=one * 2 + 5)
    assert [r.status for r in res] == ["applied", "applied", "rejected"]
    assert "already loaded in this call" in res[2].reason


def test_load_of_a_large_block_op_294_case(store):
    """Ticket 1018 op 294: a fold whose children are 102 and 25 802 characters was rejected by the per-call limit."""
    small = store.register_leaves("S", [Leaf("tool", "s" * 91, "S-small")])[0]
    bigtext = "\n".join("x" * (40 if n < 192 else 39) for n in range(640))  # 640 lines, 25 791 characters
    big = store.register_leaves("S", [Leaf("tool", bigtext, "S-big")])[0]
    assert len(store.render_block(small, "LOD ")) == 102 and len(store.render_block(big, "LOD ")) == 25802
    fold, = ok(store, "FLD %s,%s two tool results" % (E(small), E(big)))
    size = len(store.render_block(small, "LOD ")) + len(store.render_block(big, "LOD ")) + 2
    assert size > 25800
    r = rej(store, "LOD %s" % E(fold.new_block), "do not fit into the room left before the cleanup line (12000 characters",
            room_chars=12000)
    assert "%s 25802 characters, 640 lines" % E(big) in r.reason and "%s 102 characters, 1 lines" % E(small) in r.reason
    assert "LOD %s:<from>-<to>, 640 lines" % E(big) in r.reason and "about" in r.reason
    res, = ok(store, "LOD %s" % E(fold.new_block), room_chars=40000)  # fits below the cleanup line: loaded
    assert len(res.content) == size and res.content.endswith(bigtext)
    assert store.line_ranges(res.new_block) == []  # a whole load stores no range


def test_partial_load_lines_header_and_stored_range(store):
    b = E(numbered(store, "S", "f", 640))
    ids = store.register_leaves("S", [Leaf("user", "later", "S-later")])
    bid = block_id.decode(b)
    fold, = ok(store, "FLD %s stub" % b)
    res, = ok(store, "LOD %s:3-5" % b)
    assert res.content == "[LOD %s:3-5 of 640] f line 3\nf line 4\nf line 5" % b
    assert store.line_ranges(res.new_block) == [(bid, 3, 5, 640)]
    assert store.targets(res.new_block, "loaded_from") == [bid]
    assert store.render("S")[-1].text == "[%s] %s" % (E(res.new_block), res.content)  # the loaded block carries the header
    res2, = ok(store, "LOD %s:638-" % b)  # open end
    assert res2.content == "[LOD %s:638-640 of 640] f line 638\nf line 639\nf line 640" % b
    res3, = ok(store, "LOD %s:100-101,%s" % (b, E(ids[0])))  # mixed with a whole item (a frontier block is skipped)
    assert res3.content.startswith("[LOD %s:100-101 of 640]" % b) and "already in the current context" in res3.reason
    assert store.info(bid)["state"] == "folded"


def test_partial_load_size_check_counts_only_selected_lines(store):
    b = E(numbered(store, "S", "g", 640))
    ok(store, "FLD %s stub" % b)
    rej(store, "LOD %s" % b, "does not fit", room_chars=2000)
    res, = ok(store, "LOD %s:1-20" % b, room_chars=2000)
    assert len(res.content) < 2000
    rej(store, "LOD %s:21-640" % b, "about", room_chars=2000)


def test_partial_load_invalid_ranges(store):
    b = E(numbered(store, "S", "h", 10))
    fold, = ok(store, "FLD %s stub" % b)
    for text, fragment in (("%s:0-5" % b, "numbered from 1"), ("%s:5-3" % b, "ends before it starts"),
                           ("%s:x-3" % b, "bad line range"), ("%s:7" % b, "bad line range"),
                           ("%s:" % b, "bad line range"), ("%s:1-2..%s" % (b, b), "bad line range")):
        rej(store, "LOD " + text, fragment)
    r = rej(store, "LOD %s:11-20" % b, "has only 10 lines")
    res, = ok(store, "LOD %s:8-99" % b)  # an end past the last line is clamped and said so
    assert res.content.startswith("[LOD %s:8-10 of 10]" % b) and "has only 10 lines, loading 8-10" in res.reason
    stub = E(fold.new_block)
    rej(store, "LOD %s:1-2" % stub, "a line range applies to one block")
    other = store.register_leaves("S", [Leaf("user", "x", "S-x")])[0]
    rej(store, "LOD %s:1-1" % E(other), "already in the current context")
    rej(store, "FLD %s:1-2 stub" % E(other), "only allowed in LOD")
    rej(store, "LOD %s:1-2" % E(other + 99), "unknown ID")


def test_repeated_load_skips_lines_already_in_the_context(store):
    b = E(numbered(store, "S", "r", 400))
    ok(store, "FLD %s stub" % b)
    first, = ok(store, "LOD %s:1-200" % b)
    again = rej(store, "LOD %s:1-200" % b, "is already in the context as %s" % E(first.new_block))
    assert "%s:1-200" % b in again.reason
    rej(store, "LOD %s:50-100" % b, "already in the context as %s" % E(first.new_block))
    part, = ok(store, "LOD %s:150-260" % b)  # partial overlap: only the missing lines
    assert part.content == "[LOD %s:201-260 of 400] %s" % (b, "\n".join("r line %d" % n for n in range(201, 261)))
    assert "already in the context as %s; loading only 201-260" % E(first.new_block) in part.reason
    gap, = ok(store, "LOD %s:1-400" % b)  # lines 1-260 are in the context: the rest in one piece
    assert gap.content.startswith("[LOD %s:261-400 of 400]" % b)
    rej(store, "LOD %s" % b, "already in the context")
    # a hole in the middle: two pieces in one result block, both stored as ranges
    c = E(numbered(store, "S", "c", 300))
    ok(store, "FLD %s stub" % c)
    mid, = ok(store, "LOD %s:100-200" % c)
    both, = ok(store, "LOD %s:1-300" % c)
    assert both.content.count("[LOD") == 2 and "1-99 of 300]" in both.content and "201-300 of 300]" in both.content
    assert [r[1:] for r in store.line_ranges(both.new_block)] == [(1, 99, 300), (201, 300, 300)]
    # a copy that was dropped is not in the context any more: the lines can be loaded again
    ok(store, "DRP %s" % E(mid.new_block))
    again, = ok(store, "LOD %s:100-200" % c)
    assert again.content.startswith("[LOD %s:100-200 of 300]" % c)


def test_repeated_load_in_the_same_call(store):
    b = E(numbered(store, "S", "t", 50))
    ok(store, "FLD %s stub" % b)
    res = run(store, "LOD %s:1-30\nLOD %s:10-40" % (b, b))
    assert [r.status for r in res] == ["applied", "applied"] and res[1].content.startswith("[LOD %s:31-40 of 50]" % b)
    assert E(res[0].new_block) in res[1].reason


def test_replace_drops_the_old_copy_in_the_same_op(store):
    b = E(numbered(store, "S", "p", 400))
    ok(store, "FLD %s stub" % b)
    old, = ok(store, "LOD %s:1-100" % b)
    new, = ok(store, "LOD %s:101-200 replace=%s" % (b, E(old.new_block)))
    assert store.info(old.new_block)["state"] == "dropped" and old.new_block not in store.frontier("S")
    assert store.frontier("S")[-1] == new.new_block and "dropped %s" % E(old.new_block) in new.reason
    # the dropped copy does not count: the same lines are loaded again, in one op that also replaces it
    again, = ok(store, "LOD %s:101-150 replace=%s" % (b, E(new.new_block)))
    assert again.content.startswith("[LOD %s:101-150 of 400]" % b)
    rej(store, "LOD %s:300-310 replace=%s" % (b, E(old.new_block)), "not in the current context")
    protected_id = store.frontier("S")[-1]
    before = store.frontier("S")
    rej(store, "LOD %s:300-310 replace=%s" % (b, E(protected_id)), "protected", protected={protected_id})
    assert store.frontier("S") == before  # an invalid replace= loads nothing
    rej(store, "LOD %s:1-5 r=%s,%s" % (b, E(protected_id), E(protected_id)), "protected", protected={protected_id})


# ------------------------------------------------------------------ DRP

def test_drop_stub_free_and_still_loadable(store):
    ids = leaves(store, "S", 3)
    f, = ok(store, "FLD %s,%s a" % (E(ids[0]), E(ids[1])))
    ok(store, "DRP %s" % E(f.new_block))
    assert store.frontier("S") == [ids[2]] and store.info(f.new_block)["state"] == "dropped"
    assert store.authorised_by(f.new_block) is None and store.block_path(f.new_block).exists()
    res, = ok(store, "LOD %s" % E(f.new_block))  # dropped stub: children still loadable
    assert E(ids[0]) in res.content
    rej(store, "DRP %s" % E(f.new_block), "not in the current context (dropped)")


def test_drop_summary_and_loaded_block(store):
    ids = leaves(store, "S", 3)
    s, = ok(store, "SUM r=%s,%s" % (E(ids[0]), E(ids[1])), summariser=shorten)
    ok(store, "DRP %s" % E(s.new_block))
    lod, = ok(store, "LOD %s" % E(s.new_block))
    ok(store, "DRP %s" % E(lod.new_block))
    assert store.frontier("S") == [ids[2]]


def test_drop_original_is_free_or_forgets_with_real_user_block(store):
    u1, u2, a1, a2 = store.register_leaves("S", [Leaf("user", "forget the password hunter2", "u1"), Leaf("user", "[injected skill]", "u2"),
                                                 Leaf("assistant", "the password is hunter2", "a1"), Leaf("assistant", "ok", "a2")])
    real = {u1}
    ok(store, "DRP %s" % E(a1))
    assert store.info(a1)["state"] == "dropped" and store.authorised_by(a1) is None
    lod, = ok(store, "LOD %s" % E(a1))
    assert "the password is hunter2" in lod.content
    rej(store, "DRP %s u=%s" % (E(a2), E(u2)), "not a real user message", is_real_user=real)  # injected user row
    rej(store, "DRP %s u=%s" % (E(a2), E(a2)), "itself", is_real_user=real)
    rej(store, "DRP %s u=%s" % (E(a2), E(u1 + 50)), "unknown ID", is_real_user=real)
    rej(store, "DRP %s u=%s" % (E(a2), E(u1)), "not a real user message")  # no check available
    rej(store, "DRP %s u=%s" % (E(a2), E(u1)), "protected", is_real_user=real, protected={a2})
    r, = ok(store, "DRP %s u=%s" % (E(a2), E(u1)), is_real_user=lambda b: b == u1)
    assert store.info(a2)["state"] == "dropped" and store.authorised_by(a2) == u1
    assert store.block_path(a2).read_text() == "ok"  # file stays
    rej(store, "LOD %s" % E(a2), "dropped on user request")  # not loadable any more
    rej(store, "SUM c=%s r=%s" % (E(a2), E(u1)), "dropped on user request", summariser=shorten)
    rej(store, "DRP %s" % E(a2), "not in the current context (dropped on request of %s)" % E(u1))


# ------------------------------------------------------------------ SUM

def test_summarize_applied(store):
    ids = leaves(store, "S", 5)
    calls = []

    def summariser(context, replace, focus):
        calls.append((context, replace, focus))
        return "the gist"

    r, = ok(store, "SUM c=%s r=%s..%s keep names" % (E(ids[0]), E(ids[1]), E(ids[3])), summariser=summariser, protected={ids[0]})
    assert calls == [(["[%s] %s" % (E(ids[0]), store.content(ids[0]))],
                      ["[%s] %s" % (E(i), store.content(i)) for i in ids[1:4]], "keep names")]
    assert store.frontier("S") == [ids[0], r.new_block, ids[4]]  # c stays in the context, summary at first r position
    assert store.render("S")[1].text == "[%s] the gist [sources: %s, %s, %s]" % (E(r.new_block), E(ids[1]), E(ids[2]), E(ids[3]))
    assert store.targets(r.new_block, "summary") == ids[1:4] and store.targets(r.new_block, "context") == [ids[0]]
    assert store.info(ids[2])["state"] == "summarized" and store.info(ids[2])["node"] == r.new_block
    assert store.info(r.new_block)["kind"] == "summary"
    lod, = ok(store, "LOD %s" % E(r.new_block))  # summary loads its sources
    assert lod.content.count("[LOD") == 3


def test_summarize_rejections(store):
    ids = leaves(store, "S", 4)
    rej(store, "SUM r=%s" % E(ids[0]), "no summariser")
    rej(store, "SUM r=%s" % E(ids[0]), "not shorter", summariser=lambda c, r, f: "y" * 1000)
    rej(store, "SUM r=%s,%s" % (E(ids[0]), E(ids[1])), "summariser failed: RuntimeError: boom",
        summariser=lambda c, r, f: (_ for _ in ()).throw(RuntimeError("boom")))
    rej(store, "SUM r=%s" % E(ids[0]), "returned no text", summariser=lambda c, r, f: "  ")
    rej(store, "SUM r=%s" % E(ids[0] + 100), "unknown ID", summariser=shorten)
    rej(store, "SUM r=%s" % E(ids[0]), "protected", summariser=shorten, protected={ids[0]})
    rej(store, "SUM c=%s..%s r=%s" % (E(ids[0]), E(ids[2]), E(ids[1])), "overlap", summariser=shorten)
    rej(store, "SUM c=%s r=%s" % (E(ids[0] + 100), E(ids[1])), "unknown ID", summariser=shorten)
    assert store.frontier("S") == ids  # nothing changed


def test_unused_reservations_are_marked(store):
    ids = leaves(store, "S", 2)
    rej(store, "FLD %s stub" % E(ids[0] + 100), "unknown ID")
    assert store.find_broken() == []
    assert store.info(3) is None  # the reserved number of the rejected op
    assert store.conn.execute("SELECT state FROM block_state WHERE block_id = 3").fetchone()[0] == "unused"
    r, = ok(store, "FLD %s stub" % E(ids[0]))
    assert r.new_block == 4  # number 3 is never used again


# ------------------------------------------------------------------ calls, logs, history

def test_one_bad_op_does_not_stop_others_and_everything_is_logged(store):
    ids = leaves(store, "S", 4)
    text = "FLD %s,%s first\nBOGUS\nLOD %s\nFLD %s,%s second\nDRP %s" % (E(ids[0]), E(ids[1]), E(ids[0] + 100), E(ids[2]), E(ids[3]), E(ids[2]))
    res = run(store, text, turn=7, author="emergency_compress")
    assert [r.status for r in res] == ["applied", "rejected", "rejected", "applied", "rejected"]
    assert [r.code for r in res] == ["FLD", "ERR", "LOD", "FLD", "DRP"]
    log = store.op_log("S")[1:]
    assert [(o["result"], o["code"], o["turn"], o["author"]) for o in log] == [
        (r.status, r.code, 7, "emergency_compress") for r in res]
    assert log[0]["raw"] == "FLD %s,%s first" % (E(ids[0]), E(ids[1])) and "unknown ID" in log[2]["reason"]
    assert log[1]["parsed"] is None and log[0]["parsed"].startswith('{"code": "FLD"')
    assert log[0]["fill_after"] < log[0]["fill_before"] and log[1]["fill_after"] == log[1]["fill_before"]
    assert res[3].fill_before == res[0].fill_after
    assert "line 2 ERR rejected" in format_results(res)


def test_later_ops_see_earlier_ops_of_the_call(store):
    ids = leaves(store, "S", 4)
    res = run(store, "FLD %s,%s a\nFLD %s,%s b" % (E(ids[0]), E(ids[1]), E(ids[1]), E(ids[2])))
    assert [r.status for r in res] == ["applied", "rejected"]
    assert "folded into" in res[1].reason


def test_every_inner_node_walks_to_original_leaves(store):
    ids = leaves(store, "S", 8)
    s, = ok(store, "SUM r=%s..%s" % (E(ids[0]), E(ids[1])), summariser=shorten)
    f1, = ok(store, "FLD %s..%s a" % (E(s.new_block), E(ids[3])))
    f2, = ok(store, "FLD %s..%s b" % (E(ids[4]), E(ids[5])))
    top, = ok(store, "FLD %s..%s top" % (E(f1.new_block), E(f2.new_block)))
    lod, = ok(store, "LOD %s" % E(top.new_block))
    inner = [s.new_block, f1.new_block, f2.new_block, top.new_block]
    assert store.walk_leaves(top.new_block) == ids[:6]
    assert store.walk_leaves(f1.new_block) == ids[:4]
    assert store.walk_leaves(s.new_block) == ids[:2]
    assert store.walk_leaves(lod.new_block) == ids[:6]  # loaded block walks through loaded_from
    assert store.walk_leaves(ids[7]) == [ids[7]]
    for n in inner:
        assert store.walk_leaves(n) and all(store.info(x)["kind"] == "leaf" for x in store.walk_leaves(n))
    assert store.children(top.new_block) == [f1.new_block, f2.new_block]


def test_every_past_frontier_can_be_rebuilt(store):
    ids = leaves(store, "S", 6)
    history = [(o["op_id"], store.frontier("S"), [r.text for r in store.render("S")]) for o in store.op_log("S")]
    for text in ("FLD %s,%s a" % (E(ids[0]), E(ids[1])), "LOD %s" % E(ids[1]), "SUM r=%s,%s" % (E(ids[2]), E(ids[3])),
                 "DRP %s" % E(ids[2] + 100), "FLD %s..%s b" % (E(ids[4]), E(ids[5]))):
        res = run(store, text, summariser=shorten)
        history.append((res[0].op_id, store.frontier("S"), [r.text for r in store.render("S")]))
    for op_id, frontier, texts in history:
        assert store.frontier_at("S", op_id) == frontier
        assert [r.text for r in store.render("S", op_id)] == texts
        assert store.fill_chars("S", op_id) == sum(len(t) for t in texts)
    assert len({tuple(h[1]) for h in history}) >= 5
    assert store.frontier_at("S", 0) == [] and store.latest_op_id("S") == history[-1][0]


def test_reopen_keeps_the_tree(lynx_blocks_db):
    s = Store()
    ids = leaves(s, "S", 4)
    top, = ok(s, "FLD %s..%s a" % (E(ids[0]), E(ids[3])))
    s.close()
    s2 = Store()
    assert s2.frontier("S") == [top.new_block] and s2.walk_leaves(top.new_block) == ids
    assert s2.render("S")[0].text == "[%s = FLD %s,%s,%s,%s] a" % ((E(top.new_block),) + tuple(E(i) for i in ids))


def test_render_is_deterministic_and_sessions_are_separate(store):
    a = leaves(store, "A", 3)
    leaves(store, "B", 2)
    ok(store, "FLD %s,%s s" % (E(a[0]), E(a[1])), session="A")
    one = [r.text for r in store.render("A")]
    assert one == [r.text for r in Store().render("A")]
    assert len(store.frontier("B")) == 2
    assert store.fill_chars("A") == sum(len(t) for t in one)


def test_stub_with_many_sources_shows_first_and_last(store):
    ids = leaves(store, "S", 6)
    r, = ok(store, "FLD %s..%s many" % (E(ids[0]), E(ids[5])))
    assert store.render("S")[0].text == "[%s = FLD %s..%s] many" % (E(r.new_block), E(ids[0]), E(ids[5]))


def test_summariser_never_runs_while_write_lock_is_held(store, lynx_blocks_db):
    import sqlite3
    ids = leaves(store, "S", 4)
    calls = []

    def summariser(context, replace, focus):
        other = sqlite3.connect(str(lynx_blocks_db), timeout=0.2)  # a write here fails if a transaction is open
        other.execute("INSERT INTO usage (session, created_at) VALUES ('other', 0)")
        other.commit()
        other.close()
        calls.append(1)
        return "gist"

    ok(store, "SUM r=%s,%s\nSUM r=%s,%s" % (E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])), summariser=summariser)
    assert len(calls) == 2


def test_invalid_sum_does_not_call_the_summariser(store):
    ids = leaves(store, "S", 3)
    calls = []

    def summariser(c, r, f):
        calls.append(1)
        return "x"

    rej(store, "SUM r=%s" % E(ids[0] + 100), "unknown ID", summariser=summariser)
    rej(store, "SUM r=%s" % E(ids[0]), "protected", summariser=summariser, protected={ids[0]})
    assert calls == []


def test_sum_after_earlier_op_changed_its_blocks_is_rejected(store):
    ids = leaves(store, "S", 4)
    res = run(store, "FLD %s a\nSUM r=%s,%s\nSUM r=%s,%s" % (E(ids[0]), E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])),
              summariser=shorten)
    assert [r.status for r in res] == ["applied", "rejected", "applied"]
    assert "blocks changed by an earlier op in this call; send SUM in a separate call" in res[1].reason
    # a SUM that names a node created earlier in the same call cannot have been prepared either
    more = leaves(store, "S", 3, "more")
    f = ok(store, "FLD %s,%s b" % (E(more[0]), E(more[1])))[0]
    res = run(store, "FLD %s,%s c\nSUM r=%s" % (E(f.new_block), E(more[2]), E(f.new_block)), summariser=shorten)
    assert res[1].status == "rejected" and "earlier op" in res[1].reason


def test_loaded_block_not_on_frontier_when_the_caller_delivers_it(store):
    ids = leaves(store, "S", 6)
    ok(store, "FLD %s..%s early" % (E(ids[0]), E(ids[2])))
    node = store.frontier("S")[0]
    res = ok(store, "LOD %s" % E(node), loaded_to_frontier=False)
    assert res[0].content and res[0].new_block is not None
    assert res[0].new_block not in store.frontier("S")
    assert store.frontier("S")[0] == node and len(store.frontier("S")) == 4
    assert set(store.targets(res[0].new_block, "loaded_from")) == set(ids[:3])
    assert store.content(res[0].new_block) == res[0].content
    res = ok(store, "LOD %s" % E(node))  # default: the loaded block is appended to the frontier
    assert store.frontier("S")[-1] == res[0].new_block


# ------------------------------------------------------------------ LOD loaded size (ticket 1032)

def _ops_log(store, session="S"):
    return [json.loads(o["parsed"]) if o["parsed"] else None for o in store.op_log(session)]


def test_lod_full_reports_loaded_size(store):
    ids = leaves(store, "S", 2)
    f, = ok(store, "FLD %s,%s stub" % (E(ids[0]), E(ids[1])))
    res, = ok(store, "LOD %s" % E(f.new_block))
    total = len(res.content)
    assert res.loaded_chars["total"] == total
    assert res.loaded_chars["blocks"] == {E(ids[0]): len(store.render_block(ids[0], "LOD ")),
                                          E(ids[1]): len(store.render_block(ids[1], "LOD "))}
    assert all(s["whole"] for s in res.loaded_chars["segments"])
    assert "loaded %d characters" % total in res.loaded_text and "~%d tokens" % (total // 4) in res.loaded_text
    assert "line 1 LOD applied" in format_results([res]) and res.loaded_text in format_results([res])
    assert _ops_log(store)[-1]["loaded_chars"] == res.loaded_chars  # stored in ops.parsed


def test_lod_partial_states_range_and_size(store):
    b = E(numbered(store, "S", "p", 640))
    ok(store, "FLD %s stub" % b)
    res, = ok(store, "LOD %s:3-5" % b)
    part = res.content
    assert res.loaded_chars["total"] == len(part)
    assert res.loaded_chars["blocks"] == {b: len(part)}
    assert res.loaded_chars["segments"] == [{"block": b, "first": 3, "last": 5, "chars": len(part), "whole": False}]
    assert res.loaded_text == "loaded %s:3-5 %d characters (~%d tokens)" % (b, len(part), len(part) // 4)
    assert "3-5" in res.loaded_text and "line 1 LOD applied" in format_results([res])
    log = _ops_log(store)[-1]["loaded_chars"]
    assert log["segments"][0]["first"] == 3 and log["segments"][0]["last"] == 5 and log["total"] == len(part)


def test_lod_several_ids_in_one_op_reports_total_and_each_source(store):
    ids = leaves(store, "S", 4)
    f = ok(store, "FLD %s,%s a\nFLD %s,%s b" % (E(ids[0]), E(ids[1]), E(ids[2]), E(ids[3])))
    res, = ok(store, "LOD %s,%s" % (E(f[0].new_block), E(f[1].new_block)))
    total = len(res.content)
    assert res.loaded_chars["total"] == total
    assert res.loaded_chars["blocks"] == {E(ids[0]): len(store.render_block(ids[0], "LOD ")),
                                          E(ids[1]): len(store.render_block(ids[1], "LOD ")),
                                          E(ids[2]): len(store.render_block(ids[2], "LOD ")),
                                          E(ids[3]): len(store.render_block(ids[3], "LOD "))}
    assert res.loaded_text.startswith("loaded %d characters (~%d tokens)" % (total, total // 4))
    assert _ops_log(store)[-1]["loaded_chars"]["total"] == total


def test_lod_rejected_carries_no_loaded_size(store):
    ids = leaves(store, "S", 1)
    r = rej(store, "LOD %s" % E(ids[0] + 100), "unknown ID")
    assert r.loaded_chars is None and r.loaded_text == ""
    assert "loaded" not in (_ops_log(store)[-1] or {})
    r2 = rej(store, "LOD %s" % E(ids[0]), "already in the current context")
    assert r2.loaded_chars is None and r2.loaded_text == ""
    assert "loaded" not in (_ops_log(store)[-1] or {})
