# @file_purpose Tests of ticket 1240: PRT in the block tag (render per id style, stub/loaded nodes, echo strip, mixed frontier request), tolerant op parsing table for FLD LOD DRP PRT, rejected-line examples, notice count
# @keywords test_prt_tag 1240 PRT tag [B-x PRT] render_leaf strip_echo parse_ops tolerant variants table-driven notice protected
import pytest

import block_id
import message_blocks as mb
from block_id import IdRange, encode
from conv_helpers import Conv
from ops_parser import DropOp, FoldOp, LineError, LoadOp, ProtectOp, parse_ops
from tree_ops import apply_ops
from tree_store import Store

S = "sess"
A, B, C = encode(1), encode(2), encode(3)
LOW = lambda t: t.lower()


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


# ------------------------------------------------------------------------------------------------ render
@pytest.mark.parametrize("style,plain,prot", [
    ("prefix", "[%s] hi", "[%s PRT] hi"),
    ("suffix", "hi\n⟦%s⟧", "hi\n⟦%s PRT⟧"),
])
def test_render_leaf_tag_per_style(style, plain, prot):
    msg = {"role": "user", "content": "hi"}
    name = encode(5)
    assert mb.render_leaf(msg, 5, style)["content"] == plain % name
    assert mb.render_leaf(msg, 5, style, protected=False)["content"] == plain % name  # byte for byte unchanged
    assert mb.render_leaf(msg, 5, style, protected=True)["content"] == prot % name


def test_tools_only_tags_user_and_tool_not_assistant():
    name = encode(5)
    assert mb.render_leaf({"role": "tool", "content": "r"}, 5, "tools_only", True)["content"] == "[%s PRT] r" % name
    assert mb.render_leaf({"role": "user", "content": "r"}, 5, "tools_only", True)["content"] == "[%s PRT] r" % name
    assert mb.render_leaf({"role": "assistant", "content": "r"}, 5, "tools_only", True)["content"] == "r"


def test_anthropic_blocks_carry_the_tag():
    msg = {"role": "assistant", "content": "x", "anthropic_content_blocks": [{"type": "text", "text": "x"}]}
    out = mb.render_leaf(msg, 5, "prefix", True)
    assert out["anthropic_content_blocks"][0]["text"] == "[%s PRT] x" % encode(5)


# ------------------------------------------------------------------------------------------------ echo strip
@pytest.mark.parametrize("text,expected", [
    ("[B-7K3Q] hello", "hello"),
    ("[B-7K3Q PRT] hello", "hello"),
    ("[B-7K3Q  PRT] hello", "hello"),
    ("[B-7K3Q prt] hello", "hello"),
    ("⟦B-7K3Q PRT⟧ hello", "hello"),
    ("hello\n⟦B-7K3Q PRT⟧", "hello"),
    ("hello\n[B-7K3Q PRT]", "hello"),
    ("[B-ZZ5 PRT] invented id with wrong check", "invented id with wrong check"),
    ("a [B-7K3Q PRT] inside stays", "a [B-7K3Q PRT] inside stays"),
    ("[B-7K3Q PRTX] not a tag", "[B-7K3Q PRTX] not a tag"),
])
def test_echo_strip(text, expected):
    assert mb.strip_echo(text) == expected


# ------------------------------------------------------------------------------------------------ store and request
def conv5():
    c = Conv()
    c.user("hello")
    c.assistant("hi there")
    c.call(name="read", result="file text")
    c.assistant("done")
    c.user("next")
    return c


@pytest.mark.parametrize("style", mb.ID_STYLES)
def test_request_with_mixed_frontier(store, style):
    c = conv5()
    by = mb.register_messages(store, S, c.clones())
    ids = [by[r["message_uid"]] for r in c.rows]
    tool_result = ids[3]
    base = mb.build_request(store, S, c.request(), c.clones(), id_style=style)
    apply_ops(store, S, parse_ops("PRT %s" % encode(tool_result)), protected=set())
    out = mb.build_request(store, S, c.request(), c.clones(), id_style=style)
    assert store.protected_ids(S) == {tool_result}
    changed = [i for i, (a, b) in enumerate(zip(base, out)) if a != b]
    assert changed == [4]  # only the protected block's row differs; the rest is byte identical
    assert "%s PRT" % encode(tool_result) in out[4]["content"]
    assert " PRT" not in "".join(str(m.get("content")) for i, m in enumerate(out) if i != 4)


def test_stub_and_loaded_nodes_carry_the_tag(store):
    c = conv5()
    by = mb.register_messages(store, S, c.clones())
    ids = [by[r["message_uid"]] for r in c.rows]
    [fold] = [r for r in apply_ops(store, S, parse_ops("FLD %s..%s early" % (encode(ids[0]), encode(ids[1]))),
                                   protected=set())]
    assert fold.status == "applied"
    nodes = store.render(S)
    stub = [n for n in nodes if n.kind == "fold"][0]
    assert stub.text.startswith("[%s = FLD" % encode(stub.block_id)) and not stub.protected
    apply_ops(store, S, parse_ops("PRT %s" % encode(stub.block_id)), protected=set())
    stub = [n for n in store.render(S) if n.kind == "fold"][0]
    assert stub.protected and stub.text.startswith("[%s PRT = FLD" % encode(stub.block_id))
    assert mb.render_node(stub)["content"] == stub.text
    # the cache key includes protection: the plain form is still served for an unprotected request
    assert store.render_block(stub.block_id).startswith("[%s = FLD" % encode(stub.block_id))
    assert store.render_block(stub.block_id, "LOD ", protected=True).startswith("[LOD %s PRT = FLD" % encode(stub.block_id))
    leaf = store.render_block(ids[2], protected=True)
    assert leaf.startswith("[%s PRT] " % encode(ids[2]))


# ------------------------------------------------------------------------------------------------ tolerant parser
def forms(*ids):
    """Every tolerant way of writing the same ID expression; ``ids`` are IDs (the last two may form a range)."""
    return None


SINGLE = [
    "{a}", "[{a}]", "[{a} PRT]", "⟦{a} PRT⟧", "⟦{a}⟧", "{a} PRT", "{a} prt", "{a}  PRT", "[{a}] PRT",
    "[ {a} ]", "[{a} prt]", "{la}", "[{la}]", "[{la} prt]", "{la} PRT", "  {a}", "⟦{la} PRT⟧",
]
LISTS = [
    "{a},{b}", "{a}, {b}", "{a} , {b}", "[{a}],[{b}]", "[{a} PRT], [{b} PRT]", "{a} PRT, {b} PRT", "{a} PRT,{b}",
    "⟦{a} PRT⟧, ⟦{b} PRT⟧", "{la}, {lb}", "[{la} PRT],[{lb}]",
]
RANGES = [
    "{a}..{b}", "{a} .. {b}", "[{a}]..[{b}]", "[{a} PRT]..[{b}]", "[{a} PRT]..[{b} PRT]", "{a} PRT..{b} PRT",
    "{a} PRT .. {b} PRT", "{la}..{lb}", "⟦{a} PRT⟧..⟦{b}⟧", "{a}...{b}", "{a}…{b}",
]


def fmt(t):
    return t.format(a=A, b=B, la=A.lower(), lb=B.lower())


# op code, plain tail (text after the IDs), accessor of the free text
OPS = [("FLD", " the stub text", lambda r: r.text, FoldOp, "the stub text"),
       ("DRP", "", lambda r: r.reason, DropOp, None),
       ("DRP", " reason here", lambda r: r.reason, DropOp, "reason here"),
       ("LOD", "", lambda r: r.note, LoadOp, None),
       ("LOD", " why", lambda r: r.note, LoadOp, "why"),
       ("PRT", "", lambda r: r.note, ProtectOp, None),
       ("PRT", " keep this", lambda r: r.note, ProtectOp, "keep this")]
CODE_FORMS = ["{c}", "{lc}", "{c}:"]


def expect_ids(tpl):
    if tpl in SINGLE:
        return [1]
    return [1, 2] if tpl in LISTS else [IdRange(1, 2)]


@pytest.mark.parametrize("tpl", SINGLE + LISTS + RANGES)
@pytest.mark.parametrize("code,tail,text_of,cls,text", OPS)
@pytest.mark.parametrize("cform", CODE_FORMS)
def test_tolerant_id_forms_equal_the_plain_id(tpl, code, tail, text_of, cls, text, cform):
    line = "%s %s%s" % (cform.format(c=code, lc=code.lower()), fmt(tpl), tail)
    r = parse_ops(line)
    assert len(r) == 1 and isinstance(r[0], cls), (line, r)
    assert r[0].ids == expect_ids(tpl), line
    assert text_of(r[0]) == text, line  # PRT after an id is never text and never a second id


@pytest.mark.parametrize("code,tail,text_of,cls,text", OPS)
@pytest.mark.parametrize("sep", ["   ", "\t", ": ", " - ", "; ", ". ", ", "])
def test_blanks_and_punctuation_between_ids_and_text(code, tail, text_of, cls, text, sep):
    if not tail:
        pytest.skip("no text")
    r = parse_ops("%s  [%s PRT]%s%s" % (code, A, sep, tail.strip()))
    assert len(r) == 1 and isinstance(r[0], cls), r
    assert r[0].ids == [1] and text_of(r[0]) == text


@pytest.mark.parametrize("prefix", ["", "- ", "* ", "1. ", "2) ", "> "])
def test_list_markers_and_surrounding_blanks(prefix):
    r = parse_ops("\n   %sFLD  [%s PRT]   stub  \n\n%sdrp %s\n" % (prefix, A, prefix, B))
    assert [type(x) for x in r] == [FoldOp, DropOp] and r[0].ids == [1] and r[0].text == "stub" and r[1].ids == [2]


def test_multi_line_mixed_variants_in_one_call():
    text = "\n".join(["FLD [%s PRT]..[%s] stub" % (A, B), "lod %s PRT" % C, "DRP [%s PRT], %s because" % (A, B),
                      "PRT ⟦%s PRT⟧" % C, "PROTECT %s PRT" % A])
    r = parse_ops(text)
    assert [type(x).__name__ for x in r] == ["FoldOp", "LoadOp", "DropOp", "ProtectOp", "ProtectOp"], r
    assert r[2].ids == [1, 2] and r[2].reason == "because"


def test_lod_fields_and_line_ranges_take_the_tags_too():
    [r] = parse_ops("LOD [%s:3-9 PRT], %s r=[%s PRT] note" % (A, B, C))
    assert isinstance(r, LoadOp) and r.r == [3] and r.note == "note" and len(r.ids) == 2


def test_echoed_protected_tag_copied_from_context():
    for line in ("FLD [%s PRT] done with it" % A, "DRP [%s PRT]" % A, "LOD [%s PRT]" % A, "PRT [%s PRT]" % A):
        [r] = parse_ops(line)
        assert not isinstance(r, LineError) and r.ids == [1], line


def test_text_starting_with_prt_word_after_other_text_is_kept():
    [r] = parse_ops("FLD %s notes on the PRT feature" % A)
    assert r.text == "notes on the PRT feature"
    [r] = parse_ops("DRP %s PRT is not it" % A)  # a PRT word directly after the id is the tag; the rest is the reason
    assert r.ids == [1] and r.reason == "is not it"


@pytest.mark.parametrize("line,fragment", [
    ("FLD", "needs block IDs"),
    ("FLD stub only", "invalid ID"),
    ("FLD %s" % A, "stub text"),
    ("FLD [%s PRT]" % A, "stub text"),
    ("FLD %s PRT" % A, "stub text"),
    ("DRP", "needs block IDs"),
    ("LOD ", "needs block IDs"),
    ("PRT", "needs block IDs"),
    ("PRT PRT", "invalid ID"),
    ("DRP %s %s" % (A, B), "unexpected block ID"),
    ("FLD %s %s stub" % (A, B), "unexpected block ID"),
    ("DRP [%s PRT] [%s PRT]" % (A, B), "unexpected block ID"),
    ("DRP %s,,%s" % (A, B), "empty item"),
])
def test_ambiguous_or_empty_lines_are_rejected_with_an_example(line, fragment):
    [r] = parse_ops(line)
    assert isinstance(r, LineError) and fragment in r.message and r.message.startswith("line 1:")
    word = line.split()[0] if line.split() else ""
    if word.upper() in ("FLD", "DRP", "LOD", "PRT"):
        assert "; example: %s " % word.upper() in r.message + " " or "example: %s" % word.upper() in r.message


def test_unknown_op_shows_an_example():
    [r] = parse_ops("FOO B-1Y")
    assert isinstance(r, LineError) and "e.g. FLD " in r.message


def test_wrong_check_character_is_still_reported_as_probable_typo():
    [r] = parse_ops("DRP [B-ZZ5 PRT] x")
    assert isinstance(r, LineError) and "probable typo" in r.message and r.expr == "B-ZZ5"


def test_b_tree_style_words_are_ordinary_text():
    [r] = parse_ops("FLD %s B-tree notes and b-x things" % A)
    assert r.text == "B-tree notes and b-x things"


def test_never_raises_on_noise():
    for line in ["FLD [", "FLD ]PRT[", "FLD ⟦", "DRP [B-", "PRT PRT PRT", "LOD [B-1Y PRT", "FLD ..", "DRP ,", "PRT B-1Y PRT PRT",
                 "FLD B-1Y PRT PRT stub", "- ", "1. ", "FLD:"]:
        res = parse_ops(line)
        assert isinstance(res, list)


# ------------------------------------------------------------------------------------------------ notice count
def test_notice_says_how_many_protected_blocks_it_left_out(store):
    import notices
    c = conv5()
    by = mb.register_messages(store, S, c.clones())
    ids = [by[r["message_uid"]] for r in c.rows]
    cfg = notices.EngineConfig() if hasattr(notices, "EngineConfig") else None
    if cfg is None:
        from context_ops_tool import EngineConfig as cfg_cls
        cfg = cfg_cls()
    text = notices.build_notice(store, S, cfg, 100, 1000, 1)
    assert "left out" not in text
    apply_ops(store, S, parse_ops("PRT %s,%s" % (encode(ids[2]), encode(ids[3]))), protected=set())
    text = notices.build_notice(store, S, cfg, 100, 1000, 1)
    assert "2 permanently protected blocks (tag PRT) left out" in text
