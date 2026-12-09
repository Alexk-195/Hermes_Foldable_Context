# @file_purpose Parser and syntax validation of the context_ops DSL string: FLD LOD DRP SUM lines to parsed ops or line errors
# @keywords ops_parser parse_ops format_errors OpsLimits FoldOp LoadOp DropOp SumOp LineError context_ops DSL FOLD LOAD DROP SUMMARIZE SRC since= until= alias c= r= u= stub focus max_ops
"""Parser for the ``context_ops`` tool argument (ticket 1013, grammar from ticket 1010 "Operations").

Pure Python, no Hermes imports and no database access: whether a block exists, is protected, how large it is
and whether tool call/result pairs stay together is checked later (ticket 1014).

Grammar, one op per line (``<ids>`` = block IDs, lists and ranges as in :func:`block_id.parse_id_items`; a range stays
an :class:`block_id.IdRange`, resolved against the context by ticket 1014)::

    FLD <ids> <stub>                  fold; stub is required free text
    LOD <ids> [r=<ids>]               load; <ids> may also hold line ranges B-x:<from>-<to> / B-x:<from>-;
                                      optional r= (alias replace=) drops the old copies in the same op (ticket 1020)
    DRP <ids> [u=<id>]                drop any unprotected block; optional u identifies the real user who requested it
    SUM [c=<ids>] r=<ids> [<focus>]   summarize; r required, c optional, focus optional free text
    SRC [s=here|all] [since=<when>] [until=<when>] [<query>]
                                      full-text search over the stored blocks (ticket 1110); s=here = this session only;
                                      since/until bound the block creation time (ticket 1120). <when> is an absolute date
                                      YYYY-MM-DD, `today`, `yesterday`, or <n>h/<n>d/<n>w (back from now). Fields come
                                      first, in any order, each at most once; a word without '=' is the query; an empty
                                      query with at least one time bound lists the newest blocks in the range

Long names ``FOLD LOAD DROP SUMMARIZE`` are case-insensitive aliases of the codes (codes are case-insensitive
too); the parsed op always carries the canonical code. See ``parse_ops`` for every syntax decision.

Defaults of :class:`OpsLimits`: 50 ops per call, 200 items (IDs or ranges) per field; a stub or focus should stay
within ``target_text`` (500 characters, the length the model is asked for) and is only rejected above ``max_text``
(1500 characters). The gap avoids rejecting a slightly long text and making the model write it again. A violated
limit rejects only that line.
"""
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional, Union

try:
    from . import block_id
    from .settings import DEFAULTS
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    import block_id
    from settings import DEFAULTS

CODES = ("FLD", "LOD", "DRP", "SUM", "SRC")
ALIASES = {"FOLD": "FLD", "LOAD": "LOD", "DROP": "DRP", "SUMMARIZE": "SUM", "SEARCH": "SRC"}
SRC_MAX_QUERY = 200  # characters of a SRC query (ticket 1110); the since=/until= fields do not count (ticket 1120)
SRC_MAX_LINES = 3  # SRC lines accepted per call
_FIELD_NAMES = {"c": "c", "context": "c", "r": "r", "replace": "r", "u": "u", "user": "u"}
_FIELD_RE = re.compile(r"([A-Za-z]+)\s*=\s*")
_OWN_FIELDS = {"DRP": {"u"}, "LOD": {"r"}}  # fields (after the IDs) per op; SUM is parsed separately
_USAGE = {
    "FLD": "FLD <ids> <stub>",
    "LOD": "LOD <ids> [replace=<ids>]",
    "DRP": "DRP <ids> [u=<id>]",
    "SUM": "SUM [c=<ids>] r=<ids> [focus]",
    "SRC": "SRC [s=here|all] [since=<when>] [until=<when>] <query>",
}
_SRC_FIELD = re.compile(r"([A-Za-z]+)\s*=\s*(\S*)\s*")  # SRC fields: s=, since=, until= (ticket 1120)
_SRC_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})$")
_SRC_REL = re.compile(r"(\d+)([hdw])$")
_SRC_REL_SECONDS = {"h": 3600, "d": 86400, "w": 604800}


@dataclass(frozen=True)
class OpsLimits:
    """Configurable limits (defaults: 50 ops per call, 200 IDs per list, stub/focus target 500, hard limit 1500)."""

    max_ops: int = DEFAULTS["ops"]["max_ops"]
    max_ids: int = DEFAULTS["ops"]["max_ids"]  # items (IDs or ranges) per field; resolved blocks are limited later
    target_text: int = DEFAULTS["ops"]["target_text"]  # length the model is asked to keep stub/focus texts within
    max_text: int = DEFAULTS["ops"]["max_text"]  # hard limit: only longer texts are rejected


DEFAULT_LIMITS = OpsLimits()


@dataclass
class FoldOp:
    """``FLD <ids> <stub>``: ``ids`` items (``int`` or ``IdRange``) in written order, ``text`` the stub."""

    line_no: int
    raw: str
    ids: List[int]
    text: str
    code: str = field(default="FLD", init=False)


@dataclass
class LoadOp:
    """``LOD <ids> [r=<ids>]``: ``ids`` items (``int``, ``IdRange`` or ``LineRange``), ``r`` the blocks dropped by the op."""

    line_no: int
    raw: str
    ids: List[int]
    r: List[int] = field(default_factory=list)
    code: str = field(default="LOD", init=False)


@dataclass
class DropOp:
    """``DRP <ids> [u=<id>]``: ``u`` is the authorising user block number or None."""

    line_no: int
    raw: str
    ids: List[int]
    u: Optional[int] = None
    code: str = field(default="DRP", init=False)


@dataclass
class SumOp:
    """``SUM [c=<ids>] r=<ids> [focus]``: ``c`` (empty if absent) background blocks, ``r`` replaced blocks."""

    line_no: int
    raw: str
    r: List[int]
    c: List[int] = field(default_factory=list)
    text: str = ""
    code: str = field(default="SUM", init=False)


@dataclass
class LineError:
    """A rejected line; ``message`` is short, starts with ``line N:`` and says how to fix it."""

    line_no: int
    raw: str
    message: str
    op: str = ""  # ticket 1100: set when the IDs of a FLD/DRP line were bad; with ``expr`` and ``rest`` it lets
    expr: str = ""  # apply_ops build a suggestion (the parser has no context): code, the ID expression as
    rest: str = ""  # written, and the text after it (stub, or u= field)


@dataclass
class SrcOp:
    """``SRC [s=here|all] [since=<when>] [until=<when>] [<query>]`` (tickets 1110, 1120): full-text search over the stored
    blocks; ``here`` limits it to this session. ``since``/``until`` are the creation-time bounds, resolved to local epoch
    seconds (day bounds cover the whole local day); ``since_raw``/``until_raw`` are the values as written. ``query`` may be
    empty when at least one bound is given (the listing mode, handled by :func:`search.run_search`)."""

    line_no: int
    raw: str
    query: str = ""
    here: bool = False
    since: Optional[float] = None
    until: Optional[float] = None
    since_raw: Optional[str] = None
    until_raw: Optional[str] = None
    code: str = field(default="SRC", init=False)


ParsedOp = Union[FoldOp, LoadOp, DropOp, SumOp, SrcOp]
Result = Union[ParsedOp, LineError]


class _Reject(Exception):
    """Internal: a line is invalid; the message is the part after ``line N: ``. ``ctx`` is ``(op, expr, rest)`` when the
    IDs of a FLD/DRP line were the problem (ticket 1100)."""

    ctx = None


def _take_ids(s):
    """Split a leading ID expression off ``s``; returns ``(expression, rest)``.

    The expression is one blank-free token, extended over blanks that are harmless around ``,`` and ``..``
    (``B-a, B-b``, ``B-a .. B-d``).
    """
    s = s.lstrip()
    m = re.match(r"\S+", s)
    if not m:
        return "", ""
    expr, pos = m.group(), m.end()
    while True:
        m = re.compile(r"\s*(\S+)").match(s, pos)
        if not m:
            break
        tok = m.group(1)
        if expr.endswith(",") or expr.endswith("..") or tok.startswith(",") or tok.startswith(".."):
            expr += tok
            pos = m.end()
        else:
            break
    return expr, s[pos:].strip()


def _ids(expr, what, limits, allow_lines=False):
    """Parse an ID expression with block_id.parse_id_list; raise _Reject with a compact message."""
    if not expr:
        raise _Reject("%s needs block IDs" % what)
    try:
        return block_id.parse_id_items(expr, max_items=limits.max_ids, allow_lines=allow_lines)
    except block_id.BlockIdListError as exc:
        parts = []
        for item, reason in exc.errors:
            if reason.startswith(("more than", "empty item")):
                parts.append("%s %s%s" % (what, item + ": " if item else "", reason))
            else:
                parts.append("invalid ID %s (%s)" % (item or "''", _shorten(reason)))
        raise _Reject("; ".join(parts) + " - expected B-<id>, lists with ',' and ranges B-a..B-d"
                      + (", line ranges B-x:<from>-<to> or B-x:<from>-" if allow_lines else "")) from None


def _shorten(reason):
    """``wrong check character - B-7K3X`` -> ``probable typo, wrong check character``."""
    reason = reason.split(" - ")[0]
    if reason in ("wrong check character", "number too large") or reason.startswith("invalid character"):
        return "probable typo, " + reason
    return reason


def _take_fields(rest, op, allowed, limits):
    """Parse leading ``x=<ids>`` fields; returns ``(fields dict, rest)``. Raises _Reject."""
    fields = {}
    while True:
        m = _FIELD_RE.match(rest)
        if not m:
            break
        name = m.group(1).lower()
        key = _FIELD_NAMES.get(name)
        if key is None:
            if len(name) == 1:
                raise _Reject("unknown field %s= (%s uses %s)" % (name, op, _fields_of(allowed)))
            break  # a longer word with '=' is ordinary free text
        if key not in allowed:
            raise _Reject("%s does not take %s= (usage: %s)" % (op, key, _USAGE[op]))
        if key in fields:
            raise _Reject("duplicate field %s=" % key)
        value, rest = _take_ids(rest[m.end():])
        if not value or _FIELD_RE.match(value):
            raise _Reject("%s= needs block IDs" % key)
        fields[key] = _ids(value, key + "=", limits)
    return fields, rest


def _fields_of(allowed):
    return ", ".join(k + "=" for k in sorted(allowed)) or "no fields"


def _day_start(ts):
    dt = datetime.fromtimestamp(ts)
    return datetime(dt.year, dt.month, dt.day)


def _day_end(day):
    """Last millisecond of the local calendar day: next local midnight minus 1 ms (correct on 23h/25h DST days)."""
    return (day + timedelta(days=1)).timestamp() - 0.001


def _resolve_when(value, bound, now):
    """Resolve a ``since=``/``until=`` value to local epoch seconds (ticket 1120); raises _Reject on bad input.

    ``today``/``yesterday`` and absolute dates cover the whole local day (00:00 .. 23:59:59.999) when used as
    ``until=``; relative ``<n>h/d/w`` values are points in time ``n`` units back from ``now``."""
    v = value.lower()
    if v in ("today", "yesterday"):
        day = _day_start(now)
        if v == "yesterday":
            day -= timedelta(days=1)
        start = day.timestamp()
        return start if bound == "since" else _day_end(day)
    m = _SRC_DATE.match(v)
    if m:
        try:
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            raise _Reject("%s=%s is not a real date (use YYYY-MM-DD, today, yesterday or <n>h/d/w)" % (bound, value)) from None
        start = day.timestamp()
        return start if bound == "since" else _day_end(day)
    m = _SRC_REL.match(v)
    if m:
        return now - int(m.group(1)) * _SRC_REL_SECONDS[m.group(2)]
    raise _Reject("%s=%r is not a date (use YYYY-MM-DD, today, yesterday or <n>h/d/w)" % (bound, value))


def _parse_line(line_no, raw, line, limits, now):
    """Parse one stripped non-empty line into an op; raises _Reject."""
    parts = line.split(None, 1)
    word = parts[0].upper()
    rest = parts[1].strip() if len(parts) > 1 else ""
    op = ALIASES.get(word, word)
    if op not in CODES:
        raise _Reject("unknown op %s (use FLD, LOD, DRP, SUM or SRC)" % _clip(parts[0], 20))
    usage = _USAGE[op]

    if op == "SRC":
        here, since, until, since_raw, until_raw = False, None, None, None, None
        seen = set()
        while True:  # fields first, in any order: s=, since=, until= (ticket 1120)
            m = _SRC_FIELD.match(rest)
            if not m:
                break
            name = m.group(1).lower()
            value = m.group(2)
            if name in ("s", "session", "scope"):
                key = "s"
                v = value.lower()
                if v not in ("here", "all"):
                    raise _Reject("s= takes here or all (usage: %s)" % usage)
                here = v == "here"
            elif name in ("since", "until"):
                key = name
                if not value:
                    raise _Reject("%s= needs a value (YYYY-MM-DD, today, yesterday or <n>h/d/w)" % name)
                ts = _resolve_when(value, key, now)
                if key == "since":
                    since, since_raw = ts, value
                else:
                    until, until_raw = ts, value
            else:
                break  # any other word with '=' starts the query text (ticket 1110 behaviour)
            if key in seen:
                raise _Reject("duplicate field %s=" % key)
            seen.add(key)
            rest = rest[m.end():].lstrip()
        if since is not None and until is not None and since > until:
            raise _Reject("since is after until (%s .. %s)" % (since_raw, until_raw))
        if not rest and since is None and until is None:
            raise _Reject("SRC needs a query or a time bound (usage: %s)" % usage)
        if len(rest) > SRC_MAX_QUERY:
            raise _Reject("SRC query has %d characters, limit %d; use fewer, more specific words" % (len(rest), SRC_MAX_QUERY))
        return SrcOp(line_no, raw, query=rest, here=here, since=since, until=until,
                     since_raw=since_raw, until_raw=until_raw)

    if op == "SUM":
        fields, rest = _take_fields(rest, op, {"c", "r"}, limits)
        if "r" not in fields:
            raise _Reject("SUM needs r= (usage: %s)" % usage)
        c, r = fields.get("c", []), fields["r"]
        both = sorted(set(i for i in c if isinstance(i, int)) & set(i for i in r if isinstance(i, int)))
        if both:
            raise _Reject("c= and r= overlap at %s; background blocks must not be replaced" % block_id.encode(both[0]))
        _check_text(rest, "focus", limits)
        return SumOp(line_no, raw, r=r, c=c, text=rest)

    expr, rest = _take_ids(rest)
    fm = _FIELD_RE.match(expr)
    if fm:
        key = _FIELD_NAMES.get(fm.group(1).lower())
        if key and key not in _OWN_FIELDS.get(op, set()):
            raise _Reject("%s does not take %s= (usage: %s)" % (op, key, usage))
        raise _Reject("%s needs block IDs first (usage: %s)" % (op, usage))
    try:
        ids = _ids(expr, op, limits, allow_lines=(op == "LOD"))
    except _Reject as exc:
        if op in ("FLD", "DRP") and expr:
            exc.ctx = (op, expr, rest)
        raise
    allowed = _OWN_FIELDS.get(op, set())
    fields, rest = _take_fields(rest, op, allowed, limits)
    if op == "FLD":
        if not rest:
            raise _Reject("FLD needs a stub text after the IDs (usage: %s)" % usage)
        _check_text(rest, "stub", limits)
        return FoldOp(line_no, raw, ids=ids, text=rest)
    if rest:
        raise _Reject("unexpected text '%s' after the IDs (usage: %s)" % (_clip(rest, 30), usage))
    if op == "LOD":
        return LoadOp(line_no, raw, ids=ids, r=fields.get("r", []))
    u = fields.get("u")
    if u is not None and (len(u) != 1 or not isinstance(u[0], int)):
        raise _Reject("u= takes exactly one block ID")
    return DropOp(line_no, raw, ids=ids, u=u[0] if u else None)


def _check_text(text, what, limits):
    if len(text) > limits.max_text:
        raise _Reject("%s has %d characters, limit %d (aim for %d); shorten it"
                      % (what, len(text), limits.max_text, limits.target_text))


def _clip(text, n):
    return text if len(text) <= n else text[:n] + "..."


def parse_ops(text, limits=DEFAULT_LIMITS, now=None):
    """Parse a ``context_ops`` string into one result per non-empty line, in order; never raises.

    Each result is a :class:`FoldOp`, :class:`LoadOp`, :class:`DropOp`, :class:`SumOp` or a
    :class:`LineError`; ``line_no`` is 1-based over all lines, empty ones included. One bad line does not
    stop the others. Syntax decisions:

    * lines are split like ``str.splitlines``; blank lines, surrounding blanks and lines starting with
      three backticks (code fences models add) are ignored;
    * code and field names are case-insensitive; fields ``c= r= u=`` also as ``context= replace= user=``;
      blanks around ``=`` are allowed (``r = B-a``), the value is one ID expression;
    * blanks after ``,`` and around ``..`` inside an ID expression are allowed, blanks inside one ID are not;
    * IDs are written as in block_id (``B-`` prefix required); duplicates collapse, order of writing kept; a range is kept as endpoints (``IdRange``),
      never expanded, and ``end`` may be smaller than ``start`` (resolution is up to 1014);
    * ``LOD`` alone also takes line ranges ``B-x:<from>-<to>`` and ``B-x:<from>-`` (1-based, inclusive; kept as
      :class:`block_id.LineRange`, checked against the block's line count by 1020) and the optional ``r=``/``replace=``;
    * ``FLD`` needs at least one ID and a non-empty stub; ``SUM`` needs ``r=``, the focus may be empty;
      ``LOD`` and ``DRP`` allow no free text after the IDs; ``DRP`` accepts a list or range, ``u=`` is one ID;
    * a field that the op does not take, a duplicate field or an unknown one-letter field is an error; the
      fields come directly after the code (SUM) or after the IDs (DRP) and are not recognised later in text;
    * ``c=`` and ``r=`` of one SUM must not name the same single ID (overlap through ranges is checked by 1014);
    * text longer than ``limits.max_text`` and ID lists above ``limits.max_ids`` are rejected, not cut;
    * ``SRC [s=here|all] [since=<when>] [until=<when>] [<query>]`` (tickets 1110, 1120): the fields come first, in any order;
      ``s=here`` limits the search to this session (``s=all``, the default, searches the whole database); ``since=``/``until=``
      bound the block creation time (absolute YYYY-MM-DD, ``today``, ``yesterday`` or ``<n>h/d/w`` back from now; day bounds cover
      the whole local day, relative values are points in time). The rest of the line is the query (at most 200 characters; the
      fields do not count). A word without '=' is the query, never a field; an unknown multi-letter word with '=' is query text
      too, an unknown single-letter field is an error. An empty query is allowed with at least one bound (the listing mode);
      a completely empty SRC is rejected. At most 3 SRC lines per call;
    * only the first ``limits.max_ops`` non-empty lines are parsed, one error stands for the rest.
    """
    if not isinstance(text, str):
        return [LineError(0, "", "line 0: context_ops must be a string with one op per line")]
    limits = limits if isinstance(limits, OpsLimits) else DEFAULT_LIMITS
    # Ticket 1120: ``now`` anchors relative SRC bounds (injected in tests); the real clock by default.
    now = time.time() if now is None else float(now)
    results = []  # type: List[Result]
    count = src_count = 0
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        count += 1
        if count > limits.max_ops:
            results.append(LineError(line_no, raw, "line %d: too many ops, limit %d per call; "
                                                   "send this and the following lines in another call"
                                     % (line_no, limits.max_ops)))
            break
        try:
            parsed = _parse_line(line_no, raw, line, limits, now)
            if isinstance(parsed, SrcOp):
                src_count += 1
                if src_count > SRC_MAX_LINES:
                    raise _Reject("at most %d SRC lines per call; send the others in another call" % SRC_MAX_LINES)
            results.append(parsed)
        except _Reject as exc:
            op, expr, rest = exc.ctx or ("", "", "")
            results.append(LineError(line_no, raw, "line %d: %s" % (line_no, exc), op, expr, rest))
        except Exception as exc:  # defensive: the parser must never raise
            results.append(LineError(line_no, raw, "line %d: cannot parse (%s)" % (line_no, type(exc).__name__)))
    return results


def format_errors(results):
    """Compact tool-result text for all :class:`LineError` entries (one per line); empty string if none."""
    return "\n".join(r.message for r in results if isinstance(r, LineError))
