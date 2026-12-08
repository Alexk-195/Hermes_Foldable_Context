# @file_purpose Deterministic one-line headlines of blocks (no LLM, computed at render time, never stored): tool name, main argument, first meaningful line, size; start of message texts
# @keywords headlines headline leaf_headline unit_headlines list_headlines main_argument parse_calls tool result file path command query first meaningful line size hides children fallback stub re-read hint folded_reads
"""Headlines of blocks (ticket 1024; parent 1010 "Central concept").

Pure Python, no Hermes imports. A headline is computed from the block content (files) and the tool pair edges, every time
it is needed; nothing is stored, so a rule change applies to old blocks too. Used by:

* the fallback stub of an emergency fold when no summary could be written (:func:`list_headlines`),
* the cleanup notice (largest foldable blocks),
* the result of ``DRP`` on a stub (what becomes hidden),
* the re-read hint (:func:`folded_reads`).

A leaf that has an abstract (ticket 1025: a large block with its model-written summary, see :mod:`abstracts`) shows the abstract
where the rules below take the first meaningful line or the start of the text; headlines stay the fallback for leaves without one.

Rules: a *tool result* is ``<tool> <main argument>: <first meaningful line> (<size>)``; the tool and its argument come from
the call of its pair (the assistant leaf ``[tool call name] {json}``), the main argument is a file path, a command or a
query. A *message* is ``<role>: <start of its text>``. An inner node or loaded block gives the first line of its text.
"""
import json
import re

try:
    from . import block_id
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    import block_id

ABSTRACT_WIDTH = 170  # minimum width of the headline of a leaf that has an abstract
WIDTH = 110  # default width of one headline in characters
_ARG_KEYS = ("path", "file_path", "filepath", "file", "filename", "command", "cmd", "query", "pattern", "url", "q",
             "name", "text", "prompt")
_RESULT_KEYS = ("error", "output", "content", "stdout", "result", "message", "text", "data")
_CALL = re.compile(r"^\[tool call ([^\]]+)\] ?(.*)$")
_LABEL = re.compile(r"^\[[^\]]*\]\s*")


def shorten(text, n=WIDTH):
    """One line: whitespace collapsed, cut at ``n`` characters with an ellipsis."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= n else flat[:max(0, n - 3)] + "..."


def size_text(text):
    """``12.3k chars, 410 lines`` (``850 chars, 12 lines``)."""
    chars = len(text)
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    size = "%.1fk chars" % (chars / 1000.0) if chars >= 1000 else "%d chars" % chars
    return "%s, %d line%s" % (size, lines, "" if lines == 1 else "s")


def first_meaningful_line(text):
    """The first line with at least three letters or digits (not a lone brace, rule or blank), else the first non-empty
    line, else ``""``. A JSON object result gives the first line of its first text field."""
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if isinstance(data, dict):
            for key in _RESULT_KEYS:
                if isinstance(data.get(key), str) and data[key].strip():
                    return first_meaningful_line(data[key])
    fallback = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        fallback = fallback or line
        if sum(c.isalnum() for c in line) >= 3:
            return line
    return fallback


def main_argument(args):
    """The argument that says what a tool call is about (path, command, query ...) as a string, or ``""``."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return args.strip()
    if not isinstance(args, dict):
        return ""
    for key in _ARG_KEYS:
        if isinstance(args.get(key), str) and args[key].strip():
            return args[key].strip()
    for value in args.values():
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


_PATH_KEYS = ("path", "file_path", "filepath", "file", "filename")
_READ_TOOL = re.compile(r"read|view|open|cat\b|show|get_file|load_file", re.I)


def file_argument(tool_name, args):
    """The file path of a call of a reading tool (``read_file``, ``view`` ...), or ``""``: the calls the re-read hint is for."""
    if not isinstance(tool_name, str) or not _READ_TOOL.search(tool_name):
        return ""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return ""
    if not isinstance(args, dict):
        return ""
    for key in _PATH_KEYS:
        if isinstance(args.get(key), str) and args[key].strip():
            return args[key].strip()
    return ""


def reread_hint(store, session, tool_name, args, limit=3):
    """One line for the result of a tool call that reads a file whose earlier read was folded: names the file and the node(s)
    that carry it now, and says to use LOD. ``""`` when there is nothing to say (not a read, never read, still in the context)."""
    path = file_argument(tool_name, args)
    if not path:
        return ""
    live = set(store.frontier(session))
    carriers = []
    for _result, node in folded_reads(store, session, tool_name, path):
        if node in live and node not in carriers:
            carriers.append(node)
    if not carriers:
        return ""
    names = ", ".join(block_id.encode(b) for b in carriers[:limit])
    return ("[lynx_blocks] %s was read before; that content is folded into %s. Use LOD %s to see it again, do not re-read "
            "the file." % (path, names, block_id.encode(carriers[0])))


def parse_calls(text):
    """``[(tool name, main argument)]`` of the ``[tool call name] {json}`` lines of an assistant leaf."""
    out = []
    for line in text.splitlines():
        m = _CALL.match(line)
        if m:
            out.append((m.group(1).strip(), main_argument(m.group(2))))
    return out


def _calls_of(store, bid):
    return parse_calls(store.content(bid))


def _assistant_text(text):
    """The text part of an assistant leaf (without the tool call lines)."""
    return "\n".join(l for l in text.splitlines() if not _CALL.match(l)).strip()


def _info(store, bid):
    row = store.conn.execute("SELECT kind, role, pair_of FROM blocks WHERE id = ?", (bid,)).fetchone()
    return (row["kind"], row["role"], row["pair_of"]) if row else (None, None, None)


def call_of(store, bid):
    """``(tool name, main argument)`` of the call a tool result leaf answers, or None. With several calls in the pair
    the result is matched by its place among the results of that call (results follow in call order)."""
    kind, role, pair = _info(store, bid)
    if kind != "leaf" or role != "tool" or not pair:
        return None
    calls = _calls_of(store, pair)
    if not calls:
        return None
    siblings = [r[0] for r in store.conn.execute("SELECT id FROM blocks WHERE pair_of = ? ORDER BY id", (pair,))]
    index = siblings.index(bid) if bid in siblings else 0
    return calls[index] if index < len(calls) else calls[-1]


def abstract_line(abstract):
    """The part of an abstract (ticket 1025) that stands in a headline: its text on one line; ``""`` without an abstract."""
    return " ".join(abstract.split()) if abstract else ""


def leaf_headline(store, bid, width=WIDTH):
    """Headline of one block (any kind); see the module doc for the rules."""
    kind, role, pair = _info(store, bid)
    if kind is None:
        return "unknown block"
    text = store.content(bid)
    if kind != "leaf":
        return shorten(_LABEL.sub("", first_meaningful_line(text), count=1) or "(empty)", width)
    abstract = store.abstract_text(bid) if hasattr(store, "abstract_text") else None  # ticket 1025
    if abstract:
        width = max(width, ABSTRACT_WIDTH)  # the abstract is the point: give it room
    if role == "tool":
        call = call_of(store, bid)
        head = (" ".join(p for p in call if p) if call else "tool result")
        first = abstract_line(abstract) or first_meaningful_line(text)
        out = "%s: %s (%s)" % (head, shorten(first, max(20, width - len(head) - 22)), size_text(text)) if first \
            else "%s (%s)" % (head, size_text(text))
        return shorten(out, width + 24)
    if role == "assistant":
        calls = parse_calls(text)
        body = _assistant_text(text)
        said = shorten(abstract_line(abstract) or body, width) if (abstract or body) else ""
        if calls and not said:
            return shorten("assistant: calls " + ", ".join(" ".join(p for p in c if p) for c in calls), width)
        return "assistant: " + said if said else "assistant: (empty)"
    return "%s: %s" % (role or "block", shorten(abstract_line(abstract) or text, width) or "(empty)")


def list_headlines(store, ids, width=WIDTH):
    """Headlines of ``ids`` in order, a tool pair as one entry: an assistant leaf whose calls are all answered by results
    in ``ids`` is left out (the result headline names the tool and its argument)."""
    chosen = set(ids)
    answered = set()
    for b in ids:
        _, role, pair = _info(store, b)
        if role == "tool" and pair in chosen:
            answered.add(pair)
    out = []
    for b in ids:
        if b in answered and not _assistant_text(store.content(b)):
            continue
        out.append((b, leaf_headline(store, b, width)))
    return out


def folded_reads(store, session, tool_name, argument, limit=400):
    """Blocks of this session that stand for an earlier call of ``tool_name`` with the same main ``argument`` whose result is
    no longer in the context: ``[(tool result block, node that carries it now)]``, newest first. ``node`` follows the
    ``folded`` / ``summarized`` pointers up to the block that is in the context (or the last one reached)."""
    if not argument:
        return []
    rows = store.conn.execute(
        "SELECT b.id FROM blocks b WHERE b.session = ? AND b.kind = 'leaf' AND b.role = 'assistant' AND "
        "(SELECT state FROM block_state s WHERE s.block_id = b.id ORDER BY s.id DESC LIMIT 1) IN ('folded', 'summarized') "
        "ORDER BY b.id DESC LIMIT ?", (session, limit)).fetchall()
    out = []
    for (bid,) in rows:
        try:
            calls = parse_calls(store.content(bid))
        except OSError:
            continue
        for i, (name, arg) in enumerate(calls):
            if name != tool_name or arg != argument:
                continue
            results = [r[0] for r in store.conn.execute("SELECT id FROM blocks WHERE pair_of = ? ORDER BY id", (bid,))]
            if i < len(results):
                out.append((results[i], _carrier(store, results[i])))
    return out


def _carrier(store, bid):
    """Follow the ``node`` pointer of folded/summarized blocks up to the node that stands for ``bid`` now."""
    seen = set()
    while bid not in seen:
        seen.add(bid)
        info = store.info(bid)
        if not info or info["state"] not in ("folded", "summarized") or not info["node"]:
            break
        bid = info["node"]
    return bid
