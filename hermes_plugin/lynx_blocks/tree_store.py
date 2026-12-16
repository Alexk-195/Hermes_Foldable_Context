# @file_purpose Knowledge tree storage: machine-wide SQLite database plus read-only block files, leaf registration, frontier rendering, tree walks
# @keywords tree_store Store open_store LYNX_BLOCKS_DB WAL busy_timeout append-only trigger blocks block_state edges frontier ops usage register_leaves Leaf Rendered render fill_chars frontier_at walk_leaves reserve find_broken mark_unused block_files pair_of
"""Persistent knowledge tree of ticket 1014 (parent ticket 1010: "Block storage", "Database schema").

Pure Python, no Hermes imports. Files and database together are the only truth; a :class:`Store` keeps no context
state, only caches of immutable data (file content, rendered text of a block).

* Block content lives in ``<db stem>.blocks/<B-ID>.md`` next to the database (ticket 1033; was the shared ``blocks/``): content only, written once (temp file,
  ``fsync``, rename), read only (mode 444). The database holds IDs, metadata, references and logs, never content.
* The database is append-only: a trigger on every table aborts ``UPDATE`` and ``DELETE``; the code contains
  neither statement. Current state is the newest row (``block_state``) or the newest snapshot (``frontier``).
* Every write is one ``BEGIN IMMEDIATE`` transaction (WAL mode, ``busy_timeout``), so SQLite serialises writers
  across threads and processes. Block IDs are the ``blocks`` AUTOINCREMENT row numbers, so two processes never
  get the same ID.
* Write order (a rolled back INSERT gives its rowid back, so a number must be fixed for good before its file
  exists): (a) the ``blocks`` row (metadata known up front) is inserted in its own short transaction and
  committed, which fixes the number; (b) the file is written (temp, fsync, mode 444, rename; an existing file is
  never overwritten); (c) one transaction writes ``block_files`` (size, hash, creating op), ``block_state``,
  edges, frontier and ``ops`` rows. ``apply_ops`` reserves its numbers (one per FLD/LOD op) before its
  transaction starts. A reserved number that is not used (rejected op, failed call) gets the state ``unused``
  and is never used again. A ``blocks`` row without ``block_files`` row and without state ``unused`` (crash
  between a and c) or whose file is missing is reported by :meth:`Store.find_broken`, never reused.
* The ``B-`` ID is never stored: it is computed from the row number (``block_id.encode``).

A ``Store`` uses one SQLite connection and must be used from one thread; open one ``Store`` per thread/process.
Block IDs in this API are ints (the row numbers); use :mod:`block_id` for the ``B-`` text form.
"""
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

try:
    from . import block_id, schema_widen
    from .settings import DEFAULT_DB, load_settings
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    import block_id
    import schema_widen
    from settings import DEFAULT_DB, load_settings

log = logging.getLogger("lynx_blocks.tree_store")

BUSY_TIMEOUT_MS = 30000
STRUCTURAL_EDGES = ("fold", "summary")  # parent -> children; the tree. "summary" (and kind summary, state summarized,
# edge context below) are legacy: written by SUM until ticket 1140, never written now, kept so old databases still read
SPAN_LIMIT = 4  # a stub lists up to this many sources; more are shown as ``B-first..B-last``

SCHEMA = """
CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    message_uid TEXT,
    role TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('leaf', 'fold', 'summary', 'loaded', 'abstract')),
    created_at REAL NOT NULL,
    pair_of INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS blocks_session_uid ON blocks (session, message_uid) WHERE message_uid IS NOT NULL;
CREATE INDEX IF NOT EXISTS blocks_pair_of ON blocks (pair_of) WHERE pair_of IS NOT NULL;
CREATE TABLE IF NOT EXISTS block_files (
    block_id INTEGER PRIMARY KEY,
    size INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    op_id INTEGER
);
CREATE TABLE IF NOT EXISTS block_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    block_id INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('visible', 'folded', 'summarized', 'dropped', 'unused')),
    node INTEGER,
    op_id INTEGER
);
CREATE INDEX IF NOT EXISTS block_state_block ON block_state (block_id, id);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_block INTEGER NOT NULL,
    to_block INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('fold', 'summary', 'context', 'loaded_from', 'authorised_by', 'abstract_of')),
    position INTEGER NOT NULL,
    op_id INTEGER,
    line_from INTEGER,
    line_to INTEGER,
    line_total INTEGER
);
CREATE INDEX IF NOT EXISTS edges_from ON edges (from_block, kind, position);
CREATE TABLE IF NOT EXISTS frontier (
    session TEXT NOT NULL,
    op_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    block_id INTEGER NOT NULL,
    PRIMARY KEY (session, op_id, position)
);
CREATE TABLE IF NOT EXISTS ops (
    op_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    turn INTEGER,
    code TEXT NOT NULL,
    raw TEXT NOT NULL,
    parsed TEXT,
    author TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('applied', 'rejected')),
    reason TEXT NOT NULL,
    fill_before INTEGER,
    fill_after INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ops_session ON ops (session, op_id);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    api_call INTEGER,
    prompt_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    rendered_size INTEGER,
    created_at REAL NOT NULL,
    window_tokens INTEGER,
    op_id INTEGER,
    source TEXT NOT NULL DEFAULT 'main'
);
CREATE TABLE IF NOT EXISTS commits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    op_id INTEGER NOT NULL,
    rows INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('notice', 'rearm')),
    place TEXT,
    fill_tokens INTEGER,
    line_tokens INTEGER,
    window_tokens INTEGER,
    created_at REAL NOT NULL,
    step INTEGER
);
CREATE INDEX IF NOT EXISTS notices_session ON notices (session, id);
CREATE TABLE IF NOT EXISTS protections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    block_id INTEGER NOT NULL,
    op_id INTEGER,
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS protections_session_block ON protections (session, block_id);
"""
# columns added to ``usage`` after the first release (ticket 1017); ``_init_schema`` adds them to an older database
# ``notice_chars`` (ticket 1070): characters of the request-only cleanup notice that request carried (not in the frontier)
USAGE_COLUMNS = (("window_tokens", "INTEGER"), ("op_id", "INTEGER"), ("source", "TEXT NOT NULL DEFAULT 'main'"),
                 ("notice_chars", "INTEGER"))
# column added to ``notices`` (ticket 1022): the notice step reached (NULL in older rows: 1 for ``notice``, 0 for ``rearm``)
NOTICE_COLUMNS = (("step", "INTEGER"),)
# columns added to ``edges`` (ticket 1020): the line range of a partial ``loaded_from`` edge (NULL = the whole block);
# ``line_total`` is the block's line count at that time. Indexed by target for the "already in the context" check.
EDGE_COLUMNS = (("line_from", "INTEGER"), ("line_to", "INTEGER"), ("line_total", "INTEGER"))
EDGES_TO_INDEX = "CREATE INDEX IF NOT EXISTS edges_to ON edges (to_block, kind)"
# full-text index (ticket 1110): contentless FTS5 table, rowid = block number, text read from the block files. It is
# no member of TABLES (no append-only trigger: it is a derived index, rebuildable from the files) and is filled when a
# block is written and, for older blocks, lazily by :meth:`Store.index_pending`.
FTS_TABLE = "blocks_fts"
FTS_TOKENIZER = "porter unicode61 remove_diacritics 2"
FTS_CREATE = ("CREATE VIRTUAL TABLE IF NOT EXISTS %s USING fts5(text, content='', tokenize='%s')"
              % (FTS_TABLE, FTS_TOKENIZER))
FTS_KINDS = ("leaf", "fold", "summary", "abstract")  # kinds whose text is indexed (not ``loaded`` copies)
INDEX_BATCH_CHARS = 400000  # text indexed per write transaction of the backfill (keeps the write lock short)
TABLES = ("blocks", "block_files", "block_state", "edges", "frontier", "ops", "usage", "commits", "notices", "protections")
TRIGGERS = "".join(
    "CREATE TRIGGER IF NOT EXISTS %s_no_%s BEFORE %s ON %s BEGIN SELECT RAISE(ABORT, 'lynx_blocks: append-only'); END;\n"
    % (t, w.lower(), w, t) for t in TABLES for w in ("UPDATE", "DELETE"))


class _HasAbstract(Exception):
    """Inside :meth:`Store.add_abstract`: the leaf got an abstract between the check and the write transaction."""


class StoreError(Exception):
    """A storage problem (not a rejected op): e.g. a block file is in the way."""


@dataclass
class Leaf:
    """A message to register: ``pair_uid`` = ``message_uid`` of the assistant message that holds the tool call
    when this leaf is its tool result (the call and its results form one pair that is never split)."""

    role: str
    content: str
    message_uid: str
    pair_uid: Optional[str] = None


@dataclass
class Rendered:
    """One frontier node as the LLM sees it: ``text`` starts with ``[B-x...]``; ``role`` only for leaves."""

    block_id: int
    kind: str
    role: Optional[str]
    text: str
    protected: bool = False  # ticket 1240: permanently protected (PRT); the tag in ``text`` reads ``[B-x PRT]``


def db_path_from_env():
    """Effective database path: environment, config file, then the machine-wide default."""
    return Path(load_settings()["db"])


def blocks_dir_for(db_path):
    """Block files directory for a database: ``<db stem>.blocks/`` next to the database file (ticket 1033)."""
    db_path = Path(db_path).expanduser()
    return db_path.parent / (db_path.stem + ".blocks")


def split_lines(text):
    """Lines of a block text, numbered from 1 by the position in the list: split at ``\\n``; one trailing newline does
    not add an empty last line."""
    lines = text.split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return lines


def span(ids):
    """Source IDs for a stub: ``B-a,B-b`` up to SPAN_LIMIT, else ``B-first..B-last`` (informational only)."""
    names = [block_id.encode(i) for i in ids]
    return ",".join(names) if len(names) <= SPAN_LIMIT else "%s..%s" % (names[0], names[-1])


def _write_block_file(path, data):
    """Write ``data`` once: temp file, fsync, mode 444, rename; never overwrites (FileExistsError)."""
    if path.exists():
        raise FileExistsError(str(path))
    tmp = path.with_name("%s.tmp-%d-%s" % (path.name, os.getpid(), uuid.uuid4().hex[:8]))
    with open(tmp, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o444)  # before the rename, so the final name never exists as a writable file
    os.rename(tmp, path)
    fd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class _Tx:
    """Handle inside :meth:`Store.transaction`: allocates blocks (with file), ops ids, frontier snapshots."""

    def __init__(self, store):
        self.store = store
        self.conn = store.conn

    def next_op_id(self):
        """Next ``ops`` row number; safe because the write lock is held. Used so that blocks and edges can name
        the op before its row (which needs the result) is written."""
        row = self.conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'ops'").fetchone()
        return (row[0] if row else 0) + 1

    def add_op(self, op_id, session, turn, code, raw, parsed, author, result, reason, fill_before, fill_after):
        self.conn.execute(
            "INSERT INTO ops (op_id, session, turn, code, raw, parsed, author, result, reason, fill_before, "
            "fill_after, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (op_id, session, turn, code, raw, json.dumps(parsed) if parsed is not None else None, author, result,
             reason, fill_before, fill_after, time.time()))

    def new_block(self, bid, content, op_id):
        """Step (b) and (c) for a reserved number: write the file, then record size, hash and state ``visible``."""
        data = content.encode("utf-8", "replace")
        self.store.write_file(bid, data)
        self.conn.execute("INSERT INTO block_files (block_id, size, content_hash, op_id) VALUES (?,?,?,?)",
                          (bid, len(content), hashlib.sha256(data).hexdigest(), op_id))
        self.set_state(bid, "visible", None, op_id)
        self.store.index_text(bid, content)
        return bid

    def set_state(self, bid, state, node, op_id):
        self.conn.execute("INSERT INTO block_state (block_id, state, node, op_id) VALUES (?,?,?,?)",
                          (bid, state, node, op_id))

    def add_edge(self, from_block, to_block, kind, position, op_id, lines=None):
        """``lines``: ``(first, last, total)`` for a partial ``loaded_from`` edge (ticket 1020), else None."""
        first, last, total = lines or (None, None, None)
        self.conn.execute("INSERT INTO edges (from_block, to_block, kind, position, op_id, line_from, line_to, line_total) "
                          "VALUES (?,?,?,?,?,?,?,?)", (from_block, to_block, kind, position, op_id, first, last, total))

    def add_protection(self, session, bid, op_id):
        """Permanent protection of ``bid`` in ``session`` (ticket 1180); append-only, one record per block and session."""
        self.conn.execute("INSERT OR IGNORE INTO protections (session, block_id, op_id, created_at) VALUES (?,?,?,?)",
                          (session, bid, op_id, time.time()))

    def set_frontier(self, session, op_id, ids):
        """Write the full frontier snapshot that is valid from ``op_id`` on."""
        self.conn.executemany("INSERT INTO frontier (session, op_id, position, block_id) VALUES (?,?,?,?)",
                              [(session, op_id, pos, bid) for pos, bid in enumerate(ids)])


class Store:
    """The knowledge tree: open with ``Store()`` (effective machine-wide path) or ``Store(db_path)``."""

    def __init__(self, db_path=None):
        self.db_path = Path(db_path).expanduser() if db_path else db_path_from_env()
        self.blocks_dir = blocks_dir_for(self.db_path)
        legacy_dir = self.db_path.parent / "blocks"
        migrate = not self.blocks_dir.exists() and legacy_dir.is_dir()
        self.blocks_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = %d" % BUSY_TIMEOUT_MS)
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self._content = {}  # block id -> content (files are immutable)
        self._rendered = {}  # (block id, label) -> text (edges are immutable)
        self.fts = True  # False when this SQLite has no FTS5: SRC then reports that search is unavailable
        self._unindexable = set()  # block numbers whose file could not be read (not retried by the backfill)
        self._init_schema()
        if migrate:
            self._migrate_block_files(legacy_dir)

    def _init_schema(self):
        with self.transaction():  # executescript would commit, so the statements are run one by one
            self.conn.execute("DROP INDEX IF EXISTS blocks_message_uid")  # 1016: uids are unique per session now
            for stmt in (SCHEMA + TRIGGERS).split(";\n"):
                if stmt.strip():
                    self.conn.execute(stmt)
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(usage)")}
            for name, decl in USAGE_COLUMNS:
                if name not in have:
                    self.conn.execute("ALTER TABLE usage ADD COLUMN %s %s" % (name, decl))
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(edges)")}
            for name, decl in EDGE_COLUMNS:
                if name not in have:
                    self.conn.execute("ALTER TABLE edges ADD COLUMN %s %s" % (name, decl))
            self.conn.execute(EDGES_TO_INDEX)
            schema_widen.widen_checks(self.conn)
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(notices)")}
            for name, decl in NOTICE_COLUMNS:
                if name not in have:
                    self.conn.execute("ALTER TABLE notices ADD COLUMN %s %s" % (name, decl))
            try:  # ticket 1110: additive and idempotent; the index is filled lazily, never here
                self.conn.execute(FTS_CREATE)
            except sqlite3.OperationalError as exc:
                self.fts = False
                log.warning("full-text search (SRC) unavailable: %s", exc)

    def _migrate_block_files(self, legacy_dir):
        """Copy this database's block files from the shared legacy ``blocks/`` folder into the per-database
        ``<db stem>.blocks/`` directory (ticket 1033). Copies, never moves or deletes; the legacy folder may be
        shared with other databases. Files whose content does not match the ``block_files`` row are logged and
        skipped. Runs only when the new directory did not exist at open time, so a second open copies nothing."""
        rows = self.conn.execute(
            "SELECT b.id AS id, f.size AS size, f.content_hash AS content_hash FROM blocks b "
            "JOIN block_files f ON f.block_id = b.id").fetchall()
        copied = skipped = 0
        for row in rows:
            name = "%s.md" % block_id.encode(row["id"])
            src = legacy_dir / name
            dst = self.blocks_dir / name
            if dst.exists():
                continue
            try:
                data = src.read_bytes()
            except OSError:
                log.warning("legacy block file %s is unreadable, not copied", src)
                skipped += 1
                continue
            digest = hashlib.sha256(data).hexdigest()
            if digest != row["content_hash"] or len(data.decode("utf-8", "replace")) != row["size"]:
                log.warning("legacy block file %s does not match the database (size/hash), not copied", src)
                skipped += 1
                continue
            try:
                _write_block_file(dst, data)
                copied += 1
            except FileExistsError:
                pass
        log.info("migrated %d block files from %s to %s (%d skipped)", copied, legacy_dir, self.blocks_dir, skipped)

    def close(self):
        self.conn.close()

    # ------------------------------------------------------------------ transactions

    @contextmanager
    def transaction(self, reserved=()):
        """One write transaction (``BEGIN IMMEDIATE``): commit on success. On any exception roll back, mark the
        ``reserved`` numbers ``unused`` (they are never used again) and re-raise."""
        self.conn.execute("BEGIN IMMEDIATE")
        tx = _Tx(self)
        try:
            yield tx
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            self._content.clear()
            self._rendered.clear()
            self.mark_unused(reserved)
            raise

    def reserve(self, session, specs):
        """Step (a): insert ``blocks`` rows in one short committed transaction; returns ``[(number, is_new)]``.

        ``specs``: tuples ``(kind, role, message_uid, pair_uid)``. A ``message_uid`` that exists already returns
        its block (``is_new`` False). ``pair_uid`` is the ``message_uid`` of the tool-call message to link to.
        """
        out = []
        with self.transaction() as tx:
            for kind, role, uid, pair_uid in specs:
                if uid:
                    row = self.conn.execute("SELECT id FROM blocks WHERE session = ? AND message_uid = ?",
                                            (session, uid)).fetchone()
                    if row:
                        out.append((row[0], False))
                        continue
                pair_of = None
                if pair_uid:
                    row = self.conn.execute("SELECT id FROM blocks WHERE session = ? AND message_uid = ?",
                                            (session, pair_uid)).fetchone()
                    pair_of = row[0] if row else None
                cur = self.conn.execute(
                    "INSERT INTO blocks (session, message_uid, role, kind, created_at, pair_of) VALUES (?,?,?,?,?,?)",
                    (session, uid, role, kind, time.time(), pair_of))
                out.append((cur.lastrowid, True))
        return out

    def mark_unused(self, numbers):
        """Mark reserved numbers that did not become blocks as ``unused`` (best effort, own transaction)."""
        if not numbers:
            return
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            for n in numbers:
                done = self.conn.execute("SELECT 1 FROM block_files WHERE block_id = ?", (n,)).fetchone()
                if not done:
                    self.conn.execute("INSERT INTO block_state (block_id, state) VALUES (?, 'unused')", (n,))
            self.conn.execute("COMMIT")
        except Exception:
            log.exception("could not mark block numbers %s unused", list(numbers))
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")

    def find_broken(self):
        """Block numbers that are broken: a row without ``block_files`` row that is not marked ``unused``
        (crash between steps a and c), or a recorded block whose file is missing."""
        broken = [r[0] for r in self.conn.execute(
            "SELECT b.id FROM blocks b WHERE NOT EXISTS (SELECT 1 FROM block_files f WHERE f.block_id = b.id) "
            "AND NOT EXISTS (SELECT 1 FROM block_state s WHERE s.block_id = b.id AND s.state = 'unused')")]
        broken += [r[0] for r in self.conn.execute("SELECT block_id FROM block_files")
                   if not self.block_path(r[0]).exists()]
        return sorted(broken)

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

    # ------------------------------------------------------------------ block files

    def block_path(self, bid):
        return self.blocks_dir / ("%s.md" % block_id.encode(bid))

    def write_file(self, bid, data):
        """Step (b): write the block file once (never overwrites)."""
        try:
            _write_block_file(self.block_path(bid), data)
        except FileExistsError:
            raise StoreError("block file %s exists already" % self.block_path(bid)) from None

    def content(self, bid):
        """Content of a block, read from its file."""
        if bid not in self._content:
            self._content[bid] = self.block_path(bid).read_bytes().decode("utf-8")
        return self._content[bid]

    # ------------------------------------------------------------------ registering leaves

    def register_leaves(self, session, leaves, turn=None):
        """Register messages as leaf blocks and append them to the frontier; returns their block numbers in order.

        A ``message_uid`` that is registered already *in this session* returns its existing block (nothing is
        written for it), so calling this on every request is cheap. The same uid in another session (a branch copy
        of the rows) gets a block of its own there: every session has its own tree (ticket 1016). New leaves are one transaction with one ``REG`` op row.
        """
        known = {}
        todo = []
        for leaf in leaves:
            row = self.conn.execute("SELECT id FROM blocks WHERE session = ? AND message_uid = ?",
                                    (session, leaf.message_uid)).fetchone()
            if row:
                known[leaf.message_uid] = row[0]
            elif leaf.message_uid not in [t.message_uid for t in todo]:
                todo.append(leaf)
        if todo:
            reserved = self.reserve(session, [("leaf", t.role, t.message_uid, t.pair_uid) for t in todo])
            created = []
            for leaf, (bid, is_new) in zip(todo, reserved):
                known[leaf.message_uid] = bid
                if is_new:
                    created.append((bid, leaf))
            if created:
                with self.transaction([b for b, _ in created]) as tx:
                    op_id = tx.next_op_id()
                    ids = self._frontier_ids(session)
                    before = self._fill(ids)
                    for bid, leaf in created:
                        tx.new_block(bid, leaf.content, op_id)  # step b (file), then c (rows)
                    ids = ids + [b for b, _ in created]
                    tx.set_frontier(session, op_id, ids)
                    tx.add_op(op_id, session, turn, "REG", "register %d leaf blocks" % len(created),
                              {"blocks": [block_id.encode(b) for b, _ in created]}, "engine", "applied",
                              "registered", before, self._fill(ids))
        return [known[leaf.message_uid] for leaf in leaves]

    def register_leaf(self, session, role, content, message_uid, pair_uid=None, turn=None):
        """Register one message; see :meth:`register_leaves`."""
        return self.register_leaves(session, [Leaf(role, content, message_uid, pair_uid)], turn)[0]

    # ------------------------------------------------------------------ frontier

    def protected_ids(self, session):
        """Block numbers permanently protected by ``PRT`` in ``session`` (ticket 1180)."""
        return {r[0] for r in self.conn.execute("SELECT block_id FROM protections WHERE session = ?", (session,))}

    def _frontier_ids(self, session, op_id=None):
        limit = "AND op_id <= %d" % op_id if op_id is not None else ""
        rows = self.conn.execute(
            "SELECT block_id FROM frontier WHERE session = ? AND op_id = "
            "(SELECT MAX(op_id) FROM frontier WHERE session = ? %s) ORDER BY position" % limit,
            (session, session)).fetchall()
        return [r[0] for r in rows]

    def frontier(self, session):
        """Block numbers of the current context, in order."""
        return self._frontier_ids(session)

    def frontier_at(self, session, op_id):
        """The frontier as it was after op ``op_id`` (or after the last op of the session before it)."""
        return self._frontier_ids(session, op_id)

    def latest_op_id(self, session):
        """Newest op of the session (0 if none): cheap check whether another instance wrote."""
        return self.conn.execute("SELECT COALESCE(MAX(op_id), 0) FROM ops WHERE session = ?", (session,)).fetchone()[0]

    # ------------------------------------------------------------------ block queries

    def info(self, bid):
        """The ``blocks`` row as a dict with ``size``, ``content_hash``, ``state`` and ``node`` (newest state
        row); None if unknown. A number without ``block_files`` row (reserved, unused, broken) is unknown."""
        row = self.conn.execute("SELECT b.*, f.size, f.content_hash FROM blocks b JOIN block_files f "
                                "ON f.block_id = b.id WHERE b.id = ?", (bid,)).fetchone()
        if not row:
            return None
        d = dict(row)
        st = self.conn.execute("SELECT state, node FROM block_state WHERE block_id = ? ORDER BY id DESC LIMIT 1",
                               (bid,)).fetchone()
        d["state"], d["node"] = (st["state"], st["node"]) if st else (None, None)
        return d

    def targets(self, bid, kind):
        """Ordered ``to_block`` numbers of the edges of ``kind`` leaving ``bid``."""
        return [r[0] for r in self.conn.execute(
            "SELECT to_block FROM edges WHERE from_block = ? AND kind = ? ORDER BY position", (bid, kind))]

    def loaded_edges(self, source):
        """Every ``loaded_from`` edge that points at ``source``: ``(loaded block, first line, last line, total lines)``;
        the line columns are None for a load of the whole block. Oldest first."""
        return [tuple(r) for r in self.conn.execute(
            "SELECT from_block, line_from, line_to, line_total FROM edges WHERE to_block = ? AND kind = 'loaded_from' "
            "ORDER BY id", (source,))]

    def line_ranges(self, loaded):
        """The partial ``loaded_from`` edges of a loaded block: ``(source, first, last, total)`` (whole loads omitted)."""
        return [tuple(r) for r in self.conn.execute(
            "SELECT to_block, line_from, line_to, line_total FROM edges WHERE from_block = ? AND kind = 'loaded_from' "
            "AND line_from IS NOT NULL ORDER BY position", (loaded,))]

    def lines(self, bid):
        """The content of a block as a list of lines (see :func:`split_lines`)."""
        return split_lines(self.content(bid))

    def render_lines(self, bid, first, last, label="LOD "):
        """A part of a block, lines ``first``..``last`` (1-based, inclusive): ``[LOD B-x:1-200 of 640] <lines>``."""
        lines = self.lines(bid)
        return "[%s%s:%d-%d of %d] %s" % (label, block_id.encode(bid), first, last, len(lines),
                                          "\n".join(lines[first - 1:last]))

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

    def children(self, bid):
        """Children of an inner node (the blocks it replaced), one level; empty for leaves and loaded blocks."""
        return self.targets(bid, "fold") + self.targets(bid, "summary")

    def authorised_by(self, bid):
        """The user block that asked to drop ``bid``, or None."""
        t = self.targets(bid, "authorised_by")
        return t[0] if t else None

    def pair_group(self, bid):
        """All blocks of the tool pair ``bid`` belongs to (the call and its results), or just ``{bid}``."""
        row = self.conn.execute("SELECT pair_of FROM blocks WHERE id = ?", (bid,)).fetchone()
        root = row[0] if row and row[0] else bid
        members = {root}
        members.update(r[0] for r in self.conn.execute("SELECT id FROM blocks WHERE pair_of = ?", (root,)))
        return members

    def walk_leaves(self, bid):
        """The original leaves below a node, in tree order (a leaf gives itself). Follows ``fold`` and
        ``summary`` edges, and ``loaded_from`` for loaded blocks."""
        out, seen = [], set()

        def visit(b):
            if b in seen:
                return
            seen.add(b)
            kids = self.children(b) or self.targets(b, "loaded_from")
            if not kids:
                out.append(b)
            for k in kids:
                visit(k)

        visit(bid)
        return out

    # ------------------------------------------------------------------ rendering

    def render_block(self, bid, label="", protected=False):
        """Deterministic text of one node. ``label`` (e.g. ``"LOD "``) goes in front of the ID in the brackets;
        ``protected`` (ticket 1240) writes ``PRT`` after the ID (``[B-x PRT] ...``, ``[B-n PRT = FLD B-a..B-d] ...``).

        * leaf, loaded: ``[B-x] content``
        * fold: ``[B-n = FLD B-a..B-d] stub`` (sources from the ``fold`` edges)
        * summary: ``[B-n] text [sources: B-c, B-d]`` (sources from the ``summary`` edges)
        """
        key = (bid, label, bool(protected))
        if key not in self._rendered:
            kind = self.conn.execute("SELECT kind FROM blocks WHERE id = ?", (bid,)).fetchone()[0]
            name, text = block_id.encode(bid), self.content(bid)
            if protected:
                name += " PRT"
            if kind == "fold":
                out = "[%s%s = FLD %s] %s" % (label, name, span(self.targets(bid, "fold")), text)
            elif kind == "summary":  # legacy SUM node (before ticket 1140)
                srcs = ", ".join(block_id.encode(i) for i in self.targets(bid, "summary"))
                out = "[%s%s] %s [sources: %s]" % (label, name, text, srcs)
            else:
                out = "[%s%s] %s" % (label, name, text)
            self._rendered[key] = out
        return self._rendered[key]

    def render(self, session, op_id=None):
        """The context: the frontier (current, or as of ``op_id``) as a list of :class:`Rendered`."""
        ids = self._frontier_ids(session, op_id)
        prot = self.protected_ids(session)  # one query per request (ticket 1240)
        meta = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.conn.execute("SELECT id, kind, role FROM blocks WHERE id IN (%s)"
                                       % ",".join("?" * len(chunk)), chunk):
                meta[r["id"]] = r
        return [Rendered(b, meta[b]["kind"], meta[b]["role"], self.render_block(b, protected=b in prot), b in prot)
                for b in ids]

    def _fill(self, ids):
        return sum(len(self.render_block(b)) for b in ids)  # unprotected form: 4 characters per PRT block less, an estimate

    def fill_chars(self, session, op_id=None):
        """Size of the rendered frontier in characters (the caller estimates tokens)."""
        return self._fill(self._frontier_ids(session, op_id))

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


def open_store(db_path=None):
    """Open (and initialise) the store using config/environment precedence; ``blocks/`` is stored alongside it."""
    return Store(db_path)
