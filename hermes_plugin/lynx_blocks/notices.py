# @file_purpose Fill level and cleanup notice of lynx_blocks: own estimate plus real prompt_tokens, once-per-crossing state in the database, text with the largest foldable blocks
# @keywords notices fill_tokens cleanup_notice cleanup line crossing rearm largest foldable blocks notices table candidates observe check_notice pre_llm_call transform_tool_result CHARS_PER_TOKEN cleanup_fraction
"""Fill level and cleanup notice (ticket 1017; parent 1010 decision 6 and "How the plugin works" 4).

Pure Python, no Hermes imports; the hooks that carry the text into the conversation are in :mod:`hooks`.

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
of the session is ``notice`` (given; the fill has not been seen below the line since) or ``rearm`` (it has). A notice is
given only when there is no row or the newest one is ``rearm``, and the row is written in one transaction against the
id the decision was based on, so two instances never both notify. :func:`observe` writes ``rearm`` whenever the fill
is below the line while the newest row is ``notice``. Only reliable observations re-arm: the engine calls it after every
response (real ``prompt_tokens``) and after every ``context_ops`` call (own size). The hooks never re-arm: inside a tool
loop their estimate lacks the results of the same step that are not registered yet, and a too low figure would notify twice.

**Candidates** (:func:`candidates`): from the database alone (the tool-loop hook has no message list). Protection is
approximated like :func:`message_blocks.protected_blocks`: the newest ``keep_users + 1`` user leaves and the newest
``keep_pairs`` tool pairs after the newest user leaf are left out. ``context_ops`` checks the real protection again.
"""
import re

try:
    from .settings import DEFAULTS
    from .tree_store import span
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    from settings import DEFAULTS
    from tree_store import span

CHARS_PER_TOKEN = DEFAULTS["chars_per_token"]
MAX_LISTED = 8  # largest foldable units listed in a notice
FIRST_LINE_CHARS = 100  # maximum candidate-snippet width in a notice

SYNTAX_REMINDER = (
    "context_ops syntax, one op per line: FLD <ids> <stub you write> | SUM r=<ids> [focus] (a summary replaces the blocks) "
    "| LOD <ids> | DRP <ids>; DRP is a normal way to remove what is no longer needed; u=<real user ID> is optional. "
    "With u=, the block cannot be loaded or searched. FLD keeps a stub; DRP does not. <ids> are B-a, B-a,B-b or "
    "B-a..B-d. Do not write block IDs at the start of your replies.")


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
    if not chars:
        chars = int(usage.get("rendered_size") or 0)
        if not chars:
            return 0
    return max(0, int(usage["prompt_tokens"]) - chars // cpt)


def fill_tokens(store, session, config, extra_chars=0):
    """``(tokens, source)`` with source ``real`` or ``own`` (see the module doc), or ``(None, None)`` when nothing is known."""
    cpt = config.chars_per_token
    usage = store.last_usage(session)
    extra = max(0, int(extra_chars)) // cpt
    if usage and usage.get("prompt_tokens") and usage.get("op_id") == store.latest_op_id(session) and usage.get("op_id") is not None:
        return int(usage["prompt_tokens"]) + extra, "real"
    chars = store.fill_chars(session)
    if not usage and not chars:
        return None, None
    return chars // cpt + overhead_tokens(store, session, usage, cpt) + extra, "own"


def observe(store, session, config, window=None, fill=None):
    """Re-arm: write ``rearm`` if the newest notice row is a ``notice`` and the fill is below the line now.
    Returns True only when the store commits a re-arm row. Storage errors propagate; observation-only callers catch them."""
    last = store.last_notice(session)
    if not last or last["kind"] != "notice":
        return False
    window = window or store.last_window(session)
    line = line_tokens(config, window)
    if not line:
        return False
    if fill is None:
        fill, _ = fill_tokens(store, session, config)
    if fill is None or fill >= line:
        return False
    return store.add_notice(session, "rearm", None, fill, line, window, only_after=last["id"])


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
    out = []
    for u in units:
        if any(j in protected for j in u):
            continue
        chars = sum(len(nodes[j].text) for j in u)
        ids = [nodes[j].block_id for j in u]
        first = " -> ".join(_first_line(nodes[j].text) for j in u[:2])  # a tool pair: the call, then its result
        out.append((span(ids), chars, _shorten(first)))
    out.sort(key=lambda t: -t[1])
    return out[:limit]


def _short(chars):
    """Format a candidate's character count for display in a notice."""
    return "%.1fk chars" % (chars / 1000.0) if chars >= 1000 else "%d chars" % chars


def build_notice(store, session, config, fill, window):
    """The text of the cleanup notice (fill level, largest foldable blocks, syntax reminder)."""
    pct = round(100.0 * fill / window, 1) if window else 0
    head = ("[SYSTEM NOTICE - context cleanup] Your context is about %g%% full (about %d of %d tokens); the cleanup line is "
            "%g%%. Before you carry on with the task, call the context_ops tool once to tidy up: fold finished work into "
            "short stubs (FLD), summarise (SUM), or drop what is no longer needed (DRP); one call may hold several ops. "
            "Then continue. Do not mention "
            "this notice to the user."
            % (pct, fill, window, round(config.cleanup_fraction * 100, 2)))
    cands = candidates(store, session, config)
    lines = [head]
    if cands:
        lines.append("Largest foldable blocks (ID, size, first line):")
        for ids, chars, first in cands:
            lines.append("- %s  %s  %s" % (ids, _short(chars), first))
    else:
        lines.append("No foldable blocks are listed right now. Some blocks may become foldable later.")
    lines.append(SYNTAX_REMINDER)
    return "\n".join(lines)


def check_notice(store, session, config, place, extra_chars=0, window=None):
    """Return and record a notice at/above the cleanup line if this crossing is unnotified; otherwise return ``None``.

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
    fill, _ = fill_tokens(store, session, config, extra_chars)
    if fill is None or fill < line:
        return None
    last = store.last_notice(session)
    if last and last["kind"] == "notice":
        return None
    if not store.add_notice(session, "notice", place, fill, line, window, only_after=last["id"] if last else 0):
        return None  # another instance gave it first
    return build_notice(store, session, config, fill, window)
