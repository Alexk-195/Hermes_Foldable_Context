#!/usr/bin/env python3
# @file_purpose Live view of the context ops of one lynx_blocks session (ticket 1034): tails the ops table of the database and refreshes a table of the newest cleanup ops
# @keywords watch_ops watch ops live tail follow session context_ops FLD FOD LOD SUM REG fill_before fill_after refresh terminal 1034
"""Watch the context ops of a lynx_blocks session live.

Replaces the hand-rolled ``watch -n 2 "sqlite3 ..."`` command. Opens the database read-only
(``file:...?mode=ro``), so a running Hermes is never disturbed.

Usage: ``watch_ops.py [--db PATH] [--session ID|latest] [-n 20] [--interval 2] [--once]``

Defaults: ``--db`` is ``LYNX_BLOCKS_DB`` or the plugin default (``~/.local/share/lynx_blocks/lynx_blocks.db``);
``--session`` is the latest session (most recent activity in ops/blocks/usage). REG rows (engine bookkeeping)
are skipped, newest ops are shown first. ``--once`` prints once and exits (used by tests); otherwise the screen
is cleared between refreshes and Ctrl-C exits cleanly.
"""
import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

try:  # reuse the plugin default instead of repeating it
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hermes_plugin" / "lynx_blocks"))
    from settings import DEFAULT_DB
except Exception:  # plugin not importable: fall back to the documented default
    DEFAULT_DB = "~/.local/share/lynx_blocks/lynx_blocks.db"


def connect(db_path):
    """Open the database read-only."""
    path = Path(db_path).expanduser()
    if not path.exists():
        raise SystemExit("no database at %s" % path)
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn, path


def latest_session(conn):
    """Session with the most recent activity (ops, blocks or usage rows), else None."""
    best, best_t = None, -1.0
    for table, col in (("ops", "created_at"), ("blocks", "created_at"), ("usage", "created_at")):
        try:
            row = conn.execute("SELECT session, MAX(%s) AS t FROM %s" % (col, table)).fetchone()
        except sqlite3.OperationalError:
            continue
        if row and row["session"] and (row["t"] or 0) > best_t:
            best, best_t = row["session"], row["t"] or 0
    return best


def one_line(text, width):
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[:max(0, width - 3)] + "..."


def fetch_ops(conn, session, limit):
    """Newest non-REG ops of the session, newest first."""
    return conn.execute(
        "SELECT op_id, created_at, author, code, result, raw, reason, fill_before, fill_after "
        "FROM ops WHERE session = ? AND code != 'REG' ORDER BY op_id DESC LIMIT ?",
        (session, limit)).fetchall()


def render(conn, path, session, limit):
    """One frame of the watch view as a string."""
    rows = fetch_ops(conn, session, limit)
    out = ["lynx_blocks ops  db=%s  session=%s  %s" % (path, session, time.strftime("%Y-%m-%d %H:%M:%S")),
           "%-6s %-8s %-16s %-5s %-8s %-80s %-60s %s" % ("op_id", "time", "author", "code", "result", "raw", "reason", "fill")]
    for r in rows:
        stamp = time.strftime("%H:%M:%S", time.localtime(r["created_at"])) if r["created_at"] else "-"
        fb = r["fill_before"] if r["fill_before"] is not None else "-"
        fa = r["fill_after"] if r["fill_after"] is not None else "-"
        out.append("%-6s %-8s %-16s %-5s %-8s %-80s %-60s %s -> %s" % (
            r["op_id"], stamp, one_line(r["author"], 16), one_line(r["code"], 5), one_line(r["result"], 8),
            one_line(r["raw"], 80), one_line(r["reason"], 60), fb, fa))
    if not rows:
        out.append("(no ops)")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=os.environ.get("LYNX_BLOCKS_DB") or DEFAULT_DB,
                    help="database path (default: LYNX_BLOCKS_DB or the plugin default)")
    ap.add_argument("--session", default="latest", help="session id (default: latest session)")
    ap.add_argument("-n", type=int, default=20, help="rows to show (default: 20)")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between refreshes (default: 2)")
    ap.add_argument("--once", action="store_true", help="print once and exit (used by tests)")
    args = ap.parse_args(argv)

    conn, path = connect(args.db)
    session = args.session
    if session == "latest":
        session = latest_session(conn)
        if not session:
            raise SystemExit("no sessions in %s" % path)

    if args.once:
        print(render(conn, path, session, args.n))
        return 0
    try:
        first = True
        while True:
            frame = render(conn, path, session, args.n)
            if not first:
                print("\033[2J\033[H", end="")  # clear screen, cursor home
            print(frame, flush=True)
            first = False
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
