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

Split (ticket 1260): the page string is in :mod:`viewer_page`; the read-only connection and the ``/blocks`` helpers
(statistics, cleanup request text) are in :mod:`viewer_blocks`. All old names are still importable from here.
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
from pathlib import Path  # noqa: F401 (tests read viewer.Path)
from urllib.parse import parse_qs, quote, urlparse

try:
    from . import block_id, ops_parser, search
    from .settings import load_settings
    from .tree_store import blocks_dir_for
    from .viewer_blocks import (GENERIC_CLEANUP, INJECTION_DENIED, KIB, USAGE, _connect, _injection_allowed,  # noqa: F401 (re-exported)
                                _readonly_store, cleanup_command, cleanup_text, session_stats)
    from .viewer_page import PAGE
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import ops_parser
    import search
    from settings import load_settings
    from tree_store import blocks_dir_for
    from viewer_blocks import (GENERIC_CLEANUP, INJECTION_DENIED, KIB, USAGE, _connect, _injection_allowed,  # noqa: F401 (re-exported)
                               _readonly_store, cleanup_command, cleanup_text, session_stats)
    from viewer_page import PAGE

log = logging.getLogger("lynx_blocks.viewer")

HOST = "127.0.0.1"  # default bind address; ``viewer.host`` overrides it ("0.0.0.0" = all addresses: the owner's choice, no authentication)
OPS_LIMIT = 20
ROLE_CLASSES = ("user", "assistant", "tool")  # fixed whitelist of CSS role classes (ticket 1190); anything else is neutral
OP_CLASSES = ("FLD", "LOD", "DRP", "PRT", "SRC", "LST", "ERR")  # fixed whitelist of CSS op classes; legacy/unknown codes are neutral
_STATE_KEY = "_lynx_blocks_viewer_state"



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
