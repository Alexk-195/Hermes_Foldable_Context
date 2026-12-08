#!/usr/bin/env python3
# @file_purpose Measures the block-ID echo rate of dev Hermes sessions (ticket 1023): assistant rows that contain a block-ID marker in state.db plus "Discarding bare tool-call marker" lines of agent.log
# @keywords echo rate block id marker bare tool-call marker state.db agent.log assistant rows tool-call turns id_style prefix suffix tools_only measurement 1023
"""Echo rate of block IDs in the model's own output.

Echo = an assistant output that starts with or contains a block-ID marker (``[B-xxx]`` or ``⟦B-xxx⟧``; the check
character is not verified, the model invents IDs). Two sources, because Hermes drops a bare ``[B-xxx]`` beside a tool call before it stores the row:

* ``state.db`` (Hermes session store): assistant rows (stored text, reasoning excluded) that contain a marker;
* ``agent.log``: ``Discarding bare tool-call marker from assistant content: [B-xxx]`` lines of the session.

Denominators: assistant rows (outputs) and assistant rows with tool calls (tool-call turns).
Usage: ``echo_rate.py --since "2026-12-08 17:00:00" [--until ...] [--session ID ...]`` (home: /home/mint/.hermes_dev).
"""
import argparse
import datetime
import json
import re
import sqlite3
from pathlib import Path


HOME = Path("/home/mint/.hermes_dev")
MARKER = re.compile(r"\[(B-[0-9A-Za-z]+)\]|⟦(B-[0-9A-Za-z]+)⟧")
DISCARD = re.compile(r"^(\S+ \S+) WARNING \[([^\]]+)\] .*Discarding bare tool-call marker from assistant content: (.*)$")


def markers(text):
    """Block-ID shaped markers in ``text``. The check character is not verified: the model often invents the next ID
    (``[B-ZZ5]``, ``[B-ZY4]``, ...), and that is an echo of the pattern all the same."""
    return [m.group(0) for m in MARKER.finditer(text or "")]


def measure(sessions, home=HOME):
    """``{session: counts}`` for the given session ids."""
    db = sqlite3.connect("file:%s?mode=ro" % (home / "state.db"), uri=True)
    log = (home / "logs" / "agent.log").read_text(encoding="utf-8", errors="replace").splitlines()
    out = {}
    for sid in sessions:
        rows = db.execute("SELECT content, tool_calls FROM messages WHERE session_id = ? AND role = 'assistant' "
                          "ORDER BY id", (sid,)).fetchall()
        outputs = len(rows)
        turns = sum(1 for _, tc in rows if tc and tc not in ("[]", "null"))
        stored = sum(1 for content, _ in rows if markers(content))
        stored_start = sum(1 for content, _ in rows if markers(content) and MARKER.match((content or "").lstrip()))
        discarded = []
        for line in log:
            m = DISCARD.match(line)
            if m and m.group(2) == sid and markers(m.group(3)):
                discarded.append(m.group(3))
        echoes = stored + len(discarded)
        # a discarded marker is an output that Hermes never stored: add it to the denominators
        total_outputs = outputs + len(discarded)
        total_turns = turns + len(discarded)
        out[sid] = {"assistant_outputs": total_outputs, "tool_call_turns": total_turns, "stored_with_marker": stored,
                    "stored_starting_with_marker": stored_start, "discarded_bare_markers": len(discarded),
                    "echoes": echoes, "echo_rate_outputs": round(echoes / total_outputs, 3) if total_outputs else None,
                    "echo_rate_tool_call_turns": round(len(discarded) / total_turns, 3) if total_turns else None}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", action="append", default=[], help="Hermes session id (repeatable)")
    ap.add_argument("--since", help="local time 'YYYY-MM-DD HH:MM:SS': sessions started from then on")
    ap.add_argument("--until", help="local time: sessions started before")
    ap.add_argument("--home", default=str(HOME))
    args = ap.parse_args()
    home = Path(args.home)
    sessions = list(args.session)
    if args.since:
        lo = datetime.datetime.strptime(args.since, "%Y-%m-%d %H:%M:%S").timestamp()
        hi = datetime.datetime.strptime(args.until, "%Y-%m-%d %H:%M:%S").timestamp() if args.until else 1e18
        db = sqlite3.connect("file:%s?mode=ro" % (home / "state.db"), uri=True)
        sessions += [r[0] for r in db.execute("SELECT id FROM sessions WHERE started_at >= ? AND started_at < ? "
                                              "ORDER BY started_at", (lo, hi))]
    print(json.dumps(measure(sessions, home), indent=2))


if __name__ == "__main__":
    main()
