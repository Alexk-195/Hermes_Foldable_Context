# @file_purpose Read-only database connection and the helpers of the /blocks command: session statistics, one-shot cleanup request text, injection check
# @keywords _connect mode=ro session_stats cleanup_text cleanup_command _readonly_store _injection_allowed GENERIC_CLEANUP INJECTION_DENIED KIB USAGE blocks command allow_gateway_injection inject_message
"""Helpers of the ``/blocks`` command (tickets 1160, 1170) and the read-only SQLite connection of the dashboard.

Split out of :mod:`viewer` (ticket 1260); :mod:`viewer` imports every name here again, so ``viewer.session_stats`` and the
other old names keep working. The functions that need the dashboard controller stay in :mod:`viewer`.
"""
import logging
import sqlite3
from pathlib import Path

try:
    from .settings import load_settings
    from .tree_store import Store, blocks_dir_for
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    from settings import load_settings
    from tree_store import Store, blocks_dir_for

log = logging.getLogger("lynx_blocks.viewer")


def _connect(db_path):
    """Open the database read-only (never creates it); None if it does not exist."""
    path = Path(db_path).expanduser()
    if not path.is_file():
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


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
