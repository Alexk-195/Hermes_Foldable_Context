# @file_purpose Fill level and cleanup notice of lynx_blocks: own estimate plus real prompt_tokens, once-per-crossing state in the database, text with the largest foldable blocks
# @keywords notices CONTEXT ENGINE NOTICE registered headline fill_tokens cleanup_notice cleanup line crossing rearm largest foldable blocks notices table candidates observe check_notice pre_llm_call select_context request-only CHARS_PER_TOKEN cleanup_fraction
"""Fill level and cleanup notice (ticket 1017; parent 1010 decision 6 and "How the plugin works" 4).

Pure Python, no Hermes imports. The text reaches the model outside tool results (ticket 1070): at turn start through the
``pre_llm_call`` hook of :mod:`hooks` (appended to the user message), inside a tool loop as a request-only message at the
end of the request, added by ``LynxBlocksEngine.select_context`` (never stored, never a block).

**Fill level** (:func:`fill_tokens`): two sources, combined.

* *real*: ``prompt_tokens`` of the newest request of the session (usage row, written by ``update_from_response``).
  It is exact for the frontier that request was built from, but it lags: rows added since (the new user message, tool
  results) are not in it, and after a fold it is too high.
* *own*: characters of the rendered frontier / ``chars_per_token`` plus the overhead (system prompt and tool schemas),
  measured as ``prompt_tokens`` minus the estimated frontier of the same request (:func:`overhead_tokens`). Rows that are not registered
  yet are not in it.

If no op was written since the real request (the usage row remembers the newest op ID) the frontier is unchanged
and the real figure is used, plus the characters the caller says were added since (``extra_chars``: the user message
at turn start, the tool result in a loop). Otherwise the own estimate plus ``extra_chars`` is used. Without any
usage row there is no overhead and no window: no notice.

**Once per crossing.** The state is the table ``notices`` (append-only, shared by all engine instances): the newest row
of the session is ``notice`` (given; the fill has not been seen below the line since) or ``rearm`` (it has). The first
notice is given only when there is no row or the newest one is ``rearm`` (further steps: see below), and the row is written in one transaction against the
id the decision was based on, so two instances never both notify. :func:`observe` writes ``rearm`` whenever the fill
is below the line while the newest row is ``notice``. Only reliable observations re-arm: the engine calls it after every
response (real ``prompt_tokens``) and after every ``context_ops`` call (own size). The hooks never re-arm: inside a tool
loop their estimate lacks the results of the same step that are not registered yet, and a too low figure would notify twice.

**Steps (ticket 1022).** Above the line the notice is repeated in steps of ``notice_step`` x window (default 10 % of the
window): ``level`` 1 is the crossing of the line, level 2 the first further step, and so on (:func:`notice_level`). The
newest ``notices`` row carries the level reached (column ``step``; older rows: 1 for ``notice``, 0 for ``rearm``). A
notice is given only when the level is higher than the one on that row, so there is at most one notice per step, and
each one is worded more urgently and lists the largest foldable blocks again (:func:`build_notice`; ticket 1024: each with a headline). :func:`observe`
writes a ``rearm`` row with the lower level when the fill falls back (below the line: level 0, the next crossing
notifies again; to a lower step: that step is notified again only after the fill climbs past it).

**Candidates** (:func:`candidates`): from the database alone (the tool-loop hook has no message list). Protection is
approximated like :func:`message_blocks.protected_blocks`: the newest ``keep_users + 1`` user leaves and the newest
``keep_pairs`` tool pairs after the newest user leaf are left out. ``context_ops`` checks the real protection again.
"""
import re

try:
    from . import headlines
    from .settings import DEFAULTS
    from .tree_store import span
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import headlines
    from settings import DEFAULTS
    from tree_store import span

CHARS_PER_TOKEN = DEFAULTS["chars_per_token"]
MAX_LISTED = 8  # largest foldable units listed in a notice
FIRST_LINE_CHARS = 100  # maximum candidate-snippet width in a notice

SYNTAX_REMINDER = (
    "context_ops syntax, one op per line: FLD <ids> <stub you write> "
    "| LOD <ids> (part: B-x:<from>-<to>) | DRP <ids> [<text>] | PRT <ids> (protect permanently: protected blocks can never be folded or dropped) | LST [<ids>] (list blocks with protection flags, read only); DRP is a normal way to remove what is no longer needed. "
    "A dropped block stays loadable by ID. FLD keeps a stub; DRP does not. <ids> are B-a, B-a,B-b or "
    "B-a..B-d. %s To see folded content again use LOD, do not re-read the file.")
NO_ECHO = {"prefix": "Do not write block IDs at the start of your replies.",
           "suffix": "Do not write block IDs in your replies.",
           "tools_only": "Do not write block IDs at the start of your replies."}


def line_tokens(config, window):
    """The cleanup line in tokens (0 = no line)."""
    return int(config.cleanup_fraction * window) if window and config.cleanup_fraction else 0


def overhead_tokens(store, session, usage, cpt):
    """System prompt and tool schemas in tokens (0 without a usage row): the real ``prompt_tokens`` of that request minus
    the frontier it was built from (the frontier as of the op ID the usage row remembers) in estimated tokens. Rows
    from before ticket 1017 have no op ID; they fall back to ``rendered_size``, which includes the system prompt and so
    leaves it out of the overhead (too low)."""
    if not usage or not usage.get("prompt_tokens"):
        return 0
    chars = store.fill_chars(session, usage["op_id"]) if usage.get("op_id") else 0
    notice = int(usage.get("notice_chars") or 0) // cpt  # the request-only notice of that request is not in the frontier
    if not chars:
        chars = int(usage.get("rendered_size") or 0)
        if not chars:
            return 0
    return max(0, int(usage["prompt_tokens"]) - notice - chars // cpt)


def fill_tokens(store, session, config, extra_chars=0, registered=False):
    """``(tokens, source)`` with source ``real`` or ``own`` (see the module doc), or ``(None, None)`` when nothing is known.
    ``registered``: the rows ``extra_chars`` stands for are already leaves in the database (ticket 1070: ``select_context``
    registers them before it asks), so the own estimate has them and only the real figure needs the extra characters."""
    cpt = config.chars_per_token
    usage = store.last_usage(session)
    extra = max(0, int(extra_chars)) // cpt
    if usage and usage.get("prompt_tokens") and usage.get("op_id") == store.latest_op_id(session) and usage.get("op_id") is not None:
        return int(usage["prompt_tokens"]) - int(usage.get("notice_chars") or 0) // cpt + extra, "real"
    chars = store.fill_chars(session)
    if not usage and not chars:
        return None, None
    return chars // cpt + overhead_tokens(store, session, usage, cpt) + (0 if registered else extra), "own"


def step_tokens(config, window):
    """Size of one notice step in tokens (0 = no repeated notices)."""
    step = getattr(config, "notice_step", 0) or 0
    return int(step * window) if window and step > 0 else 0


def notice_level(fill, line, step):
    """0 below the line, 1 from the line up to one step above it, 2 for the next step, and so on (always 1 without steps)."""
    if not line or fill is None or fill < line:
        return 0
    return 1 + int((fill - line) // step) if step else 1


def _reached(row):
    """The notice level a ``notices`` row stands for (0 without a row)."""
    if not row:
        return 0
    if row.get("step") is not None:
        return int(row["step"])
    return 1 if row["kind"] == "notice" else 0


def observe(store, session, config, window=None, fill=None):
    """Re-arm: write ``rearm`` if the fill is below the level the newest notice row stands for (below the line: level 0).
    Returns True only when the store commits a re-arm row. Storage errors propagate; observation-only callers catch them."""
    last = store.last_notice(session)
    reached = _reached(last)
    if not reached:
        return False
    window = window or store.last_window(session)
    line = line_tokens(config, window)
    if not line:
        return False
    if fill is None:
        fill, _ = fill_tokens(store, session, config)
    if fill is None:
        return False
    level = notice_level(fill, line, step_tokens(config, window))
    if level >= reached:
        return False
    return store.add_notice(session, "rearm", None, fill, line, window, only_after=last["id"], step=level)


_LABEL = re.compile(r"^\[[^\]]*\]\s*")


def _first_line(text):
    """First non-empty line of a rendered node without its ``[B-x]`` label."""
    for raw in text.splitlines():
        line = _LABEL.sub("", raw.strip(), count=1)
        if line:
            return line
    return ""


def _shorten(line, n=FIRST_LINE_CHARS):
    """Limit a candidate's display label, adding an ellipsis when it is truncated."""
    return line if len(line) <= n else line[:n - 3] + "..."


def candidates(store, session, config, limit=MAX_LISTED):
    """Return up to ``limit`` foldable frontier units, largest first.

    Each tuple is ``(ID span, summed text characters, first-line label)``. A
    tool call and its results are one unit; protection here is approximate,
    and ``context_ops`` checks the actual protection before folding.
    """
    nodes = store.render(session)
    if not nodes:
        return []
    users = [i for i, n in enumerate(nodes) if n.kind == "leaf" and n.role == "user"]
    protected = set()
    for i in users[-(config.keep_users + 1):] if config.keep_users >= 0 else []:
        protected.add(i)
    start = users[-1] if users else -1
    pair_of = {}
    for i, n in enumerate(nodes):
        if n.kind == "leaf" and n.role in ("assistant", "tool"):
            row = store.conn.execute("SELECT pair_of FROM blocks WHERE id = ?", (n.block_id,)).fetchone()
            pair_of[i] = row[0] if row and row[0] else None
    index = {n.block_id: i for i, n in enumerate(nodes)}
    units, seen = [], set()
    for i, n in enumerate(nodes):
        if i in seen:
            continue
        group = [i]
        if n.role == "assistant" and any(p == n.block_id for p in pair_of.values()):
            group += [index[nodes[j].block_id] for j, p in pair_of.items() if p == n.block_id and j != i]
        elif n.role == "tool" and pair_of.get(i) in index:
            continue  # handled with its call
        group = sorted(set(group))
        seen.update(group)
        units.append(group)
    calls = [u for u in units if len(u) > 1 and u[0] > start]
    if config.keep_pairs > 0:
        for u in calls[-config.keep_pairs:]:
            protected.update(u)
    permanent = store.protected_ids(session)  # ticket 1180: PRT blocks can never be folded
    out = []
    for u in units:
        if any(j in protected for j in u) or any(nodes[j].block_id in permanent for j in u):
            continue
        chars = sum(len(nodes[j].text) for j in u)
        ids = [nodes[j].block_id for j in u]
        # a headline (ticket 1024): tool, file path / command, first line and size of a tool result; start of a message
        shown = headlines.list_headlines(store, ids, FIRST_LINE_CHARS)
        out.append((span(ids), chars, _shorten("; ".join(h for _, h in shown[:2]), FIRST_LINE_CHARS + 30)))
    out.sort(key=lambda t: -t[1])
    return out[:limit]


def _short(chars):
    """Format a candidate's character count for display in a notice."""
    return "%.1fk chars" % (chars / 1000.0) if chars >= 1000 else "%d chars" % chars


NOTICE_PREFIX = "Operator request: context cleanup"  # the system prompt block (engine.py) names this wording
URGENCY = (
    "Please call context_ops once now, before you carry on with the task, to tidy up: fold finished work into short stubs "
    "(FLD), or drop what is no longer needed (DRP); one call may hold several ops. Then continue.",
    "REMINDER: please call context_ops now, before the next tool call; the context kept growing after the first request. "
    "Fold the largest finished blocks below (FLD) or drop them (DRP). Then continue.",
    "URGENT: your next call must be context_ops; the context is still growing and the cleanup has not happened. Fold or "
    "drop the largest blocks below. Do not read or fetch anything else first.",
)
EXAMPLE = ("context_ops is one of your own tools, listed with read_file and the others: call it by name, not through "
           "tool_search or tool_call. Example call: context_ops with ops = \"FLD %s %s\".")
EXAMPLE_STUB = "finished, result not needed"
SKILL_HINT = "If unsure how to tidy up, load the skill context-cleanup first (skill_view)."  # first notice of a crossing only
EMERGENCY_WARNING = (
    "At %g%% of the window the system folds the oldest blocks itself, into summaries (or, if no summary can be written, "
    "stubs that list headlines); choosing what to fold or drop yourself keeps what you still need.")


def notices_in_cycle(store, session):
    """Notices given since the fill was last seen below the line (rows after the newest ``rearm`` with step 0)."""
    count = 0
    for row in store.conn.execute("SELECT kind, step FROM notices WHERE session = ? ORDER BY id DESC", (session,)):
        if row["kind"] == "rearm" and not row["step"]:
            break
        count += row["kind"] == "notice"
    return count


def protection_summary(config, permanent):
    """``protected now: current and last 2 user messages, newest 3 tool pairs, 4 PRT`` (ticket 1250): the transient rules that
    are active with the configured numbers and the count of permanent ones in the context. No tag per block carries the
    transient ones (they change every turn; a tag would break the prompt cache); ``LST`` shows the flag per block."""
    users, pairs = getattr(config, "keep_users", 0), getattr(config, "keep_pairs", 0)
    parts = ["current and last %d user messages" % users if users > 0 else "current user message"]
    if pairs > 0:
        parts.append("newest %d tool pairs" % pairs if pairs != 1 else "newest tool pair")
    parts.append("the running context_ops call")
    if permanent:
        parts.append("%d PRT" % permanent)
    return "protected now: " + ", ".join(parts)


def build_notice(store, session, config, fill, window, level=None):
    """The text of the cleanup notice (fill level, largest foldable blocks, syntax reminder). ``level``: how many notices
    this one is since the fill was last below the line (1 = the first; default: this one comes after the ones in the
    database): every one is worded more urgently than the one before."""
    if level is None:
        level = notices_in_cycle(store, session) + 1
    pct = round(100.0 * fill / window, 1) if window else 0
    urgency = URGENCY[min(max(level, 1), len(URGENCY)) - 1]
    title = NOTICE_PREFIX if level <= 1 else "%s, reminder %d" % (NOTICE_PREFIX, level - 1)
    cands = candidates(store, session, config)
    example = EXAMPLE % (cands[0][0] if cands else "B-a..B-d", EXAMPLE_STUB)
    head = ("%s. %s Your context is about %g%% full (about %d of %d tokens); the cleanup line is %g%%. %s "
            "Do not mention this request to the user."
            % (title, urgency, pct, fill, window, round(config.cleanup_fraction * 100, 2), example))
    if level <= 1:
        head += " " + SKILL_HINT
    lines = [head]
    if level > 1 and getattr(config, "emergency_fraction", 0):
        lines.append(EMERGENCY_WARNING % round(config.emergency_fraction * 100, 2))
    if cands:
        lines.append("Largest foldable blocks (ID, size, first line):")
        for ids, chars, first in cands:
            lines.append("- %s  %s  %s" % (ids, _short(chars), first))
    else:
        lines.append("No foldable blocks are listed right now. Some blocks may become foldable later.")
    left_out = len(store.protected_ids(session) & set(store.frontier(session)))  # ticket 1240
    lines.append(protection_summary(config, left_out))  # ticket 1250: end of the request, so the cached prefix is untouched
    if left_out:
        lines.append("%d permanently protected block%s (tag PRT) left out of this list." % (left_out, "" if left_out == 1 else "s"))
    lines.append(SYNTAX_REMINDER % NO_ECHO.get(getattr(config, "id_style", "prefix"), NO_ECHO["prefix"]))
    return "\n".join(lines)


def standing_notice(store, session, config, extra_chars=0, window=None):
    """The notice to repeat on this request (ticket 1070), or None. A request-only notice is shown again on every request
    while the newest ``notices`` row is a ``notice`` (given since the fill was last below the line), the fill is still at or
    above the cleanup line and the model has applied no ``context_ops`` op (author ``main_llm``) since that row was written.
    Writes nothing: rows are written only by :func:`check_notice` at a new crossing or step. The text is built again
    (current fill and largest blocks) with the wording level of the row. ``extra_chars`` are rows registered since the last
    usage row."""
    if not session or not config.cleanup_fraction:
        return None
    last = store.last_notice(session)
    if not last or last["kind"] != "notice":
        return None
    window = window or store.last_window(session)
    line = line_tokens(config, window)
    if not line:
        return None
    fill, _ = fill_tokens(store, session, config, extra_chars, True)
    if fill is None or fill < line:
        return None
    if store.conn.execute("SELECT 1 FROM ops WHERE session = ? AND author = 'main_llm' AND result = 'applied' "
                          "AND created_at >= ? LIMIT 1", (session, last["created_at"])).fetchone():
        return None  # the model has tidied up since this crossing
    return build_notice(store, session, config, fill, window, max(notices_in_cycle(store, session), 1))


def check_notice(store, session, config, place, extra_chars=0, window=None, registered=False):
    """Return and record a notice at/above the cleanup line if this crossing is unnotified; otherwise return ``None``.
    ``registered``: see :func:`fill_tokens` (the in-loop call of ``select_context``, ticket 1070).

    The append is guarded by the last notice ID so concurrent instances cannot
    both notify. ``place`` (``turn_start`` or ``tool_loop``) is logged. Hooks
    catch storage errors to fail quietly.
    """
    if not session or not config.cleanup_fraction:
        return None
    window = window or store.last_window(session)
    line = line_tokens(config, window)
    if not line:
        return None
    fill, _ = fill_tokens(store, session, config, extra_chars, registered)
    if fill is None or fill < line:
        return None
    level = notice_level(fill, line, step_tokens(config, window))
    last = store.last_notice(session)
    if level <= _reached(last):
        return None  # this step was notified already
    wording = notices_in_cycle(store, session) + 1  # counted before this row is written
    if not store.add_notice(session, "notice", place, fill, line, window, only_after=last["id"] if last else 0,
                            step=level):
        return None  # another instance gave it first
    return build_notice(store, session, config, fill, window, wording)
