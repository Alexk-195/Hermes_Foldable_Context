# @file_purpose Tests of ops_parser: every op, ids lists ranges, aliases, rejected lines per rule, limits, fuzz never raises
# @keywords test_ops_parser pytest parse_ops format_errors FoldOp LoadOp DropOp SumOp LineError fuzz random seed context_ops grammar
import random

import pytest

import block_id
from block_id import IdRange, LineRange, encode
from ops_parser import (DropOp, FoldOp, LineError, LoadOp, OpsLimits, SumOp, format_errors, parse_ops)

A, B, C, D = encode(1), encode(2), encode(3), encode(10)


def encode_big():
    """Well formed ID (valid check character) above 2**63-1."""
    return "B-" + block_id.encode_bytes_with_check(b"\xff" * 9)


def one(text, **kw):
    res = parse_ops(text, **kw)
    assert len(res) == 1, res
    return res[0]


def err(text, fragment, **kw):
    r = one(text, **kw)
    assert isinstance(r, LineError), r
    assert fragment in r.message, r.message
    assert r.message.startswith("line 1:")
    return r


def test_fld_single_list_range():
    r = one("FLD %s parsed foo.py" % A)
    assert isinstance(r, FoldOp) and (r.code, r.ids, r.text, r.line_no) == ("FLD", [1], "parsed foo.py", 1)
    assert r.raw == "FLD %s parsed foo.py" % A
    assert one("FLD %s,%s,%s stub" % (A, C, B)).ids == [1, 3, 2]
    assert one("FLD %s..%s stub" % (A, D)).ids == [IdRange(1, 10)]
    assert one("FLD %s, %s .. %s ,%s stub" % (A, B, C, D)).ids == [1, IdRange(2, 3), 10]
    assert one("FLD %s..%s stub" % (D, A)).ids == [IdRange(10, 1)]  # direction is checked against the context later


def test_lod_single_list_range():
    assert one("LOD %s" % A) == LoadOp(1, "LOD " + A, [1])
    assert one("LOD %s,%s" % (A, C)).ids == [1, 3]
    assert one("LOD %s..%s,%s" % (B, C, D)).ids == [IdRange(2, 3), 10]


def test_lod_line_ranges_and_replace():
    r = one("LOD %s:1-200" % A)
    assert r.ids == [LineRange(1, 1, 200)] and r.r == [] and block_id.format_item(r.ids[0]) == A + ":1-200"
    assert one("LOD %s:300-" % A).ids == [LineRange(1, 300, None)]
    assert block_id.format_item(LineRange(1, 300, None)) == A + ":300-"
    assert one("LOD %s:1-5, %s ,%s..%s,%s:7-9" % (A, B, C, D, C)).ids == [LineRange(1, 1, 5), 2, IdRange(3, 10), LineRange(3, 7, 9)]
    r = one("LOD %s:300-400 replace=%s" % (A, B))
    assert r.ids == [LineRange(1, 300, 400)] and r.r == [2] and one("lod %s r=%s,%s" % (A, B, C)).r == [2, 3]
    assert one("LOD %s replace=%s..%s" % (A, B, C)).r == [IdRange(2, 3)]


@pytest.mark.parametrize("line,fragment", [
    ("LOD B-1Y:0-5", "numbered from 1"),
    ("LOD B-1Y:5-3", "ends before it starts"),
    ("LOD B-1Y:x-3", "bad line range"),
    ("LOD B-1Y:7", "bad line range"),
    ("LOD B-1Y:", "bad line range"),
    ("LOD B-1Y:-5", "bad line range"),
    ("LOD B-7K3X:1-5", "invalid ID"),
    ("FLD B-1Y:1-5 stub", "only allowed in LOD"),
    ("DRP B-1Y:1-5", "only allowed in LOD"),
    ("SUM r=B-1Y:1-5", "only allowed in LOD"),
    ("LOD B-1Y replace=B-2W:1-5", "only allowed in LOD"),
    ("LOD B-1Y replace=", "needs block IDs"),
    ("LOD B-1Y r=B-2W r=B-2W", "duplicate field r="),
])
def test_lod_line_range_errors(line, fragment):
    err(line, fragment)


def test_drp_plain_and_with_user():
    r = one("DRP %s" % A)
    assert isinstance(r, DropOp) and r.ids == [1] and r.u is None
    r = one("DRP %s u=%s" % (A, D))
    assert r.ids == [1] and r.u == 10
    assert one("DRP %s..%s" % (A, C)).ids == [IdRange(1, 3)]


def test_sum_variants():
    r = one("SUM r=%s keep file names" % A)
    assert isinstance(r, SumOp) and r.r == [1] and r.c == [] and r.text == "keep file names"
    r = one("SUM c=%s,%s r=%s..%s focus text" % (A, B, C, D))
    assert (r.c, r.r, r.text) == ([1, 2], [IdRange(3, 10)], "focus text")
    r = one("SUM r=%s c=%s" % (C, A))  # any order, focus optional
    assert (r.c, r.r, r.text) == ([1], [3], "")


def test_aliases_and_case():
    for word, cls in (("FOLD", FoldOp), ("fold", FoldOp), ("Fld", FoldOp)):
        r = one("%s %s stub" % (word, A))
        assert isinstance(r, cls) and r.code == "FLD"
    assert one("LOAD %s" % A).code == "LOD"
    assert one("drop %s" % A).code == "DRP"
    r = one("Summarize R=%s C=%s why" % (B, A))
    assert r.code == "SUM" and r.r == [2] and r.c == [1]
    r = one("SUM replace=%s context=%s" % (B, A))
    assert r.r == [2] and r.c == [1]
    assert one("DROP %s user=%s" % (A, B)).u == 2


def test_forgiving_formatting():
    assert one("   LOD    %s  \t" % A).ids == [1]
    assert one("sum r = %s c =%s  text" % (B, A)).c == [1]
    assert one("lod b-1y").ids == [1]  # lower case ID accepted by the codec
    assert one("FLD %s  stub   with   spaces" % A).text == "stub   with   spaces"
    assert one("LOD %s,%s,%s" % (A, A, B)).ids == [1, 2]  # duplicates collapse
    assert one("SUM r=%s key=val is text" % A).text == "key=val is text"


def test_empty_lines_fences_and_line_numbers():
    text = "```\n\nLOD %s\n   \nBOGUS\r\nLOD %s\n```" % (A, B)
    res = parse_ops(text)
    assert [r.line_no for r in res] == [3, 5, 6]
    assert isinstance(res[1], LineError) and res[1].message.startswith("line 5:")
    assert parse_ops("") == [] and parse_ops(" \n\n ") == []


def test_one_bad_line_does_not_stop_others():
    res = parse_ops("LOD %s\nLOD B-7K3X\nDRP %s" % (A, B))
    assert [type(r) for r in res] == [LoadOp, LineError, DropOp]
    assert "line 2: invalid ID B-7K3X" in res[1].message and "probable typo" in res[1].message
    assert format_errors(res) == res[1].message
    assert format_errors(res[:1]) == ""
    assert format_errors(parse_ops("LOD x\nLOD y")).count("\n") == 1


@pytest.mark.parametrize("line,fragment", [
    ("XYZ B-1Y", "unknown op XYZ"),
    ("B-1Y", "unknown op"),
    ("FLD", "needs block IDs"),
    ("LOD", "needs block IDs"),
    ("FLD stub text", "invalid ID stub"),
    ("FLD B-1Y", "needs a stub"),
    ("FLD B-1Y   ", "needs a stub"),
    ("FLD B-1Y,", "empty item"),
    ("FLD 12 stub", "no prefix"),
    ("FLD r=B-1Y stub", "does not take r="),
    ("LOD B-1Y u=B-2W", "does not take u="),
    ("LOD B-1Y extra", "unexpected text"),
    ("LOD B-1Y c=B-2W", "does not take c="),
    ("DRP B-1Y why", "unexpected text"),
    ("DRP B-1Y u=B-2W,B-1Y", "exactly one"),
    ("DRP B-1Y u=", "needs block IDs"),
    ("DRP B-1Y u=B-2W u=B-2W", "duplicate field u="),
    ("DRP B-1Y u=B-7K3X", "invalid ID"),
    ("DRP u=B-2W", "needs block IDs first"),
    ("SUM focus only", "needs r="),
    ("SUM", "needs r="),
    ("SUM c=B-1Y focus", "needs r="),
    ("SUM r= focus", "invalid ID focus"),
    ("SUM r= c=B-1Y", "r= needs block IDs"),
    ("SUM r=B-1Y r=B-2W", "duplicate field r="),
    ("SUM u=B-1Y r=B-2W", "does not take u="),
    ("SUM x=B-1Y r=B-2W", "unknown field x="),
    ("SUM c=%s,%s r=%s,%s" % (A, B, B, C), "overlap"),
    ("DRP B-1Y u=%s..%s" % (A, B), "exactly one"),
    ("SUM r=B-1Y..B-1Y1", "invalid ID"),
    ("SUM r=%s x=y" % A, "unknown field x="),
])
def test_rejected_lines(line, fragment):
    err(line, fragment)


def test_invalid_id_messages():
    err("LOD B-7K3X", "invalid ID B-7K3X (probable typo")
    err("LOD B-1Z", "probable typo, wrong check character")
    err("LOD B-1U", "invalid character")
    err("LOD " + encode_big(), "number too large")
    r = one("LOD B-1Y,B-7K3X,B-9")
    assert r.message.count("invalid ID") == 2


def test_limits():
    lim = OpsLimits(max_ops=2, max_ids=3, max_text=10)
    res = parse_ops("LOD %s\nLOD %s\nLOD %s\nLOD %s" % (A, A, A, A), lim)
    assert [type(r) for r in res] == [LoadOp, LoadOp, LineError]
    assert "too many ops, limit 2" in res[2].message and res[2].line_no == 3
    assert one("LOD %s..%s" % (A, D), limits=lim).ids == [IdRange(1, 10)]  # a range is one item
    err("LOD %s,%s,%s,%s" % (A, B, C, D), "more than 3", limits=lim)
    err("SUM r=%s,%s,%s,%s" % (A, B, C, D), "more than 3 items", limits=lim)
    err("FLD %s %s" % (A, "x" * 11), "stub has 11 characters, limit 10", limits=lim)
    err("SUM r=%s %s" % (A, "x" * 11), "focus has 11 characters", limits=lim)
    assert isinstance(one("FLD %s %s" % (A, "x" * 10), limits=lim), FoldOp)
    # defaults
    d = OpsLimits()
    assert (d.max_ops, d.max_ids, d.target_text, d.max_text) == (50, 200, 500, 1500)
    assert isinstance(one("FLD %s..%s stub" % (A, encode(200))), FoldOp)
    err("LOD " + ",".join(encode(i) for i in range(1, 202)), "more than 200")
    assert isinstance(one("FLD %s %s" % (A, "x" * 579)), FoldOp)  # above the target, below the hard limit
    err("FLD %s %s" % (A, "x" * 1501), "limit 1500 (aim for 500)")
    assert len(parse_ops("\n".join("LOD " + A for _ in range(50)))) == 50
    assert isinstance(parse_ops("\n".join("LOD " + A for _ in range(51)))[-1], LineError)


def test_huge_range_is_not_expanded():
    assert one("LOD B-00..%s" % encode(block_id.MAX_ID)).ids == [IdRange(0, block_id.MAX_ID)]


def test_non_string_input():
    for bad in (None, 5, b"LOD B-1Y", ["LOD"]):
        res = parse_ops(bad)
        assert len(res) == 1 and isinstance(res[0], LineError)
    assert isinstance(one("LOD %s" % A, limits=None), LoadOp)


def _fuzz_strings(rng, n):
    atoms = ["FLD", "LOD", "DRP", "SUM", "fold", "LOAD", "Drop", "summarize", "r=", "c=", "u=", "x=", "=", "..", ",",
             " ", "\t", "\n", "\r", "B-", "B-1Y", "B-7K3X", "b-zz", "-", "```", "0", "99999999999999999999999",
             "\x00", " ", "é", "\U0001F600", "text", "..B-1Y", "B-1Y..", ",,", "\\", "'", '"', "B-ZZZZZZZZZZZZZZ"]
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ,.=-_\n\t\x0b\x1c ́퟿"
    for _ in range(n):
        if rng.random() < 0.6:
            yield "".join(rng.choice(atoms) for _ in range(rng.randint(0, 25)))
        else:
            yield "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))


def test_fuzz_never_raises():
    rng = random.Random(1013)
    for s in _fuzz_strings(rng, 20000):
        res = parse_ops(s, OpsLimits(max_ops=5, max_ids=10, max_text=20))
        assert isinstance(res, list)
        for r in res:
            assert isinstance(r, (FoldOp, LoadOp, DropOp, SumOp, LineError))
            assert isinstance(r.line_no, int) and isinstance(r.raw, str)
            if isinstance(r, LineError):
                assert r.message.startswith("line %d:" % r.line_no)
        assert isinstance(format_errors(res), str)
        parse_ops(s)


def test_fuzz_mutated_valid_lines():
    rng = random.Random(7)
    base = ["FLD %s..%s stub" % (A, D), "LOD %s,%s" % (A, B), "DRP %s u=%s" % (A, B), "SUM c=%s r=%s focus" % (A, B)]
    for _ in range(5000):
        s = list(rng.choice(base))
        for _ in range(rng.randint(1, 4)):
            i = rng.randrange(len(s) + 1)
            op = rng.choice("ids")
            if op == "i":
                s.insert(i, rng.choice("B-.,= \x00zZ19"))
            elif op == "d" and s and i < len(s):
                del s[i]
            elif i < len(s):
                s[i] = rng.choice("B-.,= \x00zZ19")
        parse_ops("".join(s))
