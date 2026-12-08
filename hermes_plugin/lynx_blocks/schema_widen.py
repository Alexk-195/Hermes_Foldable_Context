# @file_purpose Schema-only migration of an older lynx_blocks database: widens the CHECK constraints so block kind abstract and edge kind abstract_of are accepted, no row is touched
# @keywords schema_widen widen_checks CHECK constraint sqlite_master writable_schema schema_version migration abstract abstract_of older database append-only
"""Widening of the CHECK constraints of an older database (ticket 1025).

A database created before ticket 1025 has ``CHECK`` constraints on ``blocks.kind`` and ``edges.kind`` that do not know the block
kind ``abstract`` and the edge kind ``abstract_of``. SQLite cannot alter a constraint, and the append-only triggers forbid copying
the tables, so the constraint text in ``sqlite_master`` is edited in place. This is the documented procedure for a change that
only admits more values (``PRAGMA writable_schema``, then ``schema_version`` is raised so every connection reloads the schema).
It changes the schema text only; no row of any table is read, rewritten or deleted, so the append-only rule for the data stands.
It is kept apart from ``tree_store.py`` because that module's code must contain no row rewriting at all (a test checks it).
"""
import logging
import sqlite3

log = logging.getLogger("lynx_blocks.schema_widen")

# (table, old tail of the value list, new tail)
CHECK_WIDENING = (("blocks", "'loaded')", "'loaded', 'abstract')"),
                  ("edges", "'authorised_by')", "'authorised_by', 'abstract_of')"))


def widen_checks(conn):
    """Admit ``abstract`` / ``abstract_of`` in a database whose constraints predate them; a no-op for a current one. Call inside
    the schema-init transaction. Best effort: on failure abstracts cannot be stored, nothing else is affected."""
    todo = []
    for table, old, new in CHECK_WIDENING:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        if row and old in row[0] and new not in row[0]:
            todo.append((table, row[0].replace(old, new, 1)))
    if not todo:
        return
    try:
        version = conn.execute("PRAGMA schema_version").fetchone()[0]
        conn.execute("PRAGMA writable_schema = ON")
        try:
            for table, sql in todo:
                conn.execute("UPDATE sqlite_master SET sql = ? WHERE type = 'table' AND name = ?", (sql, table))
            conn.execute("PRAGMA schema_version = %d" % (version + 1))
        finally:
            conn.execute("PRAGMA writable_schema = OFF")
        check = conn.execute("PRAGMA quick_check").fetchone()[0]
        if check != "ok":
            raise sqlite3.DatabaseError("quick_check after widening the CHECK constraints: %s" % check)
    except sqlite3.Error:
        log.warning("could not widen the CHECK constraints for abstracts; abstracts cannot be stored", exc_info=True)
