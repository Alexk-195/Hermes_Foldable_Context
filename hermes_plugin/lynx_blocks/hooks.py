# @file_purpose Plugin hooks of lynx_blocks: pre_llm_call (cleanup notice at turn start) and transform_tool_result (notice on the newest tool result in a tool loop)
# @keywords hooks re-read hint reread_hint pre_llm_call transform_tool_result cleanup notice LynxHooks make_hooks register_hook once per crossing api_content sidecar tool loop newest tool result
"""Hermes hooks that carry the cleanup notice into the conversation (ticket 1017; parent 1010 decision 6).

Pure Python, no Hermes imports. The hooks are registered by ``register(ctx)`` through the general plugin system; that needs
``plugin.yaml`` and ``plugins.enabled: [lynx_blocks]`` (the context-engine loader hands ``register`` a collector whose
``register_hook`` does nothing). They keep no state: each call opens the database (one connection per thread) and decides
from it (:func:`notices.check_notice`), so every instance and process agrees on "already notified".

* ``pre_llm_call`` runs once per turn in ``build_turn_context``, before the turn-start compaction. Its returned context is
  appended to the current user message and stored as that row's ``api_content`` sidecar, so later turns replay the same bytes.
* Inside a tool loop no hook runs before the later API calls, and the engine's ``select_context`` only sees rows that are
  already persisted (``_flush_session_db_after_tool_progress`` stamps them durable before the next request). The one point
  where a not yet persisted tool result can still be extended is ``transform_tool_result``: it runs after the tool returned
  and before the result is appended and flushed, exactly the moment ``_maybe_inject_iteration_budget_warning`` uses. The
  notice is appended to that result (``"\\n\\n" + notice``); nothing already sent or persisted is touched.
"""
import logging
import threading
from pathlib import Path

try:
    from . import headlines, notices
    from .message_blocks import strip_echo
    from .context_ops_tool import TOOL_NAME, EngineConfig
    from .tree_store import Store, db_path_from_env
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import headlines
    import notices
    from message_blocks import strip_echo
    from context_ops_tool import TOOL_NAME, EngineConfig
    from tree_store import Store, db_path_from_env

log = logging.getLogger("lynx_blocks.hooks")


class LynxHooks:
    """The two hook callbacks, sharing settings and a database path (None = config, ``LYNX_BLOCKS_DB``, or default)."""

    def __init__(self, config=None, db_path=None):
        self.config = config or EngineConfig.from_env()
        self.db_path = db_path
        self._local = threading.local()

    def store(self):
        store = getattr(self._local, "store", None)
        target_path = self.db_path if self.db_path is not None else self.config.db
        target = Path(target_path).expanduser() if target_path else db_path_from_env()
        if store is not None and store.db_path != target:
            store.close()
            store = self._local.store = None
        if store is None:
            store = self._local.store = Store(target_path)
        return store

    def pre_llm_call(self, session_id=None, user_message=None, **kwargs):
        """Turn start: ``{"context": notice}`` when the fill is above the cleanup line and this crossing was not notified."""
        try:
            self.config.refresh()
            extra = len(user_message) if isinstance(user_message, str) else 0
            text = notices.check_notice(self.store(), session_id, self.config, "turn_start", extra_chars=extra)
        except Exception:
            log.warning("cleanup notice at turn start failed", exc_info=True)
            return None
        return {"context": text} if text else None

    def transform_llm_output(self, response_text=None, **kwargs):
        """Final reply of a turn (Hermes calls this once, before the reply is shown or stored; ticket 1023): the text without
        an echoed block ID at its start or end, or None (leave unchanged). Hermes ignores an empty replacement, so a reply that
        is nothing but a block ID cannot be blanked from here; it is not changed. Replies of tool-call turns never pass this
        hook (Hermes itself drops a bare ``[x]`` marker beside a tool call before storing it)."""
        if not isinstance(response_text, str):
            return None
        clean = strip_echo(response_text)
        return clean if clean and clean != response_text else None

    def transform_tool_result(self, tool_name=None, result=None, session_id=None, args=None, **kwargs):
        """Tool loop: the result with the re-read hint (ticket 1024: a file whose earlier read is folded) and the cleanup notice
        appended, or None (leave unchanged)."""
        if tool_name == TOOL_NAME or not isinstance(result, str):  # context_ops reports the fill level itself
            return None
        extra = []
        try:
            self.config.refresh()
            hint = headlines.reread_hint(self.store(), session_id, tool_name, args) if session_id else ""
            if hint:
                extra.append(hint)
        except Exception:
            log.warning("re-read hint failed", exc_info=True)
        try:
            text = notices.check_notice(self.store(), session_id, self.config, "tool_loop",
                                        extra_chars=len(result) + sum(len(e) for e in extra))
            if text:
                extra.append(text)
        except Exception:
            log.warning("cleanup notice in the tool loop failed", exc_info=True)
        return result + "\n\n" + "\n\n".join(extra) if extra else None


def make_hooks(config=None, db_path=None):
    """A :class:`LynxHooks`; ``register(ctx)`` registers its two callbacks."""
    return LynxHooks(config, db_path)
