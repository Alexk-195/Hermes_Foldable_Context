# @file_purpose Measurement report of one lynx_blocks session (ticket 1018): fill level, ops per cleanup, cache per API call, first changed block, knowledge tree size and the tree itself
# @keywords report measurement fill level ops cleanup applied rejected cache read write first changed block predicted cache break tree depth size walk stub leaves latest session LYNX_BLOCKS_DB loaded_chars loaded size LOD
"""Read-only report on the knowledge tree database (parent ticket 1010: "Measurement").

``python report.py [--db PATH] [--session ID|latest|biggest] [--list] [--no-tree] [--leaf-width N]``

The database is opened read-only (``mode=ro``), so a running Hermes is never disturbed. Sections: sessions, fill level
over time (one line per API call, notices marked), ops per cleanup (a cleanup = the ops after one notice), cache read and
write per call, position of the first block that differs from the previous request (predicted cache break; needs the
``usage.op_id`` of 1017, older rows show ``-``), size and depth of the tree, the tree (every inner node with its
children down to the leaves, leaves abbreviated) and a walk check (every inner node reaches only original leaves).
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

try:
    from . import block_id, tree_store
except ImportError:  # run as a script or loaded as a top-level module
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import block_id
    import tree_store

DEFAULT_DB = "~/.local/share/lynx_blocks/lynx_blocks.db"
INNER = ("fold", "summary")


def connect(db_path):
    """Open the database read-only."""
    path = Path(db_path).expanduser()
    if not path.exists():
        raise SystemExit("no database at %s" % path)
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn, path


def name(bid):
    return block_id.encode(bid)


def sessions(conn):
    """All sessions: id, blocks, usage rows, ops, last activity (newest first)."""
    rows = conn.execute(
        "SELECT session, COUNT(*) AS blocks, MAX(created_at) AS last FROM blocks GROUP BY session").fetchall()
    out = []
    for r in rows:
        s = r["session"]
        usage = conn.execute("SELECT COUNT(*), MAX(created_at) FROM usage WHERE session=? AND source='main'", (s,)).fetchone()
        ops = conn.execute("SELECT COUNT(*) FROM ops WHERE session=?", (s,)).fetchone()[0]
        out.append({"session": s, "blocks": r["blocks"], "calls": usage[0], "ops": ops,
                    "last": max(r["last"] or 0, usage[1] or 0)})
    return sorted(out, key=lambda d: -d["last"])


def latest_session(conn):
    ss = sessions(conn)
    return ss[0]["session"] if ss else None


def stamp(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) if t else "-"


def one_line(text, width):
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[:max(0, width - 3)] + "..."


def loaded_note(op):
    """``  loaded N characters`` for an applied LOD whose ``parsed`` carries the size (ticket 1032); a partial LOD
    also lists the range and its size. ``""`` otherwise."""
    if op["code"] != "LOD" or op["result"] != "applied":
        return ""
    try:
        parsed = json.loads(op["parsed"]) if op["parsed"] else None
    except ValueError:
        return ""
    loaded = parsed.get("loaded_chars") if isinstance(parsed, dict) else None
    if not isinstance(loaded, dict):
        return ""
    note = "  loaded %d characters" % loaded.get("total", 0)
    partials = [s for s in loaded.get("segments", []) if not s.get("whole")]
    if partials:
        note += " (" + ", ".join("%s:%d-%d %d characters" % (s["block"], s["first"], s["last"], s["chars"])
                                 for s in partials) + ")"
    return note


class Report:
    def __init__(self, conn, session, blocks_dir=None):
        self.c, self.s, self.blocks_dir = conn, session, blocks_dir
        self._content = {}

    # -------------------------------------------------------------- helpers
    def content(self, bid):
        if bid not in self._content:
            p = self.blocks_dir / ("%s.md" % name(bid)) if self.blocks_dir else None
            try:
                self._content[bid] = p.read_text(errors="replace") if p else ""
            except OSError:
                self._content[bid] = "<file missing>"
        return self._content[bid]

    def frontier(self, op_id):
        rows = self.c.execute(
            "SELECT block_id FROM frontier WHERE session=? AND op_id=(SELECT MAX(op_id) FROM frontier WHERE session=? AND op_id<=?) "
            "ORDER BY position", (self.s, self.s, op_id)).fetchall()
        return [r[0] for r in rows]

    def sizes(self, ids):
        out = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.c.execute("SELECT block_id, size FROM block_files WHERE block_id IN (%s)" % ",".join("?" * len(chunk)), chunk):
                out[r[0]] = r[1]
        return out

    # -------------------------------------------------------------- sections
    def usage_rows(self):
        return [dict(r) for r in self.c.execute(
            "SELECT * FROM usage WHERE session=? AND source='main' ORDER BY id", (self.s,))]

    def fill_and_cache(self, out):
        rows = self.usage_rows()
        notes = [dict(r) for r in self.c.execute("SELECT * FROM notices WHERE session=? ORDER BY id", (self.s,))]
        sums = [dict(r) for r in self.c.execute("SELECT * FROM usage WHERE session=? AND source='sum' ORDER BY id", (self.s,))]
        out.append("== Fill level, cache and first changed block per API call (%d calls, %d summariser calls) ==" % (len(rows), len(sums)))
        out.append("%4s %8s %8s %6s %8s %8s %6s %5s  %s" % (
            "call", "time", "prompt", "fill%", "cache_rd", "cache_wr", "hit%", "op", "first changed block"))
        prev_ids, prev_sizes, total = None, {}, {"prompt": 0, "read": 0, "write": 0}
        ni = 0
        for r in rows:
            while ni < len(notes) and notes[ni]["created_at"] <= r["created_at"]:
                n = notes[ni]
                if n["kind"] == "notice":
                    out.append("     %8s  -- cleanup NOTICE (%s): fill %s tokens, line %s" % (
                        stamp(n["created_at"]), n["place"], n["fill_tokens"], n["line_tokens"]))
                else:
                    out.append("     %8s  -- re-armed (fill below the line again)" % stamp(n["created_at"]))
                ni += 1
            win = r["window_tokens"] or 0
            pt, cr, cw = r["prompt_tokens"] or 0, r["cache_read_tokens"] or 0, r["cache_write_tokens"] or 0
            total["prompt"] += pt
            total["read"] += cr
            total["write"] += cw
            hit = "%5.1f" % (100.0 * cr / pt) if pt else "    -"
            fillp = "%5.1f" % (100.0 * pt / win) if win else "    -"
            first = "-"
            if r["op_id"] is not None:
                ids = self.frontier(r["op_id"])
                sz = self.sizes(ids)
                if prev_ids is None:
                    first = "(first request)"
                else:
                    k = 0
                    while k < min(len(ids), len(prev_ids)) and ids[k] == prev_ids[k]:
                        k += 1
                    if k == len(prev_ids) and k <= len(ids):
                        first = "none (append only, %d new)" % (len(ids) - k) if len(ids) > k else "none (identical)"
                    else:
                        chars = sum(prev_sizes.get(b, 0) for b in prev_ids[:k])
                        first = "position %d %s (~%d chars of %d kept)" % (k, name(ids[k]) if k < len(ids) else "end", chars,
                                                                           sum(prev_sizes.get(b, 0) for b in prev_ids))
                prev_ids, prev_sizes = ids, sz
            out.append("%4s %8s %8d %6s %8d %8d %6s %5s  %s" % (
                r["api_call"], stamp(r["created_at"]), pt, fillp, cr, cw, hit, r["op_id"] if r["op_id"] is not None else "-", first))
        while ni < len(notes):
            n = notes[ni]
            if n["kind"] == "rearm":
                what = ("re-armed (fill below the line again)" if not n.get("step")
                        else "step lowered to %d (fill below the earlier step)" % n["step"])
            else:
                what = "cleanup NOTICE (%s%s): fill %s tokens, line %s" % (
                    n["place"], ", step %d" % n["step"] if n.get("step") and n["step"] > 1 else "", n["fill_tokens"], n["line_tokens"])
            out.append("     %8s  -- %s" % (stamp(n["created_at"]), what))
            ni += 1
        if rows:
            out.append("total prompt tokens %d, cache read %d (%.1f%%), cache write %d" % (
                total["prompt"], total["read"], 100.0 * total["read"] / max(1, total["prompt"]), total["write"]))
        if sums:
            out.append("summariser calls: %s" % ", ".join("%s input tokens (%s chars)" % (x["prompt_tokens"], x["rendered_size"]) for x in sums))
        commits = self.c.execute("SELECT COUNT(*) FROM commits WHERE session=?", (self.s,)).fetchone()[0]
        out.append("notices given: %d, durable commits: %d" % (sum(1 for n in notes if n["kind"] == "notice"), commits))
        out.append("")

    def ops(self, out):
        allops = [dict(r) for r in self.c.execute("SELECT * FROM ops WHERE session=? ORDER BY op_id", (self.s,))]
        regs = [o for o in allops if o["code"] == "REG"]  # engine bookkeeping: registration of new messages
        ops = [o for o in allops if o["code"] != "REG"]
        notes = [dict(r) for r in self.c.execute("SELECT * FROM notices WHERE session=? AND kind='notice' ORDER BY id", (self.s,))]
        out.append("== Ops per cleanup (%d ops: %d applied, %d rejected) ==" % (
            len(ops), sum(1 for o in ops if o["result"] == "applied"), sum(1 for o in ops if o["result"] == "rejected")))
        groups = {}
        for o in ops:
            if o["author"] == "emergency_compress":
                key = "emergency"
            else:
                key = 0
                for i, n in enumerate(notes, 1):
                    if n["created_at"] <= o["created_at"]:
                        key = i
            groups.setdefault(key, []).append(o)
        for key in sorted(groups, key=lambda k: (k == "emergency", k if k != "emergency" else 0)):
            g = groups[key]
            if key == "emergency":
                title = "emergency ladder (compress)"
            elif key == 0:
                title = "before any notice (model's own initiative)"
            else:
                n = notes[key - 1]
                title = "after notice %d at %s (fill %s, line %s)" % (key, stamp(n["created_at"]), n["fill_tokens"], n["line_tokens"])
            out.append("-- %s: %d applied, %d rejected" % (title, sum(1 for o in g if o["result"] == "applied"),
                                                            sum(1 for o in g if o["result"] == "rejected")))
            for o in g:
                fb, fa = o["fill_before"], o["fill_after"]
                delta = " fill %s->%s" % (fb, fa) if fb is not None and fa is not None else ""
                reason = "" if o["reason"] in ("", "ok") else "  reason: %s" % one_line(o["reason"], 200)
                loaded = loaded_note(o)
                out.append("  op %-4s %-3s %-8s %-18s %s%s%s%s" % (o["op_id"], o["code"], o["result"], o["author"],
                                                                  one_line(o["raw"], 70), delta, reason, loaded))
        if not ops:
            out.append("(no ops)")
        out.append("(plus %d REG rows: the engine registering new messages, not cleanup ops)" % len(regs))
        out.append("")

    def tree_data(self):
        """Inner nodes of the session, children map, roots (inner nodes that are nobody's child), states."""
        blocks = {r["id"]: dict(r) for r in self.c.execute("SELECT id, kind, role FROM blocks WHERE session=?", (self.s,))}
        ids = list(blocks)
        children = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.c.execute("SELECT from_block, to_block, kind, position FROM edges WHERE kind IN ('fold','summary') "
                                    "AND from_block IN (%s) ORDER BY from_block, position" % ",".join("?" * len(chunk)), chunk):
                children.setdefault(r[0], []).append(r[1])
        loaded = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.c.execute("SELECT from_block, to_block FROM edges WHERE kind='loaded_from' AND from_block IN (%s) "
                                    "ORDER BY from_block, position" % ",".join("?" * len(chunk)), chunk):
                if r[1] not in loaded.setdefault(r[0], []):  # a partial LOD may point at one block twice (1020)
                    loaded[r[0]].append(r[1])
        state = {}
        for r in self.c.execute("SELECT b.block_id, b.state FROM block_state b WHERE b.id IN "
                                "(SELECT MAX(id) FROM block_state GROUP BY block_id) AND b.block_id IN "
                                "(SELECT id FROM blocks WHERE session=?)", (self.s,)):
            state[r[0]] = r[1]
        self.unused = sum(1 for b in blocks if state.get(b) == "unused")  # reserved numbers of rejected ops: no file, no node
        for b in [b for b in blocks if state.get(b) == "unused"]:
            del blocks[b]
        return blocks, children, loaded, state

    def tree(self, out, show_tree=True, leaf_width=60):
        blocks, children, loaded, state = self.tree_data()
        kinds = {}
        for b in blocks.values():
            kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
        child_of = {k for kids in children.values() for k in kids}
        inner = [b for b, d in blocks.items() if d["kind"] in INNER]
        roots = sorted(b for b in inner if b not in child_of)
        depth_cache = {}

        def depth(b, stack=()):
            if b in depth_cache:
                return depth_cache[b]
            if b in stack:
                return 0
            kids = [k for k in children.get(b, []) if k in blocks and blocks[k]["kind"] in INNER]
            depth_cache[b] = 1 + max([depth(k, stack + (b,)) for k in kids], default=0) if b in blocks and blocks[b]["kind"] in INNER else 0
            return depth_cache[b]

        leaf_of = {b: self.walk(b, children, loaded) for b in inner}
        out.append("== Knowledge tree ==")
        out.append("blocks %d (%s); %d reserved numbers of rejected ops are not blocks" % (
            len(blocks), ", ".join("%s %d" % (k, v) for k, v in sorted(kinds.items())), self.unused))
        states = {}
        for b in blocks:
            states[state.get(b, "-")] = states.get(state.get(b, "-"), 0) + 1
        out.append("states: %s" % ", ".join("%s %d" % (k, v) for k, v in sorted(states.items())))
        files = {r[0]: r[1] for r in self.c.execute("SELECT block_id, size FROM block_files WHERE block_id IN (SELECT id FROM blocks WHERE session=?)", (self.s,))}
        out.append("block files: %d, %d bytes in total" % (len(files), sum(files.values())))
        if inner:
            out.append("inner nodes %d, roots %d, max depth %d, widest node %d children, largest subtree %d leaves" % (
                len(inner), len(roots), max(depth(b) for b in inner), max(len(children.get(b, [])) for b in inner),
                max(len(set(v)) for v in leaf_of.values())))
        else:
            out.append("no inner nodes yet")
        # walk check
        bad = []
        for b in inner:
            ls = leaf_of[b]
            for l in ls:
                if l not in blocks or blocks[l]["kind"] != "leaf" or l not in files:
                    bad.append((b, l))
            if not ls:
                bad.append((b, None))
        out.append("walk check: %d inner nodes, every one reaches original leaves with files: %s" % (
            len(inner), "OK" if not bad else "FAILED %s" % ", ".join("%s->%s" % (name(a), name(c) if c else "no leaves") for a, c in bad[:10])))
        out.append("")
        if not show_tree:
            return
        out.append("== Tree (inner nodes with children down to the leaves; [state] if not visible) ==")
        seen = set()

        def label(b):
            d = blocks.get(b)
            st = state.get(b)
            mark = "" if st in (None, "visible") else " [%s]" % st
            if d is None:
                return "%s <other session>" % name(b)
            if d["kind"] == "leaf":
                return "%s leaf %s %dc%s: %s" % (name(b), d["role"], files.get(b, 0), mark, one_line(self.content(b), leaf_width))
            if d["kind"] == "loaded":
                return "%s loaded from %s%s" % (name(b), ",".join(name(x) for x in loaded.get(b, [])), mark)
            op = "FLD" if d["kind"] == "fold" else "SUM"  # summary: legacy node from before ticket 1140
            return "%s %s %dc, %d leaves%s: %s" % (name(b), op, files.get(b, 0), len(set(leaf_of.get(b, []))), mark,
                                                    one_line(self.content(b), leaf_width))

        def show(b, indent):
            out.append("%s%s" % ("  " * indent, label(b)))
            if b in seen:
                return
            seen.add(b)
            for k in children.get(b, []):
                show(k, indent + 1)

        for r in roots:
            show(r, 0)
        if not roots:
            out.append("(no inner nodes)")
        out.append("")

    @staticmethod
    def walk(bid, children, loaded):
        out, seen = [], set()

        def visit(b):
            if b in seen:
                return
            seen.add(b)
            kids = children.get(b) or loaded.get(b)
            if not kids:
                out.append(b)
            for k in kids or []:
                visit(k)
        visit(bid)
        return out


def build(db_path, session=None, show_tree=True, leaf_width=60, list_only=False):
    conn, path = connect(db_path)
    out = ["lynx_blocks report, database %s" % path]
    ss = sessions(conn)
    if not ss:
        return "\n".join(out + ["(empty database)"])
    if session == "biggest":  # Hermes' background review forks are newer but small; this picks the real session
        session = max(ss, key=lambda d: d["calls"])["session"]
    elif session in (None, "latest"):
        session = latest_session(conn)
    out.append("sessions (newest first):")
    for d in ss[:12]:
        out.append("  %s%-34s blocks %-5d calls %-4d ops %-4d last %s" % ("* " if d["session"] == session else "  ", d["session"], d["blocks"],
                                                                         d["calls"], d["ops"], stamp(d["last"])))
    out.append("")
    if list_only:
        return "\n".join(out)
    rep = Report(conn, session, tree_store.blocks_dir_for(path))
    out.append("session %s" % session)
    out.append("")
    rep.fill_and_cache(out)
    rep.ops(out)
    rep.tree(out, show_tree, leaf_width)
    conn.close()
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measurement report of a lynx_blocks session")
    ap.add_argument("--db", default=os.environ.get("LYNX_BLOCKS_DB") or DEFAULT_DB)
    ap.add_argument("--session", default="latest")
    ap.add_argument("--list", action="store_true", help="only list the sessions")
    ap.add_argument("--no-tree", action="store_true")
    ap.add_argument("--leaf-width", type=int, default=60)
    a = ap.parse_args(argv)
    print(build(a.db, a.session, not a.no_tree, a.leaf_width, a.list))
    return 0


if __name__ == "__main__":
    sys.exit(main())
