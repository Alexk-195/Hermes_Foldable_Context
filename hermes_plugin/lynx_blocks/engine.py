# @file_purpose LynxBlocksEngine: Hermes ContextEngine that renders the knowledge tree into each request, serves the context_ops tool and logs usage
# @keywords LynxBlocksEngine ContextEngine lynx_blocks select_context get_tool_schemas handle_tool_call update_from_response clone_for_agent bind_session_state on_session_start thread local Store read cache MAX op_id real user message
"""Hermes context engine of the lynx_blocks plugin (ticket 1015; parent 1010).

Implements select_context (register rows as leaf blocks, render the frontier), the ``context_ops`` tool with the
protection rules, ``update_from_response`` (usage rows), session binding and ``clone_for_agent``. Durable commit,
``compress()`` and the cleanup notices are tickets 1016 and 1017: ``should_compress`` stays False and
``compress`` returns the messages unchanged.

The database is the only truth. The engine keeps no context state: ``bind_session_state`` / ``on_session_start`` only
set the session ID; every call reads the tree from the database. What is kept in memory is a cache that can only be too
small: the ``message_uid`` -> block map of registered rows (registrations are never undone) and the rendered frontier
keyed by ``(session, MAX(op_id))``, re-checked with one query before every use. SQLite connections belong to one thread,
so each thread that calls the engine gets its own :class:`Store` (a clone opens its own, too).
"""
import json
import logging
import threading
from typing import Any, Dict, List, Optional

from agent.context_engine import ContextEngine

try:
    from . import message_blocks
    from .context_ops_tool import TOOL_SCHEMA, EngineConfig, run_context_ops
    from .tree_store import Store
except ImportError:  # loaded by file path without a package (see __init__.py)
    import message_blocks
    from context_ops_tool import TOOL_SCHEMA, EngineConfig, run_context_ops
    from tree_store import Store

log = logging.getLogger("lynx_blocks.engine")


def hermes_real_user_message(msg: Dict[str, Any]) -> bool:
    """Hermes' test for a genuine inbound user message (skills, ``/steer`` and other injected rows are not):
    ``conversation_compression._is_real_user_message``; ``session_rules.turns._is_real_user_turn`` as fallback."""
    try:
        from agent.conversation_compression import _is_real_user_message
        return bool(_is_real_user_message(msg))
    except ImportError:
        from session_rules.turns import _is_real_user_turn
        return bool(_is_real_user_turn(msg))


class LynxBlocksEngine(ContextEngine):
    """Block-based context engine. ``summariser(context_texts, replace_texts, focus) -> str`` serves SUM (ticket 1017
    connects the real one); ``db_path`` None means ``LYNX_BLOCKS_DB`` or the default path."""

    emit_automatic_compaction_status = False

    def __init__(self, config: Optional[EngineConfig] = None, summariser=None, db_path=None,
                 is_real_user_message=None):
        self.config = config or EngineConfig.from_env()
        self.summariser = summariser
        self.db_path = db_path
        self.is_real_user_message = is_real_user_message or hermes_real_user_message
        self.session_id: Optional[str] = None
        self._local = threading.local()
        self._known: Dict[str, int] = {}  # message_uid -> block: cache of registrations
        self._last_rendered_size = 0

    @property
    def name(self) -> str:
        return "lynx_blocks"

    # ------------------------------------------------------------------ storage

    def store(self) -> Store:
        """This thread's connection to the knowledge tree (opened on first use)."""
        store = getattr(self._local, "store", None)
        if store is None:
            store = self._local.store = Store(self.db_path)
        return store

    def close(self) -> None:
        """Close this thread's connection."""
        store = getattr(self._local, "store", None)
        if store is not None:
            store.close()
            self._local.store = None

    def _rendered(self, session):
        """Rendered frontier with a read cache keyed by ``(session, MAX(op_id))``; never the truth."""
        store = self.store()
        cache = getattr(self._local, "render_cache", None)
        key = (session, store.latest_op_id(session))
        if cache is None or cache[0] != key:
            cache = self._local.render_cache = (key, store.render(session))
        return cache[1]

    # ------------------------------------------------------------------ session binding

    def bind_session_state(self, session_db=None, session_id=None, persistence=None, **kwargs) -> None:
        """Only sets the session ID; nothing is rebuilt (the database has everything)."""
        if session_id:
            self.session_id = session_id

    def on_session_start(self, session_id: str, **kwargs) -> None:
        if session_id:
            self.session_id = session_id

    def clone_for_agent(self) -> "LynxBlocksEngine":
        """A new engine with its own connection; copies only configuration and budget numbers, no context state."""
        clone = LynxBlocksEngine(self.config, self.summariser, self.db_path, self.is_real_user_message)
        clone.context_length = self.context_length
        clone.threshold_tokens = self.threshold_tokens
        return clone

    # ------------------------------------------------------------------ rendering

    def select_context(self, request_messages, *, conversation_messages=None, incoming_message=None,
                       budget_tokens=0):
        """Register new rows as leaves and render the frontier of the session into this request (see
        :func:`message_blocks.build_request`). None (request unchanged) without a session or conversation rows."""
        if not self.session_id or not conversation_messages:
            return None
        out = message_blocks.build_request(self.store(), self.session_id, request_messages, conversation_messages,
                                           known=self._known, turn=None, rendered=self._rendered)
        if out is not None:
            self._last_rendered_size = sum(len(message_blocks.content_text(m.get("content"))) for m in out)
        return out

    # ------------------------------------------------------------------ tool

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        return [TOOL_SCHEMA]

    def handle_tool_call(self, name: str, args: Dict[str, Any], **kwargs) -> str:
        if name != TOOL_SCHEMA["name"]:
            return json.dumps({"error": "Unknown context engine tool: %s" % name})
        return run_context_ops(self.store(), self.session_id, args, kwargs.get("messages"), config=self.config,
                               is_real_user_msg=self.is_real_user_message, summariser=self.summariser,
                               context_length=self.context_length, known=self._known)

    # ------------------------------------------------------------------ usage and compaction (1016/1017)

    def update_from_response(self, usage: Dict[str, Any]) -> None:
        self.last_prompt_tokens = usage.get("prompt_tokens", 0)
        self.last_completion_tokens = usage.get("completion_tokens", 0)
        self.last_total_tokens = usage.get("total_tokens", 0)
        if not self.session_id or not usage:
            return
        try:
            store = self.store()
            store.log_usage(self.session_id, store.usage_count(self.session_id) + 1, self.last_prompt_tokens,
                            usage.get("cache_read_tokens") or 0, usage.get("cache_write_tokens") or 0,
                            self._last_rendered_size)
        except Exception:  # logging must never break a turn
            log.warning("could not write the usage row", exc_info=True)

    def should_compress(self, prompt_tokens: Optional[int] = None) -> bool:
        return False

    def compress(self, messages: List[Dict[str, Any]], current_tokens: Optional[int] = None,
                 focus_topic: Optional[str] = None, force: bool = False, memory_context: str = "") -> List[Dict[str, Any]]:
        return messages

    def update_model(self, model, context_length, base_url="", api_key="", provider="", api_mode=""):
        self.context_length = context_length
        self.threshold_tokens = int(context_length * 0.90)
