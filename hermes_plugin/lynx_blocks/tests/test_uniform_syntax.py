# @file_purpose Tests of the uniform op line shape CODE <ids> [fields] [<text>]: free text after the IDs of DRP, LOD and PRT, block IDs in the text position
# @keywords test_uniform_syntax DRP LOD PRT FLD free text reason note unexpected block ID comma ops_parser parse_ops uniform syntax
import pytest

from ops_parser import DropOp, FoldOp, LineError, LoadOp, ProtectOp, parse_ops


def one(text):
    [r] = parse_ops(text)
    return r


def test_drp_takes_bare_text_as_the_reason_like_fld_takes_its_stub():
    op = one("DRP B-1Y Old Hermes hook research.")
    assert isinstance(op, DropOp) and op.reason == "Old Hermes hook research." and op.u is None
    op = one("DRP B-1Y,B-4R Superseded by the ticket.")
    assert isinstance(op, DropOp) and op.u is None and op.reason == "Superseded by the ticket."
    assert one("DRP B-1Y").reason is None


def test_drp_reason_equals_form_still_works_and_gives_the_same_result():
    assert one("DRP B-1Y reason=why not").reason == "why not"
    assert one("DRP B-1Y why not").reason == "why not"


def test_lod_and_prt_accept_an_optional_text():
    lod = one("LOD B-1Y r=B-4R need the file again")
    assert isinstance(lod, LoadOp) and lod.note == "need the file again" and len(lod.r) == 1
    prt = one("PRT B-1Y the user's requirements")
    assert isinstance(prt, ProtectOp) and prt.note == "the user's requirements"
    assert one("LOD B-1Y").note is None and one("PRT B-1Y").note is None


def test_fld_still_needs_its_text():
    assert isinstance(one("FLD B-1Y a stub"), FoldOp)
    assert isinstance(one("FLD B-1Y"), LineError)


@pytest.mark.parametrize("line", ["DRP B-1Y B-4R", "LOD B-1Y B-4R", "PRT B-1Y B-4R", "DRP B-1Y B-4R,B-3T old"])
def test_a_block_id_in_the_text_position_is_rejected_not_swallowed(line):
    err = one(line)
    assert isinstance(err, LineError) and "separate several IDs with ','" in err.message


def test_a_mistyped_block_id_in_the_text_position_is_rejected_too_but_words_are_text():
    assert isinstance(one("DRP B-1Y B-9ZZZ"), LineError)  # wrong check character: still shaped like an ID
    assert one("DRP B-1Y the B-tree index notes").reason == "the B-tree index notes"
    assert one("PRT B-1Y B-tree rules").note == "B-tree rules"


def test_long_text_is_limited_like_other_free_text():
    assert isinstance(one("DRP B-1Y " + "x" * 1600), LineError)
    assert isinstance(one("PRT B-1Y " + "x" * 1600), LineError)
