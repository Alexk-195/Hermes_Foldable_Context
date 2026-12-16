# @file_purpose Store methods of the knowledge tree in three mixins: full-text index backfill, abstracts of large leaves, usage/commit/notice/op logs (split out of tree_store.py)
# @keywords tree_store_parts IndexMixin AbstractsMixin LogMixin index_text index_pending unindexed_count abstract_of abstract_text pending_abstracts add_abstract log_usage last_usage last_window record_commit last_commit usage_count last_notice add_notice op_log
"""Method groups of :class:`tree_store.Store` (tickets 1025, 1110, 1014; split out in ticket 1260).

Each mixin uses the connection and helpers that :class:`tree_store.Store` provides (``conn``, ``transaction``, ``content``,
``reserve``, ``fts``, ``_content``, ``_unindexable``); it is not usable alone. Pure Python, no Hermes imports.
"""
import logging
import sqlite3
import time

try:
    from .tree_schema import FTS_KINDS, FTS_TABLE, INDEX_BATCH_CHARS, _HasAbstract
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    from tree_schema import FTS_KINDS, FTS_TABLE, INDEX_BATCH_CHARS, _HasAbstract

log = logging.getLogger("lynx_blocks.tree_store")


class IndexMixin:
    """Full-text index of the block texts (ticket 1110)."""

    # ------------------------------------------------------------------ full-text index (ticket 1110)

    def index_text(self, bid, text):
        """Add block ``bid`` (kinds in ``FTS_KINDS``) to the full-text index with ``text``; no-op if it is indexed
        already, of another kind, or FTS5 is missing. Called inside the write transaction that writes the block; a failure
        is logged and never fails the write (the backfill indexes the block later)."""
        if not self.fts:
            return
        try:
            row = self.conn.execute("SELECT kind FROM blocks WHERE id = ?", (bid,)).fetchone()
            if not row or row[0] not in FTS_KINDS:
                return
            if self.conn.execute("SELECT 1 FROM %s WHERE rowid = ?" % FTS_TABLE, (bid,)).fetchone():
                return
            self.conn.execute("INSERT INTO %s (rowid, text) VALUES (?, ?)" % FTS_TABLE, (bid, text))
        except sqlite3.Error:
            log.exception("could not index block %s", bid)

    def _unindexed_sql(self, limit=None):
        return ("SELECT b.id FROM blocks b JOIN block_files f ON f.block_id = b.id WHERE b.kind IN (%s) "
                "AND NOT EXISTS (SELECT 1 FROM %s x WHERE x.rowid = b.id) ORDER BY b.id DESC%s"
                % (",".join("'%s'" % k for k in FTS_KINDS), FTS_TABLE, " LIMIT %d" % limit if limit else ""))

    def unindexed_count(self):
        """Blocks with a file that are not in the full-text index yet (0 without FTS5); unreadable files are not counted."""
        if not self.fts:
            return 0
        return len([r[0] for r in self.conn.execute(self._unindexed_sql()) if r[0] not in self._unindexable])

    def index_pending(self, budget=3.0):
        """Index existing blocks that are missing from the full-text index (migration of older databases), newest first,
        until none is left or ``budget`` seconds are used. Resumable (the index itself is the progress record) and gentle:
        the files are read outside any transaction and each batch of about ``INDEX_BATCH_CHARS`` characters is one short write
        transaction. Returns the number of blocks indexed in this call. Must not be called inside a transaction."""
        if not self.fts:
            return 0
        start, done = time.monotonic(), 0
        while time.monotonic() - start < budget:
            ids = [r[0] for r in self.conn.execute(self._unindexed_sql(500)) if r[0] not in self._unindexable]
            batch, chars = [], 0
            for bid in ids:
                try:
                    text = self.content(bid)
                except (OSError, UnicodeError):
                    self._unindexable.add(bid)
                    continue
                self._content.pop(bid, None)  # do not keep a whole database worth of text in the cache
                batch.append((bid, text))
                chars += len(text)
                if chars >= INDEX_BATCH_CHARS or time.monotonic() - start >= budget:
                    break
            if not batch:
                break
            with self.transaction():
                for bid, text in batch:
                    self.index_text(bid, text)
            done += len(batch)
        return done


class AbstractsMixin:
    """Abstracts of large leaves (ticket 1025): own blocks, edge ``abstract_of``."""

    def abstract_of(self, bid):
        """The abstract block (ticket 1025) of leaf ``bid`` (the newest, if there are several), or None."""
        row = self.conn.execute("SELECT from_block FROM edges WHERE to_block = ? AND kind = 'abstract_of' "
                                "ORDER BY id DESC LIMIT 1", (bid,)).fetchone()
        return row[0] if row else None

    def abstract_text(self, bid):
        """The text of the abstract of ``bid``, or None (none written yet, or the file is unreadable)."""
        a = self.abstract_of(bid)
        if a is None:
            return None
        try:
            return self.content(a)
        except OSError:
            return None

    def pending_abstracts(self, session, min_chars, limit=20, skip=()):
        """Leaves of ``session`` above ``min_chars`` characters that have no abstract yet, newest first, at most ``limit``;
        ``skip``: block numbers to leave out (work in flight, recent failures). Derived from the database alone."""
        out = []
        rows = self.conn.execute(
            "SELECT b.id FROM blocks b JOIN block_files f ON f.block_id = b.id WHERE b.session = ? AND b.kind = 'leaf' "
            "AND f.size > ? AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.to_block = b.id AND e.kind = 'abstract_of') "
            "ORDER BY b.id DESC", (session, min_chars))
        for (bid,) in rows:
            if bid not in skip:
                out.append(bid)
                if len(out) >= limit:
                    break
        return out

    def add_abstract(self, session, leaf, text):
        """Store ``text`` as the abstract of ``leaf``: reserve a number, write the block file, then one transaction for
        ``block_files``, state and the ``abstract_of`` edge (1014 write order). The abstract is no frontier node and writes no
        ``ops`` row. Returns the new block number, or None when the leaf has an abstract already (another process was faster)."""
        if self.abstract_of(leaf) is not None:
            return None
        [(bid, _)] = self.reserve(session, [("abstract", None, None, None)])
        try:
            with self.transaction([bid]) as tx:
                if tx.conn.execute("SELECT 1 FROM edges WHERE to_block = ? AND kind = 'abstract_of'", (leaf,)).fetchone():
                    raise _HasAbstract()
                tx.new_block(bid, text, None)
                tx.add_edge(bid, leaf, "abstract_of", 0, None)
        except _HasAbstract:
            return None
        return bid


class LogMixin:
    """Per-call usage rows, commits, notices and the op log."""

    # ------------------------------------------------------------------ logs

    def log_usage(self, session, api_call, prompt_tokens, cache_read_tokens, cache_write_tokens, rendered_size,
                  window_tokens=None, op_id=None, source="main", notice_chars=0):
        """Append one per-API-call metrics row. ``source``: ``main`` (a request of the agent) or ``sum`` (the
        summariser call; its ``prompt_tokens`` are the input tokens). ``window_tokens``: context window of the model;
        ``op_id``: newest op of the session when the row was written (the frontier the request was built from);
        ``notice_chars``: size of the request-only notice that was appended to the request (ticket 1070)."""
        with self.transaction() as tx:
            tx.conn.execute(
                "INSERT INTO usage (session, api_call, prompt_tokens, cache_read_tokens, cache_write_tokens, "
                "rendered_size, created_at, window_tokens, op_id, source, notice_chars) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (session, api_call, prompt_tokens, cache_read_tokens, cache_write_tokens, rendered_size, time.time(),
                 window_tokens, op_id, source, notice_chars or 0))

    def last_usage(self, session):
        """The newest ``usage`` row of a request of the agent (not a summariser call) as a dict, or None."""
        row = self.conn.execute("SELECT * FROM usage WHERE session = ? AND source = 'main' ORDER BY id DESC LIMIT 1",
                                (session,)).fetchone()
        return dict(row) if row else None

    def last_window(self, session):
        """Context window (tokens) recorded with the newest usage row that has one, or None."""
        row = self.conn.execute("SELECT window_tokens FROM usage WHERE session = ? AND window_tokens > 0 "
                                "ORDER BY id DESC LIMIT 1", (session,)).fetchone()
        return row[0] if row else None

    def record_commit(self, session, op_id, rows):
        """Log that Hermes accepted a durable commit: its stored rows now contain the frontier as of op ``op_id``
        (``rows`` = number of stored rows written)."""
        with self.transaction() as tx:
            tx.conn.execute("INSERT INTO commits (session, op_id, rows, created_at) VALUES (?,?,?,?)",
                            (session, op_id, rows, time.time()))

    def last_commit(self, session):
        """Op ID of the newest accepted commit of the session (0 if none)."""
        return self.conn.execute("SELECT COALESCE(MAX(op_id), 0) FROM commits WHERE session = ?", (session,)).fetchone()[0]

    def usage_count(self, session):
        """Number of ``usage`` rows of the session (so the next API call number is this + 1, across instances)."""
        return self.conn.execute("SELECT COUNT(*) FROM usage WHERE session = ?", (session,)).fetchone()[0]

    def last_notice(self, session):
        """The newest ``notices`` row of the session as a dict, or None. ``kind`` ``notice``: a cleanup notice was given
        and the fill has not been seen below the line since; ``rearm``: it was, the next crossing notifies again."""
        row = self.conn.execute("SELECT * FROM notices WHERE session = ? ORDER BY id DESC LIMIT 1", (session,)).fetchone()
        return dict(row) if row else None

    def add_notice(self, session, kind, place, fill_tokens, line_tokens, window_tokens, only_after=None, step=None):
        """Append a ``notices`` row. ``only_after``: the id of the newest row the caller saw (0 = none); the row is
        written only if it is still the newest, in one transaction, so two instances never both notify. ``step``: the
        notice step this row stands for (1 = first crossing of the line, 2 = one further step, ...; for ``rearm`` the step
        the fill fell back to, 0 = below the line). Returns True when written."""
        with self.transaction() as tx:
            if only_after is not None:
                cur = tx.conn.execute("SELECT COALESCE(MAX(id), 0) FROM notices WHERE session = ?", (session,)).fetchone()[0]
                if cur != only_after:
                    return False
            tx.conn.execute("INSERT INTO notices (session, kind, place, fill_tokens, line_tokens, window_tokens, created_at, "
                            "step) VALUES (?,?,?,?,?,?,?,?)",
                            (session, kind, place, fill_tokens, line_tokens, window_tokens, time.time(), step))
        return True

    def op_log(self, session):
        """All ops of the session (applied and rejected) as dicts, oldest first."""
        return [dict(r) for r in self.conn.execute("SELECT * FROM ops WHERE session = ? ORDER BY op_id", (session,))]
