# @file_purpose Schema, table and index constants, errors, Leaf/Rendered records and line/span helpers of the knowledge tree storage (split out of tree_store.py)
# @keywords tree_schema SCHEMA TABLES TRIGGERS STRUCTURAL_EDGES FTS_TABLE FTS_KINDS FTS_CREATE FTS_TOKENIZER INDEX_BATCH_CHARS USAGE_COLUMNS NOTICE_COLUMNS EDGE_COLUMNS BUSY_TIMEOUT_MS SPAN_LIMIT StoreError Leaf Rendered split_lines span append-only trigger DDL
"""Constants and small records of :mod:`tree_store` (ticket 1014; split out in ticket 1260).

:mod:`tree_store` imports every name here again, so ``tree_store.SCHEMA``, ``tree_store.Leaf`` and the others keep their
old path. Pure Python, no Hermes imports, no database access.
"""
from dataclasses import dataclass
from typing import Optional

try:
    from . import block_id
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    import block_id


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
