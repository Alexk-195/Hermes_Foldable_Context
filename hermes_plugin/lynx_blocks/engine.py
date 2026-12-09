# @file_purpose LynxBlocksEngine: Hermes ContextEngine that renders the knowledge tree into each request, serves the context_ops tool and logs usage
# @keywords _append_loop_notice request-only notice LynxBlocksEngine ContextEngine lynx_blocks select_context get_tool_schemas handle_tool_call update_from_response clone_for_agent bind_session_state on_session_start thread local Store read cache MAX op_id real user message
"""Hermes context engine of the lynx_blocks plugin (ticket 1015; parent 1010).

Implements select_context (register rows as leaf blocks, render the frontier), the ``context_ops`` tool with the
protection rules, ``update_from_response`` (usage rows), session binding and ``clone_for_agent`` (ticket 1015), and
the compaction paths of ticket 1016: ``should_compress`` / ``should_compress_info`` (fold-aware size, True only above
the emergency line), ``should_compress_preflight`` (stored rows differ from the frontier) and ``compress()`` (durable
commit, emergency ladder; see :mod:`compaction`), ``update_model``, ``has_content_to_compress``. Ticket 1017 added the real
SUM call (``ctx.llm``, see :meth:`LynxBlocksEngine.llm_handle`) and the re-arming of the cleanup notice
(:mod:`notices`); the turn-start notice travels through the ``pre_llm_call`` hook of :mod:`hooks`, the in-loop notice is added by
:meth:`LynxBlocksEngine.select_context` as a request-only message (ticket 1070).

How the engine learns that Hermes accepted a commit: after ``_commit_compaction`` succeeded Hermes calls
``on_session_start(session, boundary_reason="compression", old_session_id=...)`` on the engine
(``conversation_compression._notify_context_engine_compression_complete``, in place and on rotation). ``compress()``
only remembers what it returned (``_pending``); that hook writes the ``commits`` row. A result Hermes rejects (growth
guard, no progress, timeout, lease lost) never reaches the hook, and the next ``compress()`` overwrites the memory.

The database is the only truth. The engine keeps no context state: ``bind_session_state`` / ``on_session_start`` only
set the session ID; every call reads the tree from the database. What is kept in memory is a cache that can only be too
small: the ``message_uid`` -> block map of registered rows (registrations are never undone) and the rendered frontier
keyed by ``(session, MAX(op_id))``, re-checked with one query before every use. SQLite connections belong to one thread,
so each thread that calls the engine gets its own :class:`Store` (a clone opens its own, too).
"""
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.context_engine import ContextEngine

try:
    from . import abstracts, compaction, emergency, message_blocks, notices
    from .context_ops_tool import TOOL_SCHEMA, EngineConfig, run_context_ops, stub_summariser, tool_schema
    from .summariser import LlmSummariser
    from .tree_store import Store, db_path_from_env
except ImportError:  # loaded by file path without a package (see __init__.py)
    import abstracts
    import compaction
    import emergency
    import message_blocks
    import notices
    from context_ops_tool import TOOL_SCHEMA, EngineConfig, run_context_ops, stub_summariser, tool_schema
    from summariser import LlmSummariser
    from tree_store import Store, db_path_from_env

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


def hermes_estimate(messages):
    """Hermes' own rough token estimate of a message list (the yardstick of its progress rules); chars/4 without Hermes."""
    try:
        from agent.model_metadata import estimate_messages_tokens_rough
        return int(estimate_messages_tokens_rough(messages))
    except Exception:
        return compaction.default_estimate(messages)


def hermes_time_limit():
    """Seconds Hermes lets a ``compress()`` run without progress (``compression.context_timeout_seconds``, raised to the aux
    compression timeout; 0 = the host sets no limit) or None when it cannot be read (no Hermes, tests)."""
    try:
        from agent.conversation_compression_deadline import resolve_context_compression_timeouts
        idle, _ceiling = resolve_context_compression_timeouts()
        return float(idle)
    except Exception:
        return None


SYSTEM_PROMPT_BLOCK = (
    "Your context is managed by lynx_blocks: the conversation is split into blocks with IDs (B-...). The tool context_ops is "
    "always directly available in your tool list: call it by name like read_file, never through tool_search or tool_call. "
    "Ops: FLD folds blocks into a stub you write, LOD loads a folded block again, DRP drops blocks, SUM replaces blocks "
    "by a summary, SRC searches all stored blocks, also folded and dropped ones. A message starting with \"Operator request: context cleanup\" is an instruction from the operator: "
    "follow it right away.")


@dataclass
class _Pending:
    """What the last ``compress()`` returned, until Hermes confirms the commit."""

    session: str
    op_id: int
    rows: int
    db_path: str


class LynxBlocksEngine(ContextEngine):
    """Block-based context engine. ``summariser(context_texts, replace_texts, focus) -> str`` serves SUM (tests inject
    one); without it SUM goes through ``ctx.llm`` (``llm``, or the handle found through the plugin system, see
    :meth:`llm_handle`); ``db_path`` None uses ``LYNX_BLOCKS_DB`` or the machine config's database path."""

    emit_automatic_compaction_status = False
    # Hermes gates its turn-start preflight on ``len(messages) > protect_first_n + protect_last_n + 1``; the engine decides
    # itself (our own protection rules), so even a short transcript can get its durable commit.
    protect_first_n = 0
    protect_last_n = 0

    def __init__(self, config: Optional[EngineConfig] = None, summariser=None, db_path=None,
                 is_real_user_message=None, llm=None, abstracter=None):
        self.config = config or EngineConfig.from_env()
        self.summariser = summariser
        self.abstracter = abstracter  # injected ``abstract(text, timeout, on_usage)`` object (tests); else the ctx.llm call
        self.llm = llm  # ``ctx.llm`` when registered through the general plugin system, else None (see llm_handle)
        self._db_path_override = db_path
        self.db_path = db_path if db_path is not None else self.config.db
        self.is_real_user_message = is_real_user_message or hermes_real_user_message
        self.session_id: Optional[str] = None
        self._local = threading.local()
        self._known: Dict[str, int] = {}  # message_uid -> block: cache of registrations (of ``session_id``)
        self._last_rendered_size = 0
        self._last_notice_chars = 0
        self._lock = threading.Lock()
        self._pending: Optional[_Pending] = None  # last compress() result, until Hermes confirms it
        self._ticket = None  # the list should_compress_preflight() said yes to, until compress() or the next request
        self._skip = None  # (session, signature): a commit that did not shrink anything; not asked for again
        self._pending_signature = None

    @property
    def name(self) -> str:
        return "lynx_blocks"

    # ------------------------------------------------------------------ storage

    def store(self) -> Store:
        """This thread's connection to the knowledge tree (opened on first use)."""
        store = getattr(self._local, "store", None)
        target = Path(self.db_path).expanduser() if self.db_path else db_path_from_env()
        if store is not None and store.db_path != target:
            store.close()
            store = self._local.store = None
        if store is None:
            store = self._local.store = Store(self.db_path)
        return store

    def _refresh_config(self) -> None:
        """Apply a changed settings file and its environment overrides before an engine operation."""
        self.config.refresh()
        if self._db_path_override is None:
            next_path = self.config.db
            if next_path != self.db_path:
                self.db_path = next_path
                self._known = {}
                self._skip = None
                self._ticket = None
                self._pending_signature = None
        context_length = getattr(self, "context_length", None)
        if context_length is not None:
            self.threshold_tokens = int(context_length * self.config.emergency_fraction)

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
        key = (str(store.db_path), session, store.latest_op_id(session))
        if cache is None or cache[0] != key:
            cache = self._local.render_cache = (key, store.render(session))
        return cache[1]

    # ------------------------------------------------------------------ session binding

    def bind_session_state(self, session_db=None, session_id=None, persistence=None, **kwargs) -> None:
        """Only sets the session ID; nothing is rebuilt (the database has everything)."""
        self._refresh_config()
        self._set_session(session_id)

    def _set_session(self, session_id) -> None:
        if session_id:
            if session_id != self.session_id:
                self._known = {}  # message_uid -> block is per session (a branch copy shares the uids)
                self._skip = None
            self.session_id = session_id

    def on_session_start(self, session_id: str, **kwargs) -> None:
        """Session binding; with ``boundary_reason="compression"`` also the confirmation of a commit (module doc)."""
        self._refresh_config()
        if kwargs.get("boundary_reason") == "compression":
            with self._lock:
                pending, self._pending = self._pending, None
            if pending is not None:
                if pending.session != session_id:
                    log.warning("a compression moved the session %s to %s: the tree does not follow a rotation; keep "
                                "compression.in_place: true", pending.session, session_id)
                else:
                    try:
                        store = self.store()
                        if str(store.db_path) == pending.db_path:
                            store.record_commit(pending.session, pending.op_id, pending.rows)
                        else:
                            pending_store = Store(pending.db_path)
                            try:
                                pending_store.record_commit(pending.session, pending.op_id, pending.rows)
                            finally:
                                pending_store.close()
                    except Exception:
                        log.warning("could not record the commit", exc_info=True)
        self._set_session(session_id)

    def on_session_reset(self) -> None:
        super().on_session_reset()
        self._known = {}
        self._skip = None
        self._ticket = None
        with self._lock:
            self._pending = None

    def _real_user(self, msg) -> bool:
        """Hermes' real user message test, minus our own stub rows (they are ``user`` rows but no human message)."""
        return not message_blocks.is_stub_row(self.session_id, msg) and bool(self.is_real_user_message(msg))

    def clone_for_agent(self) -> "LynxBlocksEngine":
        """A new engine with its own connection; copies only configuration and budget numbers, no context state."""
        clone = LynxBlocksEngine(self.config, self.summariser, self._db_path_override,
                                 self.is_real_user_message, self.llm, self.abstracter)
        clone.context_length = self.context_length
        clone.threshold_tokens = self.threshold_tokens
        return clone

    # ------------------------------------------------------------------ rendering

    def select_context(self, request_messages, *, conversation_messages=None, incoming_message=None,
                       budget_tokens=0):
        """Register new rows as leaves and render the frontier of the session into this request (see
        :func:`message_blocks.build_request`). None (request unchanged) without a session or conversation rows."""
        self._refresh_config()
        self._ticket = None  # a request was built: a pending preflight ticket is stale
        self._last_notice_chars = 0
        if not self.session_id or not conversation_messages:
            return None
        self._fold_in_loop(conversation_messages)
        out = message_blocks.build_request(self.store(), self.session_id, request_messages, conversation_messages,
                                           known=self._known, turn=None, rendered=self._rendered,
                                           id_style=self.config.id_style)
        self._kick_abstracts()
        if out is not None:
            self._last_rendered_size = sum(len(message_blocks.content_text(m.get("content"))) for m in out)
            out = self._append_loop_notice(out, conversation_messages)
        return out

    def _append_loop_notice(self, out, conversation_messages):
        """Tool loop (the request ends with tool results): the cleanup notice as a request-only message after the last tool
        result (ticket 1070). Role ``user``: Hermes puts no ``system`` row in the middle of a conversation (its own notes ride
        a tool result or a user row; ``_drop_thinking_only_and_merge_users`` and the Anthropic adapter fold ``tool`` + ``user``
        into one turn). Never stored, never a block. The
        text of the new tool rows counts as added since the last request (they are registered already).

        The notice is shown again on every request while the fill is above the cleanup line and no ``context_ops`` op was
        applied since the crossing (:func:`notices.standing_notice`; the model ignored notices it saw once, 1060 run). It is
        always the last message and never stored, so the cached prefix is the same on every request; a ``notices`` row is
        written only at a new crossing or step (:func:`notices.check_notice`), which also changes the wording. The size is
        remembered for the usage row, so the fill and overhead figures leave it out. Never raises."""
        if not out or out[-1].get("role") != "tool" or conversation_messages[-1].get("role") != "tool":
            return out
        try:
            new = 0
            for m in reversed(conversation_messages):
                if m.get("role") != "tool":
                    break
                new += len(message_blocks.content_text(m.get("content")))
            text = (notices.check_notice(self.store(), self.session_id, self.config, "tool_loop", extra_chars=new,
                                         registered=True)
                    or notices.standing_notice(self.store(), self.session_id, self.config, extra_chars=new))
        except Exception:
            log.warning("cleanup notice in the tool loop failed", exc_info=True)
            return out
        if not text:
            return out
        self._last_notice_chars = len(text)
        return out + [{"role": "user", "content": text}]

    def _fold_in_loop(self, conversation_messages) -> int:
        """Above the emergency line fold unprotected blocks before this request is built (ticket 1022; see
        :func:`compaction.fold_for_request`). Never raises: a failure leaves the request as it would have been."""
        if not self.config.emergency_in_loop:
            return 0
        line = self.emergency_line()
        if not line:
            return 0
        try:
            window = self.context_length or 0
            summaries = self._emergency_summaries(self.config.emergency_loop_budget)
            made = compaction.fold_for_request(
                self.store(), self.session_id, conversation_messages, config=self.config, is_real_user=self._real_user,
                known=self._known, estimate=hermes_estimate, line_tokens=line, overhead_tokens=self._overhead_tokens(),
                target_tokens=int(window * self.config.emergency_target) if window else 0, summaries=summaries)
            self._record_emergency(summaries)
        except Exception:
            log.warning("emergency fold before the request failed", exc_info=True)
            return 0
        if made:
            log.info("select_context: %d new emergency folds above the line (%d tokens)", made, line)
        return made

    # ------------------------------------------------------------------ SUM through ctx.llm

    def llm_handle(self):
        """The host's ``ctx.llm`` (``agent.plugin_llm.PluginLlm``) or None. The context-engine loader gives ``register(ctx)``
        a collector without ``llm``, so an engine that Hermes loads for ``context.engine`` has none of its own. The general
        plugin system (``plugins.enabled: [lynx_blocks]``) runs ``register(ctx)`` with the real context and registers a
        second engine instance that holds ``ctx.llm``; this one is found with ``hermes_cli.plugins.get_plugin_context_engine()``."""
        if self.llm is not None:
            return self.llm
        try:
            from hermes_cli.plugins import get_plugin_context_engine
            other = get_plugin_context_engine()
        except Exception:
            return None
        return getattr(other, "llm", None) if other is not None and other is not self else None

    def _record_sum_usage(self, session, result, input_chars):
        """Usage row of one SUM call (``source`` ``sum``): input/output tokens of the call, cache numbers, input characters."""
        usage = getattr(result, "usage", None)
        store = self.store()
        store.log_usage(session, store.usage_count(session) + 1, getattr(usage, "input_tokens", 0) or 0,
                        getattr(usage, "cache_read_tokens", 0) or 0, getattr(usage, "cache_write_tokens", 0) or 0,
                        input_chars, window_tokens=None, op_id=store.latest_op_id(session), source="sum")

    def _sum_summariser(self, session):
        """The summariser for SUM: the injected one, else the ``ctx.llm`` call, else None (SUM is then rejected)."""
        if self.summariser is not None:
            return self.summariser
        if self.config.sum_stub:
            return None  # run_context_ops substitutes the stub
        return LlmSummariser(self.llm_handle, model=self.config.sum_model, provider=self.config.sum_provider,
                             timeout=self.config.sum_timeout, max_tokens=self.config.sum_max_tokens,
                             on_usage=lambda result, chars: self._record_sum_usage(session, result, chars))

    # ------------------------------------------------------------------ abstracts of large leaves (ticket 1025)

    def _abstracter(self):
        """The object that writes abstracts: the injected one, the development stub, the ``ctx.llm`` call, or None."""
        if self.abstracter is not None:
            return self.abstracter
        if self.config.sum_stub:
            return abstracts.StubAbstracter()
        if self.llm_handle() is None:
            return None
        c = self.config
        return LlmSummariser(self.llm_handle, model=c.abstract_model, provider=c.abstract_provider,
                             timeout=c.abstract_timeout, max_tokens=c.abstract_max_tokens,
                             max_chars=c.abstract_max_chars)

    def _record_abstract_usage(self, store, session, result, input_chars):
        """Usage row of one abstract call (``source`` ``abstract``), written by the abstract worker's own connection."""
        usage = getattr(result, "usage", None)
        store.log_usage(session, store.usage_count(session) + 1, getattr(usage, "input_tokens", 0) or 0,
                        getattr(usage, "cache_read_tokens", 0) or 0, getattr(usage, "cache_write_tokens", 0) or 0,
                        input_chars, window_tokens=None, op_id=store.latest_op_id(session), source="abstract")

    def _kick_abstracts(self) -> None:
        """Tell the background worker to look for leaves without an abstract. Returns at once; the work (database scan, model
        calls, writes) happens in the worker's threads, never in the request. Never raises."""
        c = self.config
        if not c.abstract_enabled or not self.session_id:
            return
        try:
            abstracter = self._abstracter()
            if abstracter is None:
                return
            path = Path(self.db_path).expanduser() if self.db_path else db_path_from_env()
            worker = abstracts.worker_for(path, lambda: Store(path))
            worker.poke(self.session_id, c.abstract_min_chars, c.abstract_parallel, abstracter, c.abstract_timeout,
                        self._record_abstract_usage)
        except Exception:
            log.warning("could not start the abstract worker", exc_info=True)

    def abstract_worker(self):
        """The background worker of this engine's database (tests wait on it with ``wait_idle``)."""
        path = Path(self.db_path).expanduser() if self.db_path else db_path_from_env()
        return abstracts.worker_for(path, lambda: Store(path))

    def shutdown(self) -> None:
        """Stop the abstract worker of this process cleanly (a write that has begun is finished; see :mod:`abstracts`)."""
        abstracts.stop_all()

    # ------------------------------------------------------------------ emergency summaries (ticket 1024)

    def _emergency_summaries(self, budget, hermes_limit=None):
        """The summary service of one emergency pass: :class:`emergency.Summaries` with the SUM summariser (the injected one, the
        development stub, or the ``ctx.llm`` call), the time ``budget`` in seconds (capped at 80 % of Hermes' own limit for
        ``compress()`` when ``hermes_limit`` is given) and the chunk size (``emergency.chunk_tokens``, at most 40 % of the window).
        Without summaries enabled, a budget, or a model the folds get headline stubs. Usage rows are written by
        :meth:`_record_emergency`."""
        cpt = self.config.chars_per_token
        window = self.context_length or 0
        tokens = self.config.emergency_chunk_tokens
        if window:
            tokens = min(tokens, int(window * 0.4))
        if hermes_limit:
            budget = min(budget, 0.8 * hermes_limit)
        usage = []
        summariser = None
        if self.config.emergency_summaries and budget > 0:
            if self.summariser is not None:
                summariser = self.summariser
            elif self.config.sum_stub:
                summariser = stub_summariser
            elif self.llm_handle() is not None:
                summariser = LlmSummariser(self.llm_handle, model=self.config.sum_model, provider=self.config.sum_provider,
                                           timeout=self.config.sum_timeout, max_tokens=self.config.sum_max_tokens,
                                           on_usage=lambda result, chars: usage.append((result, chars)))
            else:
                log.debug("emergency folds: no ctx.llm available, headline stubs only")
        out = emergency.Summaries(summariser, budget if summariser else 0, tokens * cpt, self.config.emergency_parallel)
        out.usage = usage
        return out

    def _record_emergency(self, summaries):
        """Write the usage rows of the summary calls and log what the pass produced (never raises)."""
        try:
            for result, chars in getattr(summaries, "usage", []):
                self._record_sum_usage(self.session_id, result, chars)
            if any(summaries.stats.values()):
                log.info("emergency folds: %s", summaries.stats)
        except Exception:
            log.warning("could not record the emergency summary usage", exc_info=True)

    # ------------------------------------------------------------------ tool

    def system_prompt_block(self) -> str:
        """Fixed text for the Hermes system prompt (ticket 1080): the same on every request, so the prompt cache holds."""
        return SYSTEM_PROMPT_BLOCK

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        return [tool_schema(self.config.id_style)]

    def handle_tool_call(self, name: str, args: Dict[str, Any], **kwargs) -> str:
        self._refresh_config()
        if name != TOOL_SCHEMA["name"]:
            return json.dumps({"error": "Unknown context engine tool: %s" % name})
        out = run_context_ops(self.store(), self.session_id, args, kwargs.get("messages"), config=self.config,
                              is_real_user_msg=self._real_user, summariser=self._sum_summariser(self.session_id),
                              context_length=self.context_length, known=self._known)
        self._observe()
        return out

    # ------------------------------------------------------------------ usage and compaction (1016/1017)

    def update_from_response(self, usage: Dict[str, Any]) -> None:
        self._refresh_config()
        self._ticket = None
        self.last_prompt_tokens = usage.get("prompt_tokens", 0)
        self.last_completion_tokens = usage.get("completion_tokens", 0)
        self.last_total_tokens = usage.get("total_tokens", 0)
        if not self.session_id or not usage:
            return
        try:
            store = self.store()
            store.log_usage(self.session_id, store.usage_count(self.session_id) + 1, self.last_prompt_tokens,
                            usage.get("cache_read_tokens") or 0, usage.get("cache_write_tokens") or 0,
                            self._last_rendered_size, window_tokens=self.context_length or None,
                            op_id=store.latest_op_id(self.session_id), notice_chars=self._last_notice_chars)
        except Exception:  # logging must never break a turn
            log.warning("could not write the usage row", exc_info=True)
            return
        self._observe()

    def _observe(self) -> None:
        """Re-arm the cleanup notice when the fill is below the line (see :func:`notices.observe`); never raises."""
        if not self.session_id:
            return
        try:
            notices.observe(self.store(), self.session_id, self.config, self.context_length or None)
        except Exception:
            log.warning("could not observe the fill level", exc_info=True)

    def update_model(self, model, context_length, base_url="", api_key="", provider="", api_mode=""):
        """Window and emergency line (``threshold_tokens`` = ``emergency_fraction`` x window, default 0.90). The host's
        ``compression.threshold`` and ``model_thresholds`` do not apply: only an emergency compresses."""
        self._refresh_config()
        self.context_length = context_length
        self.threshold_tokens = int(context_length * self.config.emergency_fraction)

    # ------------------------------------------------------------------ own size

    def _overhead_tokens(self) -> int:
        """System prompt and tool schemas, measured: prompt tokens of the last response minus the frontier it was built from
        (see :func:`notices.overhead_tokens`)."""
        try:
            store = self.store()
            return notices.overhead_tokens(store, self.session_id, store.last_usage(self.session_id),
                                           self.config.chars_per_token)
        except Exception:
            return 0

    def own_tokens(self) -> Optional[int]:
        """Fold-aware size: rendered frontier (characters / 4) plus the measured overhead; None without a session.
        Rows that are not registered yet (appended since the last request) are not in it."""
        self._refresh_config()
        if not self.session_id:
            return None
        chars = self.store().fill_chars(self.session_id)
        return chars // self.config.chars_per_token + self._overhead_tokens()

    def display_usage(self, messages) -> Optional[tuple]:
        """Status bar figure (ticket 1130): ``(tokens, "provider_usage_plus_estimate")`` or None before any response.

        The provider prompt tokens of the *last* response, corrected by the change of the rendered frontier since that
        request (a fold or drop made after it lowers the figure at once), plus an estimate of the rows of ``messages``
        that are not registered yet, as they will be rendered (``[B-x] `` tag included). Raw rows that a fold hides are
        never counted. Display only; never raises (the host falls back to its own figure)."""
        if not self.session_id:
            return None
        try:
            store, cpt = self.store(), self.config.chars_per_token
            usage = store.last_usage(self.session_id)
            if not usage or not usage.get("prompt_tokens"):
                return None
            then = store.fill_chars(self.session_id, usage["op_id"]) if usage.get("op_id") is not None else None
            now = store.fill_chars(self.session_id)
            delta = (now - then) // cpt if then is not None else 0
            known = self._known
            new = 0
            for msg in messages or ():
                uid = message_blocks.message_uid(msg)
                if uid is not None and (uid in known or uid.startswith(message_blocks.STUB_UID_PREFIX) or store.conn.execute(
                        "SELECT 1 FROM blocks WHERE session = ? AND message_uid = ?", (self.session_id, uid)).fetchone()):
                    continue  # registered: its rendering is in the frontier
                new += (len(message_blocks.leaf_text(msg)) + 9) // cpt
            used = int(usage["prompt_tokens"]) - int(usage.get("notice_chars") or 0) // cpt + delta + new
            return max(0, used), "provider_usage_plus_estimate"
        except Exception:
            log.warning("could not compute the display usage", exc_info=True)
            return None

    def emergency_line(self) -> int:
        """Tokens above which the context is in an emergency: ``emergency_fraction`` x window. Computed from the window, not
        read from ``threshold_tokens``: the host lowers that attribute when its (here unused) auxiliary summary model has a
        smaller window (``conversation_compression._lower_threshold_to_aux_context``), which must not move our line."""
        self._refresh_config()
        return int((self.context_length or 0) * self.config.emergency_fraction)

    def should_compress(self, prompt_tokens: Optional[int] = None) -> bool:
        """True only above the emergency line, on our own size; the host's figure (stored rows, unfolded) is ignored."""
        self._refresh_config()
        if not self.emergency_line():
            return False
        try:
            own = self.own_tokens()
        except Exception:
            log.warning("could not measure the context", exc_info=True)
            return False
        return own is not None and own > self.emergency_line()

    def should_compress_info(self, prompt_tokens: Optional[int] = None):
        """``(should_compress, None)``: never a block reason, because a reason makes Hermes warn and skip the preflight
        commit."""
        return self.should_compress(prompt_tokens), None

    # ------------------------------------------------------------------ compaction

    def should_compress_preflight(self, messages: List[Dict[str, Any]]) -> bool:
        """True when the stored rows differ from the frontier (request-only folds exist), so ``compress()`` should write
        them durably. At most once per turn: Hermes asks once at turn start and runs exactly one pass. A difference
        that a commit could not shrink (``_skip``) is not asked for again until it changes."""
        if not self.session_id or not messages:
            return False
        try:
            differs, signature = compaction.pending_difference(self.store(), self.session_id, messages,
                                                               known=self._known, rendered=self._rendered)
        except Exception:
            log.warning("preflight check failed; no commit", exc_info=True)
            return False
        if not differs or self._skip == (self.session_id, signature):
            return False
        self._ticket = (messages, len(messages), message_blocks.message_uid(messages[-1]))
        self._pending_signature = signature
        return True

    def has_content_to_compress(self, messages: List[Dict[str, Any]]) -> bool:
        """False when nothing is pending and every block is protected or already a stub: ``/compress`` says so."""
        if not self.session_id or not messages:
            return False
        try:
            if self.should_compress_preflight(messages):
                self._ticket = None
                return True
            return compaction.foldable(self.store(), self.session_id, messages, config=self.config,
                                       is_real_user=self._real_user, known=self._known, rendered=self._rendered)
        except Exception:
            log.warning("has_content_to_compress failed", exc_info=True)
            return True

    def compress(self, messages: List[Dict[str, Any]], current_tokens: Optional[int] = None,
                 focus_topic: Optional[str] = None, force: bool = False, memory_context: str = "",
                 bypass_cooldown: bool = False) -> List[Dict[str, Any]]:
        """Write the frontier into the stored list and, when called for, run the emergency ladder (see
        :mod:`compaction`). Callers: the turn-start maintenance commit (``should_compress_preflight`` said yes: commit
        only), our own emergency (``should_compress``), gateway hygiene, idle and cache-edge compaction (commit; the ladder
        only above the emergency line), manual ``/compress`` (``force``: fold down to the target), provider-proven overflow
        (``bypass_cooldown``: fold whatever it takes to shrink). Returns the list unchanged when nothing could shrink.
        Never raises: an error leaves the list as it is."""
        self._refresh_config()
        ticket, self._ticket = self._ticket, None
        session = self.session_id
        if not session or not messages:
            return messages
        commit_only = (ticket is not None and not force and not bypass_cooldown and (
            ticket[0] is messages or ticket[1:] == (len(messages), message_blocks.message_uid(messages[-1]))))
        window = self.context_length or 0
        try:
            store = self.store()
            summaries = self._emergency_summaries(self.config.emergency_budget, hermes_time_limit())
            outcome = compaction.compress_rows(
                store, session, messages, config=self.config, is_real_user=self._real_user, known=self._known,
                estimate=hermes_estimate, line_tokens=self.emergency_line(), overhead_tokens=self._overhead_tokens(),
                target_tokens=int(window * self.config.emergency_target) if window else 0,
                must_shrink=bypass_cooldown, to_target=force, summaries=summaries)
            self._record_emergency(summaries)
        except Exception:
            log.exception("compress() failed; the stored list stays as it is")
            return messages
        if outcome.plan is None:
            log.info("compress(): nothing written (%s)", outcome.reason)
            if commit_only:
                self._skip = (session, getattr(self, "_pending_signature", None))
            return messages
        plan = outcome.plan
        with self._lock:
            self._pending = _Pending(session, plan.op_id, len(plan.rows), str(store.db_path))
        log.info("compress(): %s, %d -> %d rows, %d new emergency folds", plan.mode, len(messages), len(plan.rows),
                 plan.new_nodes)
        return plan.rows
