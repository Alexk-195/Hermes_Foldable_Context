# @file_purpose SRC op (ticket 1110): safe FTS5 query building, AND/OR fallback, ranking with an exact-match tier, no exclusion of u=-dropped blocks, hit lines with summary and snippet
# @keywords search SRC FTS5 blocks_fts bm25 snippet MATCH query AND OR fallback authorised_by u= hits max_hits summary_chars (in context) LOD to load identifier tokenizer porter unicode61 abstract
"""Full-text search over the stored blocks (ticket 1110; the index itself lives in :mod:`tree_store`).

Pure Python, no Hermes imports. :func:`run_search` is called by ``apply_ops`` for a ``SRC`` op, inside the call's
transaction; it only reads. It returns the text for the tool result and a short reason for the ``ops`` row, or
raises :class:`SearchError` (the op is then rejected with that message; invalid query syntax never raises anything else).

Query: plain words become ``"w1" AND "w2"`` (every token quoted, so FTS5 syntax characters in them are harmless; punctuation
inside a token, such as ``_`` of ``context_ops``, splits it into a phrase of its parts, exactly as the index tokenizer splits the
text). Without a hit the words are tried with OR and the result says so. A query with a double quote or a ``word*`` prefix is
passed to FTS5 unchanged; invalid syntax is a rejected line with the reason.

Ranking: the candidates (up to ``POOL``) are ordered by tier, then ``bm25``. Tier 0 = the query appears literally (case-insensitive)
in the text, tier 1 = every word appears literally, tier 2 = only stemmed or split matches. The tiers exist because the porter
stemmer and the splitting of identifiers also let ``context_ops`` match ``contexts ops``, and bm25 prefers short documents; an
exact identifier must win.

Dropped on user request (legacy ``DRP u=``, edge ``authorised_by``; ticket 1220 removed ``u=``): DRP only removes a block from the context, so such a block is still
found; its hit is marked ``(dropped on user request; LOD B-x to load)``; ``LOD`` loads it by its ID (decision on ticket 1110).
"""
import re
import sqlite3
import time
from datetime import datetime

try:
    from . import block_id, headlines
    from .tree_store import FTS_TABLE, FTS_TOKENIZER
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import headlines
    from tree_store import FTS_TABLE, FTS_TOKENIZER

POOL = 200  # candidates taken from the index before the exact-match tiers re-rank them
SNIPPET_TOKENS = 12
_WORD = re.compile(r"\w+")
_OPERATORS = {"and", "or", "not", "near"}


class SearchError(Exception):
    """The SRC line is rejected; the message is the reason."""


def analyse(raw):
    """``(queries, words, phrase)``: ``queries`` = ``[(label, fts query)]`` to try in order (``AND`` then ``OR``, or the user's
    own syntax once); ``words`` = lower-case words for the literal-match tiers; ``phrase`` = the query as one lower-case phrase."""
    raw = raw.strip()
    syntax = '"' in raw or re.search(r"\w\*", raw) is not None
    if syntax:
        words = [w for w in _WORD.findall(raw.lower()) if w not in _OPERATORS]
        queries = [("syntax", raw)]
    else:
        tokens = [t for t in raw.split() if any(ch.isalnum() for ch in t)]
        words = [t.lower() for t in tokens]
        quoted = ['"%s"' % t.replace('"', '""') for t in tokens]
        queries = [("AND", " AND ".join(quoted))] if quoted else []
        if len(quoted) > 1:
            queries.append(("OR", " OR ".join(quoted)))
    if not words:
        raise SearchError("query has no searchable words (use words, \"exact phrase\" or prefix*)")
    return queries, words, " ".join(words)


def _flat(text):
    return " ".join(text.split())


def _cut(text, n):
    text = _flat(text)
    return text if len(text) <= n else text[:max(0, n - 3)].rstrip() + "..."


def _size(chars):
    return "%.1fk chars" % (chars / 1000.0) if chars >= 1000 else "%d chars" % chars


def _target(store, bid):
    """The block a hit stands for: an abstract is shown as the leaf it summarises (None if the leaf is unknown)."""
    leaf = store.conn.execute("SELECT to_block FROM edges WHERE from_block = ? AND kind = 'abstract_of' LIMIT 1",
                              (bid,)).fetchone()
    return leaf[0] if leaf else bid


_WHEN = "CASE WHEN b.kind = 'abstract' THEN COALESCE(leaf.created_at, b.created_at) ELSE b.created_at END"
# ^ creation time to filter on: an abstract hit stands for its leaf, so the leaf's time bounds it (ticket 1120);
#   a fold is bounded by its own fold time (documented in the ticket).


def _local(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _range_str(op):
    """The resolved bounds as ``<since> .. <until>`` (open ends shown as ``start``/``now``)."""
    return "%s .. %s" % (_local(op.since) if op.since is not None else "start",
                         _local(op.until) if op.until is not None else "now")


def _now_line(op, now):
    tz = datetime.fromtimestamp(now).astimezone().strftime("%Z") or "local"
    line = "now: %s (%s)" % (_local(now), tz)
    if op.since is not None or op.until is not None:
        line += "  range: %s" % _range_str(op)
    return line


def _hit_data(store, conn, session, target, inside, summary_chars, snippet):
    """The fields of one hit (ticket 1210: the structured form the dashboard shows; :func:`_render_hit` formats it)."""
    info = store.info(target)
    row = conn.execute("SELECT session, created_at FROM blocks WHERE id = ?", (target,)).fetchone()
    kind = info["kind"]
    name = block_id.encode(target)
    dropped = bool(store.authorised_by(target))
    return {"number": target, "id": name, "kind": kind, "state": info["state"], "size": info["size"],
            "session": row["session"], "here": row["session"] == session,
            "date": time.strftime("%Y-%m-%d", time.localtime(row["created_at"])),
            "summary": summary_of(store, target, kind, summary_chars), "snippet": snippet or "",
            "dropped": dropped, "in_context": (not dropped) and target in inside}


def _hit_line(h):
    """One ``B-x kind/state size where summary [| match: snippet] [mark]`` line from :func:`_hit_data` fields."""
    line = "%s  %s/%s  %s  %s %s  %s" % (h["id"], h["kind"], h["state"], _size(h["size"]),
                                         "here" if h["here"] else "other", h["date"], h["summary"])
    if h["snippet"]:
        line += "  | match: " + h["snippet"]
    if h["dropped"]:
        line += "  (dropped on user request; LOD %s to load)" % h["id"]
    else:
        line += "  (in context)" if h["in_context"] else "  (LOD %s to load)" % h["id"]
    return line


def _render_hit(store, conn, session, target, inside, summary_chars, snippet, hits=None):
    """One hit line (ticket 1120: shared by search and listing); the fields are also appended to ``hits`` when given."""
    h = _hit_data(store, conn, session, target, inside, summary_chars, snippet)
    if hits is not None:
        hits.append(h)
    return _hit_line(h)


def block_row(store, bid, flag="", note="", width=80):
    """One row of an ``LST`` result (ticket 1250): ``B-x  kind  role  size  [flag]  [note]  first line``. The layout follows the
    dashboard's child list (ID, kind, role, size, first line); ``flag`` is ``PRT`` or ``protected: <rule>``, ``note`` says why a
    block is not in the context."""
    info = store.info(bid)
    if info is None:
        return "%s  (no stored content)" % block_id.encode(bid)
    first = ""
    for line in store.content(bid).splitlines():
        if line.strip():
            first = _cut(line, width)
            break
    parts = [block_id.encode(bid), info["kind"], info["role"] or "-", _size(info["size"])]
    parts += [x for x in (flag, "[%s]" % note if note else "") if x]
    parts.append(first)
    return "  ".join(parts)


def summary_of(store, bid, kind, limit):
    """Summary of a block: its abstract; for a fold/summary its own text; else its headline. At most ``limit`` characters."""
    if kind == "leaf":
        text = store.abstract_text(bid)
        if text:
            return _cut(text, limit)
    elif kind in ("fold", "summary", "abstract"):
        return _cut(store.content(bid), limit)
    return _cut(headlines.leaf_headline(store, bid, limit), limit)


class _Snippets:
    """``snippet()`` of FTS5 needs the stored text; the index is contentless (text lives in the block files). So the text of
    a returned block is put into a throw-away in-memory FTS5 table with the same tokenizer and queried with the same MATCH."""

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE VIRTUAL TABLE s USING fts5(text, tokenize='%s')" % FTS_TOKENIZER)

    def get(self, text, query):
        try:
            self.conn.execute("DELETE FROM s")
            self.conn.execute("INSERT INTO s (rowid, text) VALUES (1, ?)", (text,))
            row = self.conn.execute("SELECT snippet(s, 0, '«', '»', '...', ?) FROM s WHERE s MATCH ?",
                                    (SNIPPET_TOKENS, query)).fetchone()
        except sqlite3.Error:
            return ""
        return _flat(row[0]) if row and row[0] else ""

    def close(self):
        self.conn.close()


def run_search(store, session, op, frontier, *, max_hits, summary_chars, pending=0, now=None, hits=None):
    """Execute one SRC op; returns ``(text, reason)`` or raises :class:`SearchError`. ``frontier``: block numbers in the
    context of ``session``; ``pending``: blocks that are not in the index yet (the backfill ran out of time). The first
    line of the text is always ``now: <YYYY-MM-DD HH:MM> (<tz>)``; with time bounds it also shows the resolved ``range:``
    (ticket 1120). ``now`` anchors the display only, bounds were resolved by the parser. ``hits``: optional list that receives
    one field dict per hit, in order (ticket 1210, dashboard); the returned text is the same with or without it."""
    if not store.fts:
        raise SearchError("search is not available: this SQLite has no FTS5")
    now = time.time() if now is None else float(now)
    conn = store.conn
    scope = "this session" if op.here else "all sessions"
    inside = set(frontier)
    has_bounds = op.since is not None or op.until is not None
    prefix = [_now_line(op, now)]

    def finish(lines, shown, used_label):
        if pending:
            lines.append("Note: %d older blocks are not indexed yet (the index is being built); repeat the search later "
                         "for complete results." % pending)
        reason = "%d hit%s" % (shown, "" if shown == 1 else "s")
        if used_label == "OR":
            reason += " (OR)"
        if has_bounds:
            reason += " range: %s" % _range_str(op)
        return "\n".join(prefix + lines), reason

    # ------------------------------------------------ listing mode (bounds, no query; ticket 1120)
    if not op.query.strip():
        sql = "SELECT id FROM blocks WHERE kind IN ('leaf', 'fold', 'summary')"
        params = []
        if op.since is not None:
            sql += " AND created_at >= ?"
            params.append(op.since)
        if op.until is not None:
            sql += " AND created_at <= ?"
            params.append(op.until)
        if op.here:
            sql += " AND session = ?"
            params.append(session)
        sql += " ORDER BY id DESC LIMIT %d" % max_hits
        targets = [r[0] for r in conn.execute(sql, params).fetchall()]
        head = "SRC (newest first, %s): " % scope
        lines = []
        if not targets:
            lines.append(head + "no hits")
        else:
            lines.append(head + "%d hit%s" % (len(targets), "" if len(targets) == 1 else "s"))
            lines.extend(_render_hit(store, conn, session, t, inside, summary_chars, None, hits) for t in targets)
            lines.append("Load a hit with `LOD B-x` (`B-x:<from>-<to>` for lines); hits marked (in context) are already there.")
        return finish(lines, len(targets), None)

    # ------------------------------------------------ full-text search
    queries, words, phrase = analyse(op.query)
    sql = ("SELECT %s.rowid, bm25(%s) FROM %s JOIN blocks b ON b.id = %s.rowid"
           " LEFT JOIN edges e ON e.from_block = b.id AND e.kind = 'abstract_of'"
           " LEFT JOIN blocks leaf ON leaf.id = e.to_block"
           " WHERE %s MATCH ?"
           % (FTS_TABLE, FTS_TABLE, FTS_TABLE, FTS_TABLE, FTS_TABLE))
    params = []
    if op.since is not None:
        sql += " AND %s >= ?" % _WHEN
        params.append(op.since)
    if op.until is not None:
        sql += " AND %s <= ?" % _WHEN
        params.append(op.until)
    if op.here:
        sql += " AND b.session = ?"
        params.append(session)
    sql += " ORDER BY 2 LIMIT %d" % POOL
    rows, used = [], None
    for label, query in queries:
        try:
            rows = conn.execute(sql, [query] + params).fetchall()
        except sqlite3.OperationalError as exc:
            if label == "syntax":
                raise SearchError("invalid search syntax (%s); use plain words, \"exact phrase\" or prefix*" % exc) from None
            raise SearchError("search failed: %s" % exc) from None
        if rows:
            used = (label, query)
            break
    best = {}  # target block -> (tier, bm25, matched block)
    for bid, score in rows:
        target = _target(store, bid)
        if store.info(target) is None:
            continue
        try:
            text = store.content(bid).lower()
        except OSError:
            continue
        store._content.pop(bid, None)
        tier = 0 if phrase in text else 1 if all(w in text for w in words) else 2
        if target not in best or (tier, score) < best[target][:2]:
            best[target] = (tier, score, bid)
    ranked = sorted(best.items(), key=lambda kv: kv[1][:2])
    shown = ranked[:max_hits]
    head = "SRC %s (%s): " % ('"%s"' % _flat(op.query), scope)
    lines = []
    if not shown:
        lines.append(head + "no hits")
    else:
        how = ""
        if used and used[0] == "OR":
            how = "; no block has all the words, these have some of them (OR)"
        more = "showing %d of %d%s" % (len(shown), len(ranked), "+" if len(rows) >= POOL else "")
        lines.append(head + (("%d hit%s" % (len(shown), "" if len(shown) == 1 else "s")) if len(ranked) <= max_hits
                             else more) + how)
    snippets = _Snippets()
    try:
        for target, (_, _, matched) in shown:
            snippet = snippets.get(store.content(matched), used[1]) if used else ""
            lines.append(_render_hit(store, conn, session, target, inside, summary_chars, snippet, hits))
    finally:
        snippets.close()
    if shown:
        lines.append("Load a hit with `LOD B-x` (`B-x:<from>-<to>` for lines); hits marked (in context) are already there.")
    return finish(lines, len(shown), used[0] if used else None)
