# @file_purpose Additional edge-case tests for block_id low-level decoding and list limits
# @keywords test_block_id_extra decode_bytes_verified short encoded invalid unicode checksum separators max_items duplicates
import pytest

from block_id import BlockIdListError, decode_bytes_verified, encode, parse_id_items


@pytest.mark.parametrize(
    ("encoded", "message"),
    [
        ("1", "Encoded string must contain payload and check character"),
        ("- 1 -", "Encoded string must contain payload and check character"),
        ("1Ä", "Invalid character at index 1: Ä"),
        ("1U", "Invalid character at index 1: U"),
        ("1X", "Luhn mod 32 checksum verification failed"),
    ],
)
def test_decode_bytes_verified_reports_each_low_level_failure(encoded, message):
    with pytest.raises(ValueError) as info:
        decode_bytes_verified(encoded)
    assert str(info.value) == message


def test_decode_bytes_verified_accepts_separators_and_lowercase():
    assert decode_bytes_verified(" 1-y ") == b"\x01"


def test_duplicate_items_do_not_consume_the_max_items_limit():
    first, second = encode(7), encode(9)
    assert parse_id_items(f"{first},{first},{second}", max_items=2) == [7, 9]


def test_item_limit_reports_the_first_distinct_excess_item():
    first, second, third = encode(7), encode(9), encode(11)
    with pytest.raises(BlockIdListError) as info:
        parse_id_items(f"{first},{second},{third}", max_items=2)
    assert info.value.errors == [(third, "more than 2 items in the list")]
