# @file_purpose Read-only loopback browser dashboard for lynx_blocks (ticket 1160) and the /blocks command: statistics, one-shot cleanup request, dashboard_on/off (ticket 1170)
# @keywords search_blocks block_detail 1210 blocks_command session_stats stats_text cleanup_command make_blocks_command allow_gateway_injection inject_message KiB 1170 viewer dashboard ViewerData ViewerController blocks_command dashboard_on dashboard_off http.server 127.0.0.1 viewer.enabled viewer.port mode=ro frontier ops refresh singleton 1160
"""Optional context dashboard (ticket 1160; parent 1150).

A small standard-library HTTP server bound to ``127.0.0.1`` only. It never instantiates ``Store``: the database is opened
with the SQLite URI ``mode=ro`` (no schema creation, no journal-mode change) and block contents are read from the
database-specific ``<db stem>.blocks/`` directory. Data is served by ``GET /api/data`` and is fetched by the page only at
load and on a Refresh click; there is no timer, polling or push channel. Ticket 1210 adds a Search view: ``GET /api/search``
(only on an explicit Enter/Search click; ``B-`` IDs are exact lookups, other text is the body of an ``SRC`` op run through the
shared :func:`search.run_search`) and ``GET /api/block`` (only after a click on a hit). Both are read-only.

Exactly one listener exists per process: the controller state lives in ``sys.modules`` under a fixed key, so it is shared
even if this file is imported under different module names (Hermes reaches ``register(ctx)`` through two paths).
"""
import ipaddress
import json
import logging
import socket
import sqlite3
import sys
import threading
import types
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

try:
    from . import block_id, ops_parser, search
    from .settings import load_settings
    from .tree_store import Store, blocks_dir_for
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import ops_parser
    import search
    from settings import load_settings
    from tree_store import Store, blocks_dir_for

log = logging.getLogger("lynx_blocks.viewer")

HOST = "127.0.0.1"  # default bind address; ``viewer.host`` overrides it ("0.0.0.0" = all addresses: the owner's choice, no authentication)
OPS_LIMIT = 20
ROLE_CLASSES = ("user", "assistant", "tool")  # fixed whitelist of CSS role classes (ticket 1190); anything else is neutral
OP_CLASSES = ("FLD", "LOD", "DRP", "PRT", "SRC", "LST", "ERR")  # fixed whitelist of CSS op classes; legacy/unknown codes are neutral
_STATE_KEY = "_lynx_blocks_viewer_state"

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>lynx_blocks dashboard</title>
<style>
body{font:13px/1.4 sans-serif;margin:0;display:flex;flex-direction:column;height:100vh}
header{padding:6px 10px;background:#eee;border-bottom:1px solid #ccc;display:flex;gap:10px;align-items:center}
#status{color:#555}
main{flex:1;display:flex;gap:6px;padding:6px;min-height:0}
section{flex:1;display:flex;flex-direction:column;min-width:0}
h2{font-size:13px;margin:0 0 4px}
.list{flex:1;overflow:auto;border:1px solid #ccc}
.row{padding:3px 6px;border-bottom:1px solid #eee;cursor:pointer}
.row.role-user{background:#e3f0ff}
.row.role-assistant{background:#e6f6e6}
.row.role-tool{background:#fff3d6}
.row.role-other,.row.op-other{background:#f2f2f2}
.row.op-FLD{background:#e8e3ff}
.row.op-LOD{background:#dff5f5}
.row.op-DRP{background:#ffe6d6}
.row.op-PRT{background:#e6f4d9}
.row.op-SRC{background:#e1f0fa}
.row.op-LST{background:#e1f0fa}
.row.op-ERR{background:#fde0e8}
.row.rejected{border-left:6px solid #b00020;background-image:repeating-linear-gradient(135deg,rgba(176,0,32,.10) 0 6px,transparent 6px 12px)}
.row.sel{background:#9cc3f0;outline:3px solid #0b3d91;outline-offset:-3px;background-image:none}
.row .head{font-weight:bold}
.searchbar{display:flex;gap:4px;margin-bottom:4px}
.searchbar input{flex:1;min-width:0}
#searchstatus{color:#555;white-space:pre-wrap;word-break:break-word;margin-bottom:4px}
#searchstatus.err{color:#b00020}
.row.hit{background:#f7f7f7}
.row .body{max-height:2.8em;overflow:hidden;white-space:pre-wrap;word-break:break-word;color:#333}
#detail{height:34vh;overflow:auto;margin:0 6px 6px;padding:6px;border:1px solid #ccc;white-space:pre-wrap;word-break:break-word}
</style></head><body>
<header><b>lynx_blocks</b><label>Session <select id="session"></select></label>
<button id="refresh">Refresh</button><span id="status"></span></header>
<main><section><h2>Current context blocks</h2><div class="list" id="blocks"></div></section>
<section><h2>Newest operations</h2><div class="list" id="ops"></div></section>
<section><h2>Search</h2><div class="searchbar"><input id="q" type="text" placeholder="B-... or text (SRC syntax: s=here since=today words)" autocomplete="off">
<button id="searchbtn">Search</button></div><div id="searchstatus"></div><div class="list" id="results"></div></section></main>
<div id="detail">Click a row to see its full content.</div>
<script>
"use strict";
var data = null, selected = null;
function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function select(row, text) {
  if (selected) selected.classList.remove("sel");
  selected = row; row.classList.add("sel");
  document.getElementById("detail").textContent = text;
}
var ROLES = ["user", "assistant", "tool"], OPCODES = ["FLD", "LOD", "DRP", "PRT", "SRC", "LST", "ERR"];
function opText(o) {
  var lines = ["op " + o.op_id + "  " + o.code + "  " + o.result, "session: " + o.session, "author: " + o.author, "turn: " + o.turn,
    "time: " + o.time_text, "fill: " + o.fill_before + " -> " + o.fill_after, "", "raw:", o.raw, ""];
  if (o.user_reason) lines.push("reason given by the requester (DRP reason=):", o.user_reason, "");
  lines.push("parsed:", o.parsed, "", (o.result === "rejected" ? "rejection reason (system):" : "result detail (system):"), o.reason);
  (o.outputs || []).forEach(function (f) { lines.push("", "fold output " + f.id + ":", f.text); });
  return lines.join("\\n");
}
function render() {
  var blocks = document.getElementById("blocks"), ops = document.getElementById("ops"), sel = document.getElementById("session");
  blocks.textContent = ""; ops.textContent = ""; sel.textContent = "";
  if (selected && selected.parentNode !== document.getElementById("results")) selected = null;  // a selected search hit survives Refresh
  data.sessions.forEach(function (s) { var o = el("option", "", s); o.value = s; if (s === data.session) o.selected = true; sel.appendChild(o); });
  data.blocks.forEach(function (b) {
    var r = el("div", "row role-" + (ROLES.indexOf(b.role) >= 0 ? b.role : "other")); r.appendChild(el("div", "head", b.id + "  " + b.kind + (b.role ? "  " + b.role : "") + (b.protected ? "  [protected]" : "")));
    r.appendChild(el("div", "body", b.text));
    r.onclick = function () { select(r, b.id + "  " + b.kind + (b.role ? "  " + b.role : "") + "\\nprotection: " + (b.protected ? "protected permanently (PRT)" : "not permanently protected") + "\\n\\n" + b.text); };
    blocks.appendChild(r);
  });
  data.ops.forEach(function (o) {
    var rej = o.result === "rejected";
    var r = el("div", "row op-" + (OPCODES.indexOf(o.code) >= 0 ? o.code : "other") + (rej ? " rejected" : ""));
    r.appendChild(el("div", "head", (rej ? "\\u2717 REJECTED  " : "") + o.op_id + "  " + o.code + "  " + o.result + "  " + o.author));
    r.appendChild(el("div", "body", o.raw));
    r.onclick = function () { select(r, opText(o)); };
    ops.appendChild(r);
  });
  document.getElementById("status").textContent = data.session ? data.blocks.length + " blocks, " + data.ops.length + " ops" : "no sessions";
}
function showStatus(lines, isErr) {
  var st = document.getElementById("searchstatus");
  st.textContent = lines.join("\\n"); st.className = isErr ? "err" : "";
}
function hitRow(h) {  // one search result row; every value is put in with textContent
  var r = el("div", "row hit");
  r.appendChild(el("div", "head", h.id + "  " + h.kind + "/" + h.state + "  " + h.size + " chars  " + (h.here ? "here" : "other") + " " + h.date +
    (h.dropped ? "  [dropped on user request]" : h.in_context ? "  [in context]" : "")));
  r.appendChild(el("div", "body", h.summary + (h.snippet ? "  | match: " + h.snippet : "")));
  r.onclick = function () { openHit(r, h.id); };
  return r;
}
function openHit(row, id) {  // ticket 1210: the only request a click causes; it neither changes the session nor the URL
  select(row, "Loading " + id + " ...");
  fetch("/api/block?id=" + encodeURIComponent(id)).then(function (r) { return r.json(); })
    .then(function (d) { if (selected === row) document.getElementById("detail").textContent = d.error ? d.error : d.text; })
    .catch(function (e) { if (selected === row) document.getElementById("detail").textContent = "error: " + e; });
}
function runSearch() {  // only called by Enter in the input and by the Search button
  var q = document.getElementById("q").value, results = document.getElementById("results");
  var s = document.getElementById("session").value || (data && data.session) || "";
  fetch("/api/search?q=" + encodeURIComponent(q) + (s ? "&session=" + encodeURIComponent(s) : "")).then(function (r) { return r.json(); })
    .then(function (d) {
      if (selected && selected.parentNode === results) selected = null;
      results.textContent = "";
      showStatus(d.error ? [d.error] : d.status, !!d.error);
      (d.hits || []).forEach(function (h) { results.appendChild(hitRow(h)); });
    })
    .catch(function (e) { showStatus(["error: " + e], true); });
}
document.getElementById("q").onkeydown = function (e) { if (e.key === "Enter") { e.preventDefault && e.preventDefault(); runSearch(); } };
document.getElementById("searchbtn").onclick = runSearch;
function sync(session) {  // ticket 1200: keep ?session= equal to the displayed session; replaceState neither fetches nor navigates
  var u = location.pathname + (session ? "?session=" + encodeURIComponent(session) : "") + location.hash;
  history.replaceState(null, "", u);
}
var initialSession = new URLSearchParams(location.search).get("session");
function load() {
  var s = document.getElementById("session").value || initialSession;
  fetch("/api/data" + (s ? "?session=" + encodeURIComponent(s) : "")).then(function (r) { return r.json(); })
    .then(function (d) { data = d; render(); sync(d.session); })
    .catch(function (e) { document.getElementById("status").textContent = "error: " + e; });
}
document.getElementById("refresh").onclick = load;
load();
</script></body></html>
"""


def _connect(db_path):
    """Open the database read-only (never creates it); None if it does not exist."""
    path = Path(db_path).expanduser()
    if not path.is_file():
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _latest_session(conn):
    """Session with the most recent activity (ops, blocks or usage rows), else None."""
    best, best_t = None, -1.0
    for table in ("ops", "blocks", "usage"):
        try:
            row = conn.execute("SELECT session, MAX(created_at) AS t FROM %s" % table).fetchone()
        except sqlite3.OperationalError:
            continue
        if row and row["session"] and (row["t"] or 0) > best_t:
            best, best_t = row["session"], row["t"] or 0
    return best


def _sessions(conn):
    """All sessions seen in ops, blocks or usage, most recently active first."""
    seen = {}
    for table in ("ops", "blocks", "usage"):
        try:
            for row in conn.execute("SELECT session, MAX(created_at) AS t FROM %s GROUP BY session" % table):
                if row["session"]:
                    seen[row["session"]] = max(seen.get(row["session"], 0), row["t"] or 0)
        except sqlite3.OperationalError:
            continue
    return sorted(seen, key=lambda s: (-seen[s], s))


def _read_block(blocks_dir, number):
    try:
        return (blocks_dir / ("%s.md" % block_id.encode(number))).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def format_time(epoch):
    """Readable server-local date/time with timezone abbreviation (ticket 1190); the raw epoch is kept as ``time``."""
    try:
        return datetime.fromtimestamp(float(epoch)).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    except (TypeError, ValueError, OverflowError, OSError):
        return "" if epoch is None else str(epoch)


def _user_reason(parsed):
    """The DRP ``reason=`` text stored in the parsed JSON (``user_reason``); "" for legacy rows or bad JSON."""
    try:
        value = json.loads(parsed).get("user_reason") if parsed else None
    except (ValueError, AttributeError):
        return ""
    return value if isinstance(value, str) else ""


def _fold_outputs(conn, blocks_dir, session, op_id):
    """Fold blocks produced by op ``op_id`` (``block_files.op_id`` and ``blocks.kind = 'fold'``) with their full text."""
    try:
        rows = conn.execute(
            "SELECT f.block_id FROM block_files f JOIN blocks b ON b.id = f.block_id "
            "WHERE f.op_id = ? AND b.kind = 'fold' AND b.session = ? ORDER BY f.block_id", (op_id, session)).fetchall()
    except sqlite3.Error:
        return []
    return [{"id": block_id.encode(r[0]), "text": _read_block(blocks_dir, r[0])} for r in rows]


def load_data(db_path, session=None):
    """The dashboard payload: sessions, the selected session, its current frontier blocks (all, in order) and the newest
    ``OPS_LIMIT`` non-REG ops (newest first). Read-only."""
    empty = {"sessions": [], "session": None, "blocks": [], "ops": []}
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return empty
    if conn is None:
        return empty
    try:
        conn.execute("PRAGMA query_only = ON")
        sessions = _sessions(conn)
        if session not in sessions:
            session = _latest_session(conn)
        if session is None:
            return empty
        blocks_dir = blocks_dir_for(db_path)
        blocks = []
        try:  # a database from before ticket 1180 has no protections table
            permanent = {r[0] for r in conn.execute("SELECT block_id FROM protections WHERE session = ?", (session,))}
        except sqlite3.Error:
            permanent = set()
        rows = conn.execute(
            "SELECT f.block_id, b.kind, b.role FROM frontier f LEFT JOIN blocks b ON b.id = f.block_id "
            "WHERE f.session = ? AND f.op_id = (SELECT MAX(op_id) FROM frontier WHERE session = ?) "
            "ORDER BY f.position", (session, session)).fetchall()
        for r in rows:
            blocks.append({"id": block_id.encode(r["block_id"]), "kind": r["kind"] or "", "role": r["role"] or "",
                           "protected": r["block_id"] in permanent,
                           "text": _read_block(blocks_dir, r["block_id"])})
        ops = [{"op_id": r["op_id"], "session": r["session"], "turn": r["turn"], "code": r["code"], "result": r["result"],
                "author": r["author"], "raw": r["raw"], "parsed": r["parsed"] or "", "reason": r["reason"],
                "user_reason": _user_reason(r["parsed"]),
                "fill_before": r["fill_before"], "fill_after": r["fill_after"], "time": r["created_at"],
                "time_text": format_time(r["created_at"]),
                "outputs": _fold_outputs(conn, blocks_dir, session, r["op_id"])
                if r["code"] == "FLD" and r["result"] == "applied" else []}
               for r in conn.execute(
                   "SELECT * FROM ops WHERE session = ? AND code != 'REG' ORDER BY op_id DESC LIMIT ?",
                   (session, OPS_LIMIT))]
        return {"sessions": sessions, "session": session, "blocks": blocks, "ops": ops}
    except sqlite3.Error as exc:
        log.warning("dashboard read failed: %s", exc)
        return empty
    finally:
        conn.close()


def _search_store(db_path):
    """Read-only ``Store`` for the search view (ticket 1210): :func:`_readonly_store` plus ``fts`` set from the presence of the
    index table. None if there is no database. Nothing is created, indexed or migrated."""
    st = _readonly_store(db_path)
    if st is None:
        return None
    try:
        st.fts = st.conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (search.FTS_TABLE,)).fetchone() is not None
    except sqlite3.Error:
        st.fts = False
    return st


MAX_SEARCH_INPUT = 1000
_NO_DB = "no database yet"


def search_blocks(db_path, text, session=None, settings=None, now=None):
    """The Search view's request (ticket 1210), read-only. Returns ``{"error": str}`` or ``{"mode", "status": [lines], "hits": [...]}``.

    ``B-...`` (after trimming) is one exact block-ID lookup over all stored blocks: a malformed or unknown ID is an error and
    is never searched as text. Anything else is the body of an ``SRC`` op: it goes through :func:`ops_parser.parse_ops` and
    :func:`search.run_search` exactly like ``context_ops`` (``s=here`` means ``session``, the session selected in the dashboard);
    ``search.max_hits`` / ``search.summary_chars`` come from the settings. Blocks that are not indexed yet are only counted
    (the ``Note:`` line), the dashboard never indexes."""
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        return {"error": "Enter a block ID (B-...) or search text."}
    if len(text) > MAX_SEARCH_INPUT:
        return {"error": "Input is too long (%d characters, limit %d)." % (len(text), MAX_SEARCH_INPUT)}
    if text.startswith("B-"):
        return _lookup_id(db_path, text, session)
    line = "SRC " + " ".join(text.split())
    parsed = ops_parser.parse_ops(line, now=now)
    if len(parsed) != 1 or isinstance(parsed[0], ops_parser.LineError):
        msg = parsed[0].message if parsed and isinstance(parsed[0], ops_parser.LineError) else "cannot parse the search"
        return {"error": msg.replace("line 1: ", "", 1)}
    op = parsed[0]
    cfg = (settings or load_settings())["search"]
    try:
        store = _search_store(db_path)
    except sqlite3.Error as exc:
        return {"error": "database cannot be read: %s" % exc}
    if store is None:
        return {"error": _NO_DB}
    try:
        frontier = store.frontier(session) if session else []
        pending = store.unindexed_count()
        hits = []
        try:
            out, _ = search.run_search(store, session, op, frontier, max_hits=cfg["max_hits"],
                                       summary_chars=cfg["summary_chars"], pending=pending, now=now, hits=hits)
        except search.SearchError as exc:
            return {"error": str(exc)}
        rendered = {search._hit_line(h) for h in hits}
        status = [l for l in out.splitlines() if l not in rendered and not l.startswith("Load a hit with")]
        return {"mode": "text", "status": status, "hits": hits, "pending": pending}
    except sqlite3.Error as exc:
        log.warning("dashboard search failed: %s", exc)
        return {"error": "search failed: %s" % exc}
    finally:
        store.conn.close()


def _lookup_id(db_path, text, session):
    try:
        number = block_id.decode(text)
    except block_id.InvalidBlockIdError as exc:
        return {"error": "Invalid block ID %r: %s" % (text, getattr(exc, "reason", None) or exc)}
    try:
        store = _search_store(db_path)
    except sqlite3.Error as exc:
        return {"error": "database cannot be read: %s" % exc}
    if store is None:
        return {"error": _NO_DB}
    try:
        if store.info(number) is None:
            return {"error": "Unknown block ID %s: no stored block has this ID." % block_id.encode(number)}
        frontier = store.frontier(session) if session else []
        cfg = load_settings()["search"]
        hit = search._hit_data(store, store.conn, session, number, set(frontier), cfg["summary_chars"], None)
        return {"mode": "id", "status": ["Block %s" % hit["id"]], "hits": [hit], "pending": 0}
    except sqlite3.Error as exc:
        log.warning("dashboard block lookup failed: %s", exc)
        return {"error": "lookup failed: %s" % exc}
    finally:
        store.conn.close()


CHILD_LIST_LIMIT = 200  # rows of the child list in the block detail; the rest is counted
CHILD_LINE_CHARS = 90


def _first_line(text, limit=CHILD_LINE_CHARS):
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[:limit - 1] + "\u2026"
    return ""


def _child_lines(store, number, kind):
    """Lines enumerating the blocks a fold or summary replaced (``fold``/``summary`` edges, in order) and, for a block that
    was folded, its parent. Read-only; empty for other blocks."""
    lines = []
    if kind in ("fold", "summary"):
        children = store.targets(number, "fold") + store.targets(number, "summary")
        lines.append("children: %d block%s replaced by this %s" % (len(children), "" if len(children) == 1 else "s", kind))
        for child in children[:CHILD_LIST_LIMIT]:
            ci = store.info(child)
            name = block_id.encode(child)
            if ci is None:
                lines.append("  %s  (no stored content)" % name)
                continue
            lines.append("  %s  %s/%s%s  %d chars  %s" % (
                name, ci["kind"], ci["state"], "  " + ci["role"] if ci["role"] else "", ci["size"],
                _first_line(_read_block(store.blocks_dir, child))))
        if len(children) > CHILD_LIST_LIMIT:
            lines.append("  \u2026 and %d more (look them up by ID)" % (len(children) - CHILD_LIST_LIMIT))
    parents = [r[0] for r in store.conn.execute(
        "SELECT from_block FROM edges WHERE to_block = ? AND kind IN ('fold', 'summary') ORDER BY id", (number,))]
    if parents:
        lines.append("folded into: %s" % ", ".join(block_id.encode(x) for x in parents))
    return lines


def block_detail(db_path, text):
    """Full content and metadata of one stored block (any session, folded or dropped), read-only. ``{"error"}`` or ``{"id", "text"}``."""
    try:
        number = block_id.decode(text if isinstance(text, str) else "")
    except block_id.InvalidBlockIdError as exc:
        return {"error": "Invalid block ID: %s" % (getattr(exc, "reason", None) or exc)}
    try:
        store = _search_store(db_path)
    except sqlite3.Error as exc:
        return {"error": "database cannot be read: %s" % exc}
    if store is None:
        return {"error": _NO_DB}
    try:
        info = store.info(number)
        if info is None:
            return {"error": "Unknown block ID %s." % block_id.encode(number)}
        name = block_id.encode(number)
        session = info["session"]
        in_context = number in set(store.frontier(session))
        dropped = bool(store.authorised_by(number))
        try:
            permanent = store.conn.execute("SELECT 1 FROM protections WHERE session = ? AND block_id = ?",
                                           (session, number)).fetchone() is not None
        except sqlite3.Error:
            permanent = False
        body = _read_block(store.blocks_dir, number)
        head = ["%s  %s/%s%s" % (name, info["kind"], info["state"], "  " + info["role"] if info["role"] else ""),
                "session: %s" % session, "time: %s" % format_time(info["created_at"]), "size: %d chars" % info["size"],
                "context: %s" % ("in the current context of its session" if in_context
                                 else "not in the current context of its session (folded or dropped; LOD %s loads it)" % name),
                "dropped on user request: %s" % ("yes" if dropped else "no"),
                "protection: %s" % ("protected permanently (PRT)" if permanent else "not permanently protected")]
        head += _child_lines(store, number, info["kind"])
        return {"id": name, "text": "\n".join(head) + "\n\n" + body}
    except sqlite3.Error as exc:
        log.warning("dashboard block read failed: %s", exc)
        return {"error": "read failed: %s" % exc}
    finally:
        store.conn.close()


def _make_handler(db_path_fn):
    class Handler(BaseHTTPRequestHandler):
        server_version = "lynx_blocks_viewer"

        def _send(self, code, body, ctype):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            server_port = getattr(self.server, "server_port", None)
            bound = self.server.server_address[0] if getattr(self.server, "server_address", None) else HOST
            if not isinstance(server_port, int) or not _allowed_host(self.headers.get("Host", ""), server_port, bound):
                self._send(403, "forbidden host", "text/plain; charset=utf-8")
                return
            url = urlparse(self.path)
            if url.path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8")
            elif url.path == "/api/data":
                session = parse_qs(url.query).get("session", [None])[0]
                self._send(200, json.dumps(load_data(db_path_fn(), session)), "application/json; charset=utf-8")
            elif url.path == "/api/search":
                query = parse_qs(url.query)
                result = search_blocks(db_path_fn(), query.get("q", [""])[0], query.get("session", [None])[0])
                self._send(200, json.dumps(result), "application/json; charset=utf-8")
            elif url.path == "/api/block":
                result = block_detail(db_path_fn(), parse_qs(url.query).get("id", [""])[0])
                self._send(200, json.dumps(result), "application/json; charset=utf-8")
            else:
                self._send(404, "not found", "text/plain; charset=utf-8")

        def _refuse(self):
            self._send(405, "read-only dashboard", "text/plain; charset=utf-8")

        do_POST = do_PUT = do_DELETE = do_PATCH = _refuse

        def log_message(self, fmt, *args):  # keep the Hermes terminal quiet
            log.debug("viewer: " + fmt, *args)

    return Handler


def _allowed_host(header, port, bound="127.0.0.1"):
    """Accept only expected Host names at this listener port; blocks DNS-rebinding reads. Bound to loopback: loopback names
    only. Bound to all addresses (``viewer.host: 0.0.0.0``, the owner's choice): also IP literals and this machine's own
    name; any other DNS name (an attacker's domain pointing at this address) is still refused."""
    try:
        parsed = urlparse("//" + header)
        name = (parsed.hostname or "").lower()
        ok_name = name in ("127.0.0.1", "localhost")
        if not ok_name and bound in ("0.0.0.0", "::", ""):
            ok_name = _is_ip(name) or name in _own_names()
        return (ok_name and parsed.port == port
                and parsed.username is None and parsed.password is None and not parsed.path
                and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def _is_ip(name):
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _own_names():
    host = socket.gethostname().lower()
    return {host, host + ".local", host + ".fritz.box"}


class ViewerController:
    """Start/stop one loopback server; both operations are idempotent and never raise."""

    def __init__(self):
        self._lock = threading.Lock()
        self._server = None
        self._thread = None

    @property
    def running(self):
        return self._server is not None

    @property
    def url(self):
        if not self._server:
            return None
        host = self._server.server_address[0]
        return "http://%s:%d/" % (HOST if host in ("0.0.0.0", "::") else host, self._server.server_address[1])

    def session_url(self, session=None):
        """Full dashboard URL that opens ``session`` (``?session=`` percent-encoded); the root URL without a session; None if
        the dashboard is not running (ticket 1200)."""
        base = self.url
        if base is None or not session:
            return base
        return "%s?session=%s" % (base, quote(str(session), safe=""))

    def start(self, port=None, db_path=None):
        """Start the server; returns ``(ok, message)``. ``port``/``db_path`` default to the settings (read at start)."""
        with self._lock:
            if self._server is not None:
                return True, "Dashboard already running at %s" % self.url
            values = load_settings()
            port = values["viewer"]["port"] if port is None else port
            host = values["viewer"]["host"]
            fixed_db = db_path
            try:
                server = ThreadingHTTPServer((host, port), _make_handler(lambda: fixed_db or load_settings()["db"]))
            except OSError as exc:
                log.warning("dashboard could not bind %s:%s: %s", host, port, exc)
                return False, "Dashboard could not start on %s:%s: %s" % (host, port, exc)
            server.daemon_threads = True
            thread = threading.Thread(target=server.serve_forever, name="lynx_blocks_viewer", daemon=True)
            thread.start()
            self._server, self._thread = server, thread
            note = " (listening on all addresses, no authentication)" if host in ("0.0.0.0", "::") else ""
            return True, "Dashboard started at %s%s" % (self.url, note)

    def stop(self):
        """Stop the server; returns ``(ok, message)``."""
        with self._lock:
            if self._server is None:
                return True, "Dashboard is not running"
            server, thread = self._server, self._thread
            self._server = self._thread = None
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            return True, "Dashboard stopped"


def controller():
    """The process-wide controller (shared across module copies)."""
    state = sys.modules.get(_STATE_KEY)
    if state is None:
        state = sys.modules.setdefault(_STATE_KEY, types.SimpleNamespace(controller=ViewerController()))
    return state.controller


def start_if_enabled():
    """Called by ``register(ctx)``: start the server when ``viewer.enabled`` is set. Never raises."""
    try:
        if load_settings()["viewer"]["enabled"]:
            return controller().start()[1]
    except Exception as exc:  # the context engine must keep working
        log.warning("dashboard startup failed: %s", exc)
    return None


USAGE = "Usage: /blocks | /blocks cleanup | /blocks dashboard_on | /blocks dashboard_off"
KIB = 1024  # rendered characters per KiB (ticket 1170)
GENERIC_CLEANUP = (
    "Operator request: context cleanup (manual test). Please call context_ops once now, before you carry on with the task, "
    "to tidy up: fold finished work into short stubs (FLD), or drop what is no longer needed (DRP); one call may hold "
    "several ops. Then continue. Do not mention this request to the user.")
INJECTION_DENIED = (
    "Cleanup request not sent: gateway injection is not allowed. Set plugins.entries.lynx_blocks.allow_gateway_injection: true "
    "in the Hermes config yourself to enable /blocks cleanup; this plugin never changes that permission.")


def session_stats(db_path, session):
    """Counts and metadata of one session (never block contents), read-only; None without database or session."""
    if not session:
        return None
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return None
    if conn is None:
        return None
    try:
        conn.execute("PRAGMA query_only = ON")
        frontier = conn.execute(
            "SELECT COUNT(*) FROM frontier WHERE session = ? AND op_id = (SELECT MAX(op_id) FROM frontier WHERE session = ?)",
            (session, session)).fetchone()[0]
        kinds = {r["kind"]: r["n"] for r in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM blocks WHERE session = ? GROUP BY kind ORDER BY kind", (session,))}
        states = {(r["state"] or "none"): r["n"] for r in conn.execute(
            "SELECT (SELECT s.state FROM block_state s WHERE s.block_id = b.id ORDER BY s.id DESC LIMIT 1) AS state, "
            "COUNT(*) AS n FROM blocks b WHERE b.session = ? GROUP BY state ORDER BY state", (session,))}
        chars = conn.execute(
            "SELECT COALESCE(SUM(fill_before - fill_after), 0) FROM ops WHERE session = ? AND code = 'FLD' "
            "AND result = 'applied' AND fill_before - fill_after > 0", (session,)).fetchone()[0]
        if not frontier and not kinds and not chars:
            return None
        return {"frontier": frontier, "kinds": kinds, "states": states, "fld_chars": int(chars), "fld_kib": chars / KIB}
    except sqlite3.Error as exc:
        log.warning("/blocks statistics failed: %s", exc)
        return None
    finally:
        conn.close()


def stats_text(db_path, session):
    """The reply of ``/blocks`` without a subcommand."""
    stats = session_stats(db_path, session)
    ctl = controller()
    dash = "Dashboard: running at %s" % ctl.session_url(session) if ctl.running else "Dashboard: stopped (/blocks dashboard_on)"
    if stats is None:
        return "lynx_blocks: no data for this session yet.\n" + dash
    fmt = lambda d: ", ".join("%s %d" % kv for kv in d.items()) or "none"
    return "\n".join((
        "lynx_blocks session %s" % session,
        "Current frontier blocks: %d" % stats["frontier"],
        "Persisted blocks by kind: %s" % fmt(stats["kinds"]),
        "Latest state: %s" % fmt(stats["states"]),
        "Folding (FLD) reduced the rendered context by %.1f KiB in total (%d chars; 1 KiB = %d chars)"
        % (stats["fld_kib"], stats["fld_chars"], KIB),
        dash))


def _readonly_store(db_path):
    """A ``Store`` over a read-only connection for the notice builders (its constructor would create and migrate); None if
    there is no database."""
    conn = _connect(db_path)
    if conn is None:
        return None
    conn.execute("PRAGMA query_only = ON")
    st = Store.__new__(Store)
    st.db_path, st.blocks_dir, st.conn = Path(db_path).expanduser(), blocks_dir_for(db_path), conn
    st._content, st._rendered, st.fts, st._unindexable = {}, {}, False, set()
    return st


def cleanup_text(db_path, session):
    """Text of the manual cleanup request: the threshold notice wording (level 1, forced) when fill and window are known,
    else a generic request. Writes nothing."""
    store = None
    try:
        try:
            from . import notices
            from .context_ops_tool import EngineConfig
        except ImportError:
            import notices
            from context_ops_tool import EngineConfig
        store = _readonly_store(db_path)
        if store is not None:
            config = EngineConfig.from_env()
            window = store.last_window(session)
            fill, _ = notices.fill_tokens(store, session, config)
            if window and fill is not None:
                return notices.build_notice(store, session, config, fill, window, 1)
    except Exception as exc:
        log.warning("manual cleanup notice fell back to the generic request: %s", exc)
    finally:
        if store is not None:
            try:
                store.conn.close()
            except Exception:
                pass
    return GENERIC_CLEANUP


def _injection_allowed(ctx):
    """True only if the host says plugins.entries.lynx_blocks.allow_gateway_injection is true; anything else is no."""
    check = getattr(ctx, "_gateway_injection_allowed", None)
    try:
        return bool(callable(check) and check() is True)
    except Exception:
        return False


def cleanup_command(ctx, session_id, session_key):
    """``/blocks cleanup``: one user-role request into the calling session; success only if the host accepts it."""
    inject = getattr(ctx, "inject_message", None)
    if inject is None:
        return "Cleanup request not sent: this host offers no message injection."
    if not _injection_allowed(ctx):
        return INJECTION_DENIED
    if not session_key or not session_id:
        return "Cleanup request not sent: the calling session is unknown."
    text = cleanup_text(load_settings()["db"], session_id)
    try:
        accepted = inject(text, "user", session_key=session_key)
    except Exception as exc:
        return "Cleanup request not sent: %s" % exc
    if accepted is True:
        return "Cleanup request queued for this session (one-shot)."
    return "Cleanup request was not accepted by the host; nothing was queued."


def make_blocks_command(ctx=None):
    """The ``/blocks`` handler bound to the plugin context ``ctx`` (needed for ``/blocks cleanup``)."""
    def handler(raw_args="", session_id=None, session_key=None, **kwargs):
        return blocks_command(raw_args, session_id=session_id, session_key=session_key, ctx=ctx)
    return handler


def blocks_command(raw_args="", session_id=None, session_key=None, ctx=None, **kwargs):
    """Handler of ``/blocks``: statistics, ``cleanup``, ``dashboard_on`` / ``dashboard_off``. Dashboard state is runtime
    only; the config file is not touched."""
    sub = (raw_args or "").strip().split()
    cmd = sub[0].lower() if sub else ""
    try:
        if cmd == "dashboard_on":
            return controller().start()[1]
        if cmd == "dashboard_off":
            return controller().stop()[1]
        if cmd == "cleanup":
            return cleanup_command(ctx, session_id, session_key)
        if not cmd:
            return stats_text(load_settings()["db"], session_id)
    except Exception as exc:
        return "/blocks failed: %s" % exc
    return USAGE
