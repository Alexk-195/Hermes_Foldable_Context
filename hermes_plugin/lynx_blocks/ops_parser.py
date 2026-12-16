# @file_purpose Parser and syntax validation of the context_ops DSL string: FLD LOD DRP SRC lines to parsed ops or line errors
# @keywords ops_parser parse_ops format_errors OpsLimits FoldOp LoadOp DropOp LineError context_ops DSL FOLD LOAD DROP SEARCH SRC since= until= alias u= stub max_ops
"""Parser for the ``context_ops`` tool argument (ticket 1013, grammar from ticket 1010 "Operations").

Pure Python, no Hermes imports and no database access: whether a block exists, is protected, how large it is
and whether tool call/result pairs stay together is checked later (ticket 1014).

Grammar, one op per line (``<ids>`` = block IDs, lists and ranges as in :func:`block_id.parse_id_items`; a range stays
an :class:`block_id.IdRange`, resolved against the context by ticket 1014)::

    FLD <ids> <stub>                  fold; stub is required free text
    LOD <ids> [r=<ids>] [<text>]      load; <ids> may also hold line ranges B-x:<from>-<to> / B-x:<from>-;
                                      optional r= (alias replace=) drops the old copies in the same op (ticket 1020)
    DRP <ids> [<text>]                drop any unprotected block; optional text is the reason (ticket 1190; the older form
                                      reason=<text> still works); u= was removed (ticket 1220) and is rejected
    PRT <ids> [<text>]                permanently protect blocks (ticket 1180); alias PROTECT
    LST [<ids>] [<text>]              read-only block list (ticket 1250); alias LIST; without IDs the whole context

Every op line has one shape: ``CODE <ids> [fields] [<text>]``. The text is the rest of the line: the stub of FLD (required),
the reason of DRP, a note of LOD and PRT (kept in ``ops.raw`` only). Only FLD needs it. A block ID in the text position is
rejected (a missing comma would otherwise be swallowed silently).
    SRC [s=here|all] [since=<when>] [until=<when>] [<query>]
                                      full-text search over the stored blocks (ticket 1110); s=here = this session only;
                                      since/until bound the block creation time (ticket 1120). <when> is an absolute date
                                      YYYY-MM-DD, `today`, `yesterday`, or <n>h/<n>d/<n>w (back from now). Fields come
                                      first, in any order, each at most once; a word without '=' is the query; an empty
                                      query with at least one time bound lists the newest blocks in the range

Long names ``FOLD LOAD DROP SEARCH PROTECT`` are case-insensitive aliases of the codes (codes are case-insensitive
too); the parsed op always carries the canonical code. See ``parse_ops`` for every syntax decision.

Defaults of :class:`OpsLimits`: 50 ops per call, 200 items (IDs or ranges) per field; a stub should have at most
``target_text`` (500 characters, the maximum the model is told; shorter is preferred) and is only rejected above
``max_text`` (1500 characters). The gap avoids rejecting a slightly long text and making the model write it again. A violated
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

CODES = ("FLD", "LOD", "DRP", "SRC", "PRT", "LST")
ALIASES = {"FOLD": "FLD", "LOAD": "LOD", "DROP": "DRP", "SEARCH": "SRC", "PROTECT": "PRT", "LIST": "LST"}

# Ticket 1250: the rules under which an op line is rejected. Every rejection of one of these kinds ends with ``(rule: <name>)``;
# the model-facing texts (system prompt block, tool description) are built from this table, README and skill name the same
# keys, and a test compares them with the reasons the code produces. ``tool``: wording in the tool description
# (``{users}``, ``{pairs}``, ``{ids}``, ``{ops}``, ``{stub}`` are the defaults); ``sys``: shortest form for the system prompt.
RULES = {
    "system": {"tool": "system prompt", "sys": "the system prompt"},
    "user": {"tool": "current and last {users} real user messages", "sys": "current and last user messages"},
    "recent": {"tool": "newest {pairs} tool pairs of this turn", "sys": "newest tool pairs"},
    "running": {"tool": "this context_ops call", "sys": "this call"},
    "PRT": {"tool": "blocks tagged PRT", "sys": "PRT blocks"},
    "pair": {"tool": "tool call without its result or the reverse", "sys": "half a tool pair"},
    "context": {"tool": "unknown IDs, blocks not in the context (LOD first), range ends outside it",
                "sys": "blocks not in context"},
    "limit": {"tool": "more than {ids} IDs, {ops} ops, stub over {stub} characters", "sys": "limits"},
    "load": {"tool": "LOD over the room before the cleanup line, nothing to load", "sys": "LOD too large"},
}


def rule_list(form):
    """The rejection rules as text for the model (ticket 1250). ``form`` ``"tool"``: ``name: wording; ...`` with the default numbers
    (tool description); ``"sys"``: the shortest wording, comma separated (system prompt block)."""
    numbers = {"users": DEFAULTS["protect_users"], "pairs": DEFAULTS["protect_pairs"], "ids": DEFAULTS["ops"]["max_ids"],
               "ops": DEFAULTS["ops"]["max_ops"], "stub": DEFAULTS["ops"]["max_text"]}
    if form == "sys":
        return ", ".join(r["sys"] for r in RULES.values())
    return "; ".join("%s: %s" % (name, r["tool"].format(**numbers)) for name, r in RULES.items())


def rule_tag(rule):
    """`` (rule: <name>)``, appended to a rejection of that kind."""
    assert rule in RULES, rule
    return " (rule: %s)" % rule
SRC_MAX_QUERY = 200  # characters of a SRC query (ticket 1110); the since=/until= fields do not count (ticket 1120)
SRC_MAX_LINES = 3  # SRC lines accepted per call
_FIELD_NAMES = {"r": "r", "replace": "r", "u": "u", "user": "u"}
_FIELD_RE = re.compile(r"([A-Za-z]+)\s*=\s*")
_OWN_FIELDS = {"LOD": {"r"}}  # fields (after the IDs) per op
_USAGE = {
    "FLD": "FLD <ids> <stub>",
    "LOD": "LOD <ids> [replace=<ids>] [<text>]",
    "DRP": "DRP <ids> [<text>]",
    "PRT": "PRT <ids> [<text>]",
    "SRC": "SRC [s=here|all] [since=<when>] [until=<when>] <query>",
    "LST": "LST [<ids>] [<text>]",
}
_EXAMPLES = {  # ticket 1240: a corrected example line shown with a rejected line
    "FLD": "FLD B-7K3Q..B-2N8P finished, result not needed",
    "LOD": "LOD B-7K3Q",
    "DRP": "DRP B-7K3Q,B-8M2P no longer needed",
    "PRT": "PRT B-7K3Q",
    "LST": "LST B-7K3Q..B-2N8P",
}
_NO_U = "DRP no longer takes u=; write DRP <ids> <text>"  # ticket 1220: the one message for any u= field
_U_RE = re.compile(r"(?:u|user)\s*=", re.I)
_REASON_RE = re.compile(r"reason\s*=\s*(.*)\Z", re.I | re.S)  # DRP only (ticket 1190): the remainder of the line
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
    list_rows: int = DEFAULTS["ops"]["list_rows"]  # rows of one LST (ticket 1250); more are counted, not shown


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
    """``LOD <ids> [r=<ids>] [<text>]``: ``ids`` items (``int``, ``IdRange`` or ``LineRange``), ``r`` the blocks dropped by
    the op, ``note`` the optional free text (metadata only)."""

    line_no: int
    raw: str
    ids: List[int]
    r: List[int] = field(default_factory=list)
    note: Optional[str] = None
    code: str = field(default="LOD", init=False)


@dataclass
class DropOp:
    """``DRP <ids> [<text>]``: ``reason`` is the optional explanation (ticket 1190), metadata only. ``u`` is always
    None for new drops (ticket 1220 removed ``u=``); the attribute stays so that old rows and code reading it keep working."""

    line_no: int
    raw: str
    ids: List[int]
    u: Optional[int] = None
    reason: Optional[str] = None
    code: str = field(default="DRP", init=False)


@dataclass
class ProtectOp:
    """``PRT <ids> [<text>]`` (ticket 1180): permanently protect the named frontier blocks; ``note`` is optional free text."""

    line_no: int
    raw: str
    ids: List[int]
    note: Optional[str] = None
    code: str = field(default="PRT", init=False)


@dataclass
class ListOp:
    """``LST [<ids>] [<text>]`` (ticket 1250): read-only block list; ``ids`` empty = the whole frontier; ``note`` free text (ignored)."""

    line_no: int
    raw: str
    ids: List[int] = field(default_factory=list)
    note: Optional[str] = None
    code: str = field(default="LST", init=False)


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


ParsedOp = Union[FoldOp, LoadOp, DropOp, SrcOp, ProtectOp, ListOp]
Result = Union[ParsedOp, LineError]


class _Reject(Exception):
    """Internal: a line is invalid; the message is the part after ``line N: ``. ``ctx`` is ``(op, expr, rest)`` when the
    IDs of a FLD/DRP line were the problem (ticket 1100)."""

    ctx = None
    example = False  # True: parse_ops appends a corrected example line of the op (ticket 1240)


def _reject_ex(message):
    """A _Reject that gets the op's example line appended (the expected shape was not met)."""
    exc = _Reject(message)
    exc.example = True
    return exc


_ATOM = (r"(?:[\[\u27e6]\s*)?(B-[0-9A-Za-z]+(?::\d*-\d*)?)(?:\s+PRT\b)?\s*[\]\u27e7]?(?:[ \t]+PRT\b)?")
_SEP = r"\s*(?:,|\.{2,3}|\u2026)\s*"
_HEAD = re.compile(_ATOM + "(?:" + _SEP + _ATOM + ")*", re.I)
_ATOM_RE = re.compile(_ATOM, re.I)
_SEP_RE = re.compile(_SEP)
_LEAD_PUNCT = re.compile(r"[:;,.\-\u2013\u2014]+(?=\s)\s*")


def _take_ids(s):
    """Split a leading ID expression off ``s``; returns ``(expression, rest)``.

    Tolerant (ticket 1240): every ID may be written as ``B-x``, ``[B-x]``, ``[B-x PRT]``, ``⟦B-x PRT⟧``, ``B-x PRT``
    (any case); a ``PRT`` word right after an ID belongs to the tag, never to the text. The expression is returned in
    plain form (``B-a,B-b`` / ``B-a..B-d``), blanks around ``,`` and ``..`` are fine, a ``:`` ``;`` ``-`` or ``.`` between
    the IDs and the text is dropped. Anything else keeps the older blank-free token behaviour so that its errors stay.
    """
    s = s.lstrip()
    m = _HEAD.match(s)
    if m and (m.end() >= len(s) or s[m.end() - 1].isspace() or s[m.end()].isspace() or _LEAD_PUNCT.match(s, m.end())):
        text = m.group()
        out, pos = [], 0
        while True:
            a = _ATOM_RE.match(text, pos)
            out.append(a.group(1))
            pos = a.end()
            sep = _SEP_RE.match(text, pos)
            if not sep:
                break
            out.append("," if "," in sep.group() else "..")
            pos = sep.end()
        rest = s[m.end():].lstrip()
        p = _LEAD_PUNCT.match(rest)
        if p:
            rest = rest[p.end():]
        return "".join(out), rest.strip()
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
        raise _reject_ex("%s needs block IDs" % what)
    try:
        return block_id.parse_id_items(expr, max_items=limits.max_ids, allow_lines=allow_lines)
    except block_id.BlockIdListError as exc:
        parts = []
        for item, reason in exc.errors:
            if reason.startswith(("more than", "empty item")):
                parts.append("%s %s%s" % (what, item + ": " if item else "", reason))
            else:
                parts.append("invalid ID %s (%s)" % (item or "''", _shorten(reason)))
        too_many = any(reason.startswith("more than") for _, reason in exc.errors)
        raise _reject_ex("; ".join(parts) + " - expected B-<id>, lists with ',' and ranges B-a..B-d"
                         + (", line ranges B-x:<from>-<to> or B-x:<from>-" if allow_lines else "")
                         + (rule_tag("limit") if too_many else "")) from None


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
    word = parts[0].upper().rstrip(":")  # "FLD: B-a stub" is read as "FLD B-a stub" (ticket 1240)
    rest = parts[1].strip() if len(parts) > 1 else ""
    op = ALIASES.get(word, word)
    if op == "SUM":
        raise _Reject("SUM was removed; fold blocks with FLD: FLD <ids> <stub>")
    if op not in CODES:
        raise _Reject("unknown op %s (use FLD, LOD, DRP, SRC, PRT, LST); e.g. %s" % (_clip(parts[0], 20), _EXAMPLES["FLD"]))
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

    if op == "LST":
        return _parse_list(line_no, raw, rest, limits)

    expr, rest = _take_ids(rest)
    fm = _FIELD_RE.match(expr)
    if fm:
        key = _FIELD_NAMES.get(fm.group(1).lower())
        if op == "DRP" and key == "u":
            raise _Reject(_NO_U)
        if key and key not in _OWN_FIELDS.get(op, set()):
            raise _Reject("%s does not take %s= (usage: %s)" % (op, key, usage))
        raise _reject_ex("%s needs block IDs first (usage: %s)" % (op, usage))
    try:
        ids = _ids(expr, op, limits, allow_lines=(op == "LOD"))
    except _Reject as exc:
        if op in ("FLD", "DRP") and expr:
            exc.ctx = (op, expr, rest)
        raise
    if op == "DRP" and _U_RE.match(rest):
        raise _Reject(_NO_U)
    allowed = _OWN_FIELDS.get(op, set())
    fields, rest = _take_fields(rest, op, allowed, limits)
    if op == "FLD":
        if not rest:
            raise _reject_ex("FLD needs a stub text after the IDs (usage: %s)" % usage)
        _reject_ids_as_text(rest, op, usage, limits)
        _check_text(rest, "stub", limits)
        return FoldOp(line_no, raw, ids=ids, text=rest)
    reason = None
    note = None
    if op == "DRP":
        rm = _REASON_RE.match(rest)
        if rm:  # older form (ticket 1190): reason=<text> takes the remainder of the line
            reason = rm.group(1).strip()
            if not reason:
                raise _Reject("reason= needs text (usage: %s)" % usage)
            rest = ""
    if rest:
        _reject_ids_as_text(rest, op, usage, limits)
        _check_text(rest, "reason" if op == "DRP" else "text", limits)
        if op == "DRP":
            reason = rest  # every op line is CODE <ids> [fields] [<text>]; for DRP the text is the reason
        else:
            note = rest
    elif reason is not None:
        _check_text(reason, "reason", limits)
    if op == "PRT":
        return ProtectOp(line_no, raw, ids=ids, note=note)
    if op == "LOD":
        return LoadOp(line_no, raw, ids=ids, r=fields.get("r", []), note=note)
    return DropOp(line_no, raw, ids=ids, reason=reason)


_LST_ID_START = re.compile(r"[\[\u27e6]?\s*B-[0-9A-Za-z]{2,}(?:[,:.\]\u27e7\s]|$)", re.I)


def _parse_list(line_no, raw, rest, limits):
    """``LST [<ids>] [<text>]`` (ticket 1250). Tolerant: IDs separated by blanks are one list, words that are no ID
    (``LST all``, ``LST everything``) are the free text, and a later word that does not read as an ID ends the IDs."""
    exprs = []
    while rest and _LST_ID_START.match(rest):
        expr, tail = _take_ids(rest)
        if exprs:  # a later token: only a good ID joins the list
            try:
                _ids(expr, "LST", limits)
            except _Reject:
                break
        exprs.append(expr)
        rest = tail
    ids = _ids(",".join(exprs), "LST", limits) if exprs else []
    if rest:
        _check_text(rest, "text", limits)
    return ListOp(line_no, raw, ids=ids, note=rest or None)


_ID_LIKE = re.compile(r"B-[0-9A-Z]{2,}(?:[,:]|\.\.|$)")


def _reject_ids_as_text(rest, op, usage, limits):
    """The text position holds a block ID: most likely IDs separated by blanks instead of commas. Reject instead of
    swallowing the IDs as a note."""
    first = rest.split(None, 1)[0].rstrip(",.;").lstrip("[\u27e6")
    if not _ID_LIKE.match(first):  # anything shaped like an ID, valid or mistyped; ordinary words ("B-tree") pass
        return
    raise _reject_ex("unexpected block ID '%s' after the IDs: separate several IDs with ',' or use a range B-a..B-d "
                  "(usage: %s)" % (_clip(first, 30), usage))


def _check_text(text, what, limits):
    if len(text) > limits.max_text:
        raise _Reject("%s has %d characters, limit %d (aim for %d); shorten it%s"
                      % (what, len(text), limits.max_text, limits.target_text, rule_tag("limit")))


def _clip(text, n):
    return text if len(text) <= n else text[:n] + "..."


_LIST_MARK = re.compile(r"^(?:[-*\u2022>]+|\d+[.)])\s+(?=[A-Za-z]{3,6}:?(?:\s|$))")


def parse_ops(text, limits=DEFAULT_LIMITS, now=None):
    """Parse a ``context_ops`` string into one result per non-empty line, in order; never raises.

    Each result is a :class:`FoldOp`, :class:`LoadOp`, :class:`DropOp`, :class:`SrcOp` or a
    :class:`LineError`; ``line_no`` is 1-based over all lines, empty ones included. One bad line does not
    stop the others. Syntax decisions:

    * lines are split like ``str.splitlines``; blank lines, surrounding blanks and lines starting with
      three backticks (code fences models add) are ignored;
    * code and field names are case-insensitive; fields ``r= u=`` also as ``replace= user=``;
      blanks around ``=`` are allowed (``r = B-a``), the value is one ID expression;
    * blanks after ``,`` and around ``..`` inside an ID expression are allowed, blanks inside one ID are not;
    * IDs are written as in block_id (``B-`` prefix required); duplicates collapse, order of writing kept; a range is kept as endpoints (``IdRange``),
      never expanded, and ``end`` may be smaller than ``start`` (resolution is up to 1014);
    * ``LOD`` alone also takes line ranges ``B-x:<from>-<to>`` and ``B-x:<from>-`` (1-based, inclusive; kept as
      :class:`block_id.LineRange`, checked against the block's line count by 1020) and the optional ``r=``/``replace=``;
    * ``FLD`` needs at least one ID and a non-empty stub;
      ``LOD`` and ``DRP`` allow no free text after the IDs; ``DRP`` accepts a list or range, ``u=`` is one ID, and an
      optional final ``reason=<text>`` (ticket 1190) takes the rest of the line (at most ``max_text`` characters, not empty);
    * a field that the op does not take, a duplicate field or an unknown one-letter field is an error; the
      fields come after the IDs (DRP, LOD) and are not recognised later in text;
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
        line = _LIST_MARK.sub("", line, count=1) or line  # "- FLD ...", "1. FLD ..." (ticket 1240)
        count += 1
        if count > limits.max_ops:
            results.append(LineError(line_no, raw, "line %d: too many ops, limit %d per call; "
                                                   "send this and the following lines in another call%s"
                                     % (line_no, limits.max_ops, rule_tag("limit"))))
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
            msg = "line %d: %s" % (line_no, exc)
            if exc.example:
                word = line.split(None, 1)[0].upper().rstrip(":")
                ex = _EXAMPLES.get(ALIASES.get(word, word))
                if ex:
                    msg += "; example: " + ex
            results.append(LineError(line_no, raw, msg, op, expr, rest))
        except Exception as exc:  # defensive: the parser must never raise
            results.append(LineError(line_no, raw, "line %d: cannot parse (%s)" % (line_no, type(exc).__name__)))
    return results


def format_errors(results):
    """Compact tool-result text for all :class:`LineError` entries (one per line); empty string if none."""
    return "\n".join(r.message for r in results if isinstance(r, LineError))
