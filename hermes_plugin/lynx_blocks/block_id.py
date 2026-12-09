# @file_purpose Block ID codec: B- prefix, Crockford Base32, Luhn mod 32 check character; parsing of ID lists with ranges kept as endpoints
# @keywords block_id encode decode B- Crockford Base32 Luhn mod 32 check character InvalidBlockIdError BlockIdListError parse_id_items IdRange format_item range LineRange line range lookalike probable typo shortest big-endian decode_unchecked
"""Typo-safe block IDs, a faithful Python port of lynx_index ``Uid`` and ``CrockfordBase32Luhn32``.

A block ID is ``B-<payload><check>``, e.g. ``B-1Y``. The payload is the machine-wide block row number
(see ticket 1010 "Block ID creation") as shortest big-endian unsigned bytes, written as Crockford Base32
(alphabet ``0123456789ABCDEFGHJKMNPQRSTVWXYZ``, no I, L, O, U), followed by one Luhn mod 32 check character.
Output is always upper case. Decoding accepts lower case, the Crockford lookalikes (``I`` and ``L`` read as
``1``, ``O`` read as ``0``), ``-`` and blanks inside the payload, surrounding blanks and the prefix in any case.

Two kinds of failure exist:

* wrong shape or check character -> :class:`InvalidBlockIdError` ("invalid ID (probable typo)"), raised here;
* well formed ID that is not in the database -> "unknown ID", raised by the database layer (ticket 1014).

Ranges: ``B-a..B-d`` is kept as the two endpoints (:class:`IdRange`), never expanded by number, because
other sessions' blocks lie between a and d. The database layer (ticket 1014) resolves a range in context
(frontier) order.

No Hermes imports: this module is pure Python.
"""
import re
from dataclasses import dataclass
from typing import Optional

PREFIX = "B"
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
BASE = 32
MAX_ID = (1 << 63) - 1  # SQLite INTEGER range, same limit as lynx_index (long)
DEFAULT_MAX_ITEMS = 1000  # largest number of items (IDs and ranges) in one list
EXAMPLE = "B-1Y"
EXPECTED_SHAPE = "Expected shape: B-<id>, e.g. " + EXAMPLE

# ASCII character -> 5-bit value; upper and lower case plus the Crockford lookalikes.
_CHAR_TO_VAL = {}
for _i, _c in enumerate(ALPHABET):
    _CHAR_TO_VAL[_c] = _i
    _CHAR_TO_VAL[_c.lower()] = _i
for _c, _v in (("I", 1), ("i", 1), ("L", 1), ("l", 1), ("O", 0), ("o", 0)):
    _CHAR_TO_VAL[_c] = _v


class InvalidBlockIdError(ValueError):
    """The text is not a valid block ID (probable typo); the message names the reason and the expected shape."""

    def __init__(self, text, reason):
        self.text = text
        self.reason = reason
        super().__init__("invalid ID (probable typo): '%s' - %s. %s" % (text, reason, EXPECTED_SHAPE))


class BlockIdListError(ValueError):
    """A list or range expression is invalid; ``errors`` holds one ``(item_text, reason)`` pair per bad item."""

    def __init__(self, text, errors):
        self.text = text
        self.errors = list(errors)
        detail = "; ".join("'%s': %s" % (item, reason) for item, reason in self.errors)
        super().__init__("invalid ID list (probable typo): %s. %s" % (detail, EXPECTED_SHAPE))


def _luhn_check(values):
    """Luhn mod 32 check value (0..31) for payload symbol values (rightmost payload symbol has weight 2)."""
    total = 0
    factor = 2
    for v in reversed(values):
        product = v * factor
        total += product // BASE + product % BASE
        factor = 1 if factor == 2 else 2
    return (BASE - total % BASE) % BASE


def _luhn_verify(values):
    """True if payload + trailing check symbol satisfy Luhn mod 32 (check symbol has weight 1)."""
    total = 0
    factor = 1
    for v in reversed(values):
        product = v * factor
        total += product // BASE + product % BASE
        factor = 2 if factor == 1 else 1
    return total % BASE == 0


def encode_bytes_with_check(data):
    """Crockford Base32 of ``data`` (non-empty bytes, read as unsigned big-endian) plus one Luhn mod 32 check
    character. Leading zero bytes are not preserved (as in lynx_index)."""
    if not data:
        raise ValueError("Input data must not be empty")
    value = int.from_bytes(data, "big")
    payload = []
    while value > 0:
        payload.append(value & 0x1F)
        value >>= 5
    payload.reverse()
    if not payload:
        payload = [0]
    check = _luhn_check(payload)
    return "".join(ALPHABET[v] for v in payload) + ALPHABET[check]


def decode_bytes_verified(encoded):
    """Inverse of :func:`encode_bytes_with_check`; returns the shortest big-endian bytes of the number.

    Raises ``ValueError`` whose message starts with ``Luhn`` (check failed), ``Invalid character`` or
    ``Encoded string`` (too short), mirroring the Java messages.
    """
    cleaned = encoded.replace("-", "").replace(" ", "")
    if len(cleaned) < 2:
        raise ValueError("Encoded string must contain payload and check character")
    values = []
    for i, c in enumerate(cleaned):
        v = _CHAR_TO_VAL.get(c) if c.isascii() else None
        if v is None:
            raise ValueError("Invalid character at index %d: %s" % (i, c))
        values.append(v)
    if not _luhn_verify(values):
        raise ValueError("Luhn mod 32 checksum verification failed")
    value = 0
    for v in values[:-1]:
        value = (value << 5) | v
    return value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")


def encode(number):
    """Format the block row number (int, 0 <= number <= 2**63-1) as an upper case ID ``B-<payload><check>``."""
    if isinstance(number, bool) or not isinstance(number, int):
        raise TypeError("block number must be an int, got %s" % type(number).__name__)
    if number < 0:
        raise ValueError("block number must not be negative: %d" % number)
    if number > MAX_ID:
        raise ValueError("block number too large: %d" % number)
    raw = number.to_bytes(max(1, (number.bit_length() + 7) // 8), "big")
    return PREFIX + "-" + encode_bytes_with_check(raw)


def decode(text):
    """Parse one block ID and return its number.

    The prefix ``B-`` is required (a plain number is rejected, unlike lynx_index which has two kinds).
    Raises :class:`InvalidBlockIdError` for an empty value, missing or unknown prefix, empty payload, invalid
    character, wrong check character or a number above 2**63-1.
    """
    t = text.strip() if isinstance(text, str) else ""
    if not t:
        raise InvalidBlockIdError("", "empty value")
    dash = t.find("-")
    prefix = t if dash < 0 else t[:dash].strip()
    if prefix.upper() != PREFIX:
        raise InvalidBlockIdError(t, "no prefix B-" if dash < 0 else "unknown prefix '%s-'" % prefix)
    payload = t[dash + 1:]
    if not payload.replace("-", "").replace(" ", ""):
        raise InvalidBlockIdError(t, "empty payload")
    try:
        raw = decode_bytes_verified(payload)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("Luhn"):
            reason = "wrong check character"
        elif msg.startswith("Invalid character"):
            reason = "invalid character (%s)" % msg[msg.index(":") + 2:]
        else:
            reason = "empty payload"
        raise InvalidBlockIdError(t, reason) from None
    number = int.from_bytes(raw, "big")
    if number > MAX_ID:
        raise InvalidBlockIdError(t, "number too large")
    return number


def decode_unchecked(text):
    """Number of an ID whose check character is wrong (ticket 1100), or None when the text has no usable shape.

    Like :func:`decode` but the Luhn check is not enforced, so a typo in the check character still yields the number the
    model most likely meant. Used only to build suggestions, never to accept an ID."""
    t = text.strip() if isinstance(text, str) else ""
    dash = t.find("-")
    if dash < 0 or t[:dash].strip().upper() != PREFIX:
        return None
    cleaned = t[dash + 1:].replace("-", "").replace(" ", "")
    if len(cleaned) < 2 or any(not c.isascii() or c not in _CHAR_TO_VAL for c in cleaned):
        return None
    number = 0
    for c in cleaned[:-1]:
        number = (number << 5) | _CHAR_TO_VAL[c]
    return number if number <= MAX_ID else None


@dataclass(frozen=True)
class IdRange:
    """A range ``B-a..B-d`` kept as its two endpoint numbers. It is **not** expanded by number: block IDs are
    machine-wide, so blocks of other sessions lie between a and d. The database layer resolves it in frontier
    order (all context nodes from a to d). ``end`` may be smaller than ``start`` here; that is an error only
    when the endpoints are looked up in the context."""

    start: int
    end: int


@dataclass(frozen=True)
class LineRange:
    """A line range of one block, ``B-x:<from>-<to>`` or ``B-x:<from>-`` (``end`` None = to the last line); lines are
    1-based and inclusive like ``read_file_lines`` (ticket 1020). Only ``LOD`` takes such items."""

    block: int
    start: int
    end: Optional[int] = None


def format_item(item):
    """``int`` -> ``B-x``, :class:`IdRange` -> ``B-a..B-d``, :class:`LineRange` -> ``B-x:1-200`` / ``B-x:300-``."""
    if isinstance(item, LineRange):
        return "%s:%d-%s" % (encode(item.block), item.start, "" if item.end is None else item.end)
    if isinstance(item, IdRange):
        return "%s..%s" % (encode(item.start), encode(item.end))
    return encode(item)


def _parse_line_range(item):
    """``B-x:<from>-<to>`` or ``B-x:<from>-`` -> :class:`LineRange`; raises :class:`InvalidBlockIdError` with a reason
    that says what is wrong with the range (the ID part is checked like any ID)."""
    left, _, right = item.partition(":")
    block = decode(left)
    m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d*)\s*", right)
    if not m:
        raise InvalidBlockIdError(item, "bad line range '%s', expected B-x:<from>-<to> or B-x:<from>- (1-based, inclusive)"
                                  % right.strip())
    start, end = int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    if start < 1:
        raise InvalidBlockIdError(item, "line range starts at %d, lines are numbered from 1" % start)
    if end is not None and end < start:
        raise InvalidBlockIdError(item, "line range %d-%d ends before it starts" % (start, end))
    return LineRange(block, start, end)


def parse_id_items(text, max_items=DEFAULT_MAX_ITEMS, allow_lines=False):
    """Parse a list and/or range expression into a list of items: block numbers (``int``) and :class:`IdRange`.

    Items are separated by ``,`` (blanks around items are ignored); an item is a single ID (``B-a``) or a
    range ``B-a..B-d``. The result keeps the order written; equal items are removed (first occurrence wins).
    With ``allow_lines`` (LOD) an item may also be a line range ``B-x:<from>-<to>`` / ``B-x:<from>-`` (:class:`LineRange`).
    A range is kept as endpoints and not expanded, so ``max_items`` counts items, not blocks; the limit on
    resolved blocks is applied by the database layer.

    Raises :class:`BlockIdListError` with every bad item in ``errors`` (``(item_text, reason)`` pairs).
    """
    if not isinstance(text, str) or not text.strip():
        raise BlockIdListError(text if isinstance(text, str) else "", [("", "empty value")])
    result = []
    errors = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            errors.append(("", "empty item (stray comma)"))
            continue
        try:
            if ":" in item:
                if not allow_lines:
                    raise InvalidBlockIdError(item, "line ranges (B-x:<from>-<to>) are only allowed in LOD")
                entry = _parse_line_range(item)
            elif ".." in item:
                left, _, right = item.partition("..")
                entry = IdRange(decode(left), decode(right))
            else:
                entry = decode(item)
        except InvalidBlockIdError as exc:
            errors.append((item, "%s - %s" % (exc.reason, exc.text) if exc.text != item else exc.reason))
            continue
        if entry not in result:
            result.append(entry)
        if len(result) > max_items:
            errors.append((item, "more than %d items in the list" % max_items))
            break
    if errors:
        raise BlockIdListError(text, errors)
    return result
