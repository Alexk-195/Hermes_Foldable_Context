# @file_purpose The context_ops tool: schema text, EngineConfig from env, run_context_ops (register rows, protection, parse, apply, report with fill level), stub summariser
# @keywords context_ops_tool TOOL_SCHEMA EngineConfig run_context_ops stub_summariser fill_line protection keep_users keep_pairs cleanup_fraction partial LOD line range LYNX_BLOCKS_PROTECT_USERS LYNX_BLOCKS_SUM_STUB tool result loaded content
"""Tool side of the engine (ticket 1015): pure Python, no Hermes imports.

How LOD content reaches the model exactly once: ``apply_ops(..., loaded_to_frontier=False)`` records the loaded
block (file, ``loaded_from`` edges, ``ops`` row) but does not put it in the frontier. The text of the ``context_ops``
tool result is the report followed by the loaded items; Hermes stores that result as a row, and the next request
registers it as an ordinary leaf block (its call is the assistant leaf before it). So the content is rendered once, as
part of the tool result, and can be folded like any other tool result.

The tool returns plain text, not JSON: loaded content stays readable instead of being JSON-escaped.
"""
import os
from dataclasses import dataclass, field
from typing import Optional

try:
    from . import block_id
    from .message_blocks import protected_blocks, real_user_blocks, register_messages
    from .ops_parser import OpsLimits, parse_ops
    from .settings import DEFAULTS, SettingsLoader
    from .tree_ops import apply_ops
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from message_blocks import protected_blocks, real_user_blocks, register_messages
    from ops_parser import OpsLimits, parse_ops
    from settings import DEFAULTS, SettingsLoader
    from tree_ops import apply_ops

TOOL_NAME = "context_ops"
CHARS_PER_TOKEN = DEFAULTS["chars_per_token"]  # rough estimate used for the fill level

_ID_INTRO = {
    "prefix": "Every message in your context starts with a block ID like [B-7K3Q]. ",
    "suffix": "Every message in your context ends with a line holding its block ID, like \u27e6B-7K3Q\u27e7. ",
    "tools_only": "Tool results, user messages, stubs and summaries start with a block ID like [B-7K3Q]; your own messages "
                  "carry none: a tool call and its result are one unit (use the result's ID), any other message of yours "
                  "lies inside a range between the IDs around it. ",
}
_ID_OUTRO = {
    "prefix": "The [B-x] prefix is added by the system: never write block IDs at the start of your own replies.",
    "suffix": "The \u27e6B-x\u27e7 line is added by the system: never write block IDs in your own replies.",
    "tools_only": "The [B-x] prefix is added by the system: never write block IDs at the start of your own replies.",
}


def tool_description(style="prefix"):
    """The tool description for the block-ID rendering ``style`` (ticket 1023; only the two ID sentences differ)."""
    style = style if style in _ID_INTRO else "prefix"
    return (
        "Edit your own context. " + _ID_INTRO[style] +
        "One op per line in `ops`:\n"
        "FLD <ids> <stub>  fold blocks into one short stub you write (lossless; the stub lists its sources)\n"
        "LOD <ids> [replace=<ids>]  load back what a stub or summary stands for (arrives in this tool result); only the room before the cleanup line "
        "limits it. Part of a big block: B-x:<from>-<to> or B-x:<from>- (lines, 1-based); lines already in your context are skipped; "
        "replace=<ids> drops the old copy (call and result). To see folded content again use LOD, do not re-read the file\n"
        "DRP <ids> [<text>]  drop what is no longer needed; nothing of it stays in the context, but it stays loadable by ID and findable with SRC. "
        "To keep only a result: write it first (your reply or a FLD stub), then DRP the rest. The text is an optional reason. "
        "FLD keeps a stub; DRP does not.\n"
        "PRT <ids> [<text>]  protect blocks permanently (no undo; use sparingly). A block tagged [B-x PRT] is permanently protected: it stays and cannot be folded or dropped\n"
        "SRC [s=here] [since=7d] [until=YYYY-MM-DD] <words>  search blocks incl. folded/dropped; time: <when>=YYYY-MM-DD, today, yesterday or <n>h/d/w; a fold carries the fold time; load LOD\n"
        "<ids>: B-a, lists B-a,B-b, ranges B-a..B-d (all blocks between, in context order). "
        "A FLD stub has at most 500 characters; shorter stubs are preferred. "
        "A tool call and its result are always handled together. Protection: system prompt; current/previous N real users "
        "(fold in later turns); last K tool pairs (after more calls/next turn); active context_ops call. "
        "Ops run at once; the result lists applied and rejected ops with reasons and the fill level. "
        + _ID_OUTRO[style])


TOOL_DESCRIPTION = tool_description("prefix")


def tool_schema(style="prefix"):
    """The ``context_ops`` tool schema for the block-ID rendering ``style``."""
    return dict(TOOL_SCHEMA, description=tool_description(style))


TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": TOOL_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {"ops": {"type": "string", "description": "Ops, one per line, e.g. `FLD B-7K3Q..B-2N8P parsed foo.py`"}},
        "required": ["ops"],
    },
}


@dataclass
class EngineConfig:
    """Runtime settings; ``from_env`` applies defaults, the machine config file, then ``LYNX_BLOCKS_*`` overrides.

    * ``keep_users`` (N, default 2): real user messages protected before the current one (``LYNX_BLOCKS_PROTECT_USERS``);
    * ``keep_pairs`` (K, default 3): newest tool pairs of the running turn that are protected (``LYNX_BLOCKS_PROTECT_PAIRS``);
    * ``cleanup_fraction``: LOD (the only LOD limit; whole block or lines ``B-x:<from>-<to>``) may not take the fill above this share of the context window (0 = no such limit;
      ``LYNX_BLOCKS_CLEANUP_FRACTION``, default 0.50; the cleanup notice of ticket 1017 uses the same line);
    * ``emergency_fraction``: the emergency line, share of the window above which ``should_compress`` is True and
      ``update_model`` sets ``threshold_tokens`` (``LYNX_BLOCKS_EMERGENCY_FRACTION``, default 0.90);
    * ``emergency_target``: share of the window the emergency ladder of ``compress()`` folds down to
      (``LYNX_BLOCKS_EMERGENCY_TARGET``, default 0.50);
    * ``notice_step`` (``LYNX_BLOCKS_NOTICE_STEP``, default 0.10): above the cleanup line the notice is repeated after every
      further ``notice_step`` x window of fill, once per step, worded more urgently each time (0 = no repeats);
    * ``emergency_in_loop`` (``LYNX_BLOCKS_EMERGENCY_IN_LOOP``, default true): ``select_context`` itself runs the emergency
      fold before a request is built when the fill is above the emergency line, so a long tool loop is held down without
      Hermes' per-turn compression attempts (ticket 1022);
    * ``emergency_*`` (ticket 1024, file section ``emergency``): ``summaries`` (emergency folds are written by the summariser model;
      false = headline stubs), ``time_budget`` / ``loop_budget`` seconds for the summary calls of ``compress()`` / of a fold inside
      a tool loop, ``chunk_tokens`` largest input of one call, ``parallel`` calls at once, ``keep_task`` (the first real user
      message is not folded by the emergency ladder);
    * ``abstract_*`` (ticket 1025, file section ``abstract``): ``enabled`` (background abstracts of large leaves), ``min_chars``
      (leaves above this size get one), ``model`` / ``provider``, ``timeout`` seconds, ``max_tokens``, ``parallel`` calls at once;
    * ``search_*`` (ticket 1110, file section ``search``): ``max_hits`` (``LYNX_BLOCKS_SEARCH_MAX_HITS``, default 10) hits of one
      ``SRC`` and ``summary_chars`` (``LYNX_BLOCKS_SEARCH_SUMMARY_CHARS``, default 300) characters of the summary of a hit;
    * ``id_style`` (``LYNX_BLOCKS_ID_STYLE``, default ``tools_only``; ticket 1023): where the block ID is rendered, ``prefix`` (start of
      every message), ``suffix`` (line ``\u27e6B-x\u27e7`` after every message) or ``tools_only`` (no ID on assistant messages);
    * ``sum_stub``: use the built-in :func:`stub_summariser` instead of the model call (``LYNX_BLOCKS_SUM_STUB=1``; development; the emergency ladder and abstracts use it too);
    * ``chars_per_token`` (``LYNX_BLOCKS_CHARS_PER_TOKEN``, default 4): characters per token of the own fill estimate
      (fill level, notices, ``context_ops`` report; the emergency ladder of ``compress()`` keeps its own 4);
    * ``sum_model`` / ``sum_provider`` (``LYNX_BLOCKS_SUM_MODEL`` / ``_PROVIDER``): model of the summariser call (emergency folds), default the main
      model (an override needs ``plugins.entries.lynx_blocks.llm.allow_model_override: true`` in ``config.yaml``);
      ``sum_timeout`` seconds (``LYNX_BLOCKS_SUM_TIMEOUT``, default 120) and ``sum_max_tokens`` (``LYNX_BLOCKS_SUM_MAX_TOKENS``, 8000).
    """

    keep_users: int = DEFAULTS["protect_users"]
    keep_pairs: int = DEFAULTS["protect_pairs"]
    cleanup_fraction: float = DEFAULTS["cleanup_fraction"]
    emergency_fraction: float = DEFAULTS["emergency_fraction"]
    emergency_target: float = DEFAULTS["emergency_target"]
    notice_step: float = DEFAULTS["notice_step"]
    emergency_in_loop: bool = DEFAULTS["emergency_in_loop"]
    sum_stub: bool = DEFAULTS["sum"]["stub"]
    chars_per_token: int = DEFAULTS["chars_per_token"]
    id_style: str = DEFAULTS["id_style"]
    sum_model: str = DEFAULTS["sum"]["model"]
    sum_provider: str = DEFAULTS["sum"]["provider"]
    sum_timeout: float = DEFAULTS["sum"]["timeout"]
    sum_max_tokens: int = DEFAULTS["sum"]["max_tokens"]
    emergency_summaries: bool = DEFAULTS["emergency"]["summaries"]
    emergency_budget: float = DEFAULTS["emergency"]["time_budget"]
    emergency_loop_budget: float = DEFAULTS["emergency"]["loop_budget"]
    emergency_chunk_tokens: int = DEFAULTS["emergency"]["chunk_tokens"]
    emergency_parallel: int = DEFAULTS["emergency"]["parallel"]
    emergency_keep_task: bool = DEFAULTS["emergency"]["keep_task"]
    abstract_enabled: bool = DEFAULTS["abstract"]["enabled"]
    abstract_min_chars: int = DEFAULTS["abstract"]["min_chars"]
    abstract_model: str = DEFAULTS["abstract"]["model"]
    abstract_provider: str = DEFAULTS["abstract"]["provider"]
    abstract_timeout: float = DEFAULTS["abstract"]["timeout"]
    abstract_max_tokens: int = DEFAULTS["abstract"]["max_tokens"]
    abstract_parallel: int = DEFAULTS["abstract"]["parallel"]
    abstract_max_chars: int = DEFAULTS["abstract"]["max_chars"]
    search_max_hits: int = DEFAULTS["search"]["max_hits"]
    search_summary_chars: int = DEFAULTS["search"]["summary_chars"]
    db: Optional[str] = None
    limits: OpsLimits = field(default_factory=OpsLimits)
    _settings_loader: Optional[SettingsLoader] = field(default=None, repr=False, compare=False)

    @classmethod
    def from_env(cls):
        config = cls(_settings_loader=SettingsLoader())
        config.refresh()
        return config

    def refresh(self):
        """Reload validated file settings and environment overrides when this config came from ``from_env``."""
        if self._settings_loader is None:
            return False
        values = self._settings_loader.load()
        self.keep_users = values["protect_users"]
        self.keep_pairs = values["protect_pairs"]
        self.cleanup_fraction = values["cleanup_fraction"]
        self.emergency_fraction = values["emergency_fraction"]
        self.emergency_target = values["emergency_target"]
        self.notice_step = values["notice_step"]
        self.emergency_in_loop = values["emergency_in_loop"]
        self.sum_stub = values["sum"]["stub"]
        self.chars_per_token = values["chars_per_token"]
        self.id_style = values["id_style"]
        self.sum_model = values["sum"]["model"]
        self.sum_provider = values["sum"]["provider"]
        self.sum_timeout = values["sum"]["timeout"]
        self.sum_max_tokens = values["sum"]["max_tokens"]
        self.emergency_summaries = values["emergency"]["summaries"]
        self.emergency_budget = values["emergency"]["time_budget"]
        self.emergency_loop_budget = values["emergency"]["loop_budget"]
        self.emergency_chunk_tokens = values["emergency"]["chunk_tokens"]
        self.emergency_parallel = values["emergency"]["parallel"]
        self.emergency_keep_task = values["emergency"]["keep_task"]
        self.abstract_enabled = values["abstract"]["enabled"]
        self.abstract_min_chars = values["abstract"]["min_chars"]
        self.abstract_model = values["abstract"]["model"]
        self.abstract_provider = values["abstract"]["provider"]
        self.abstract_timeout = values["abstract"]["timeout"]
        self.abstract_max_tokens = values["abstract"]["max_tokens"]
        self.abstract_parallel = values["abstract"]["parallel"]
        self.abstract_max_chars = values["abstract"]["max_chars"]
        self.search_max_hits = values["search"]["max_hits"]
        self.search_summary_chars = values["search"]["summary_chars"]
        self.db = values["db"]
        self.limits = OpsLimits(**values["ops"])
        return True


def stub_summariser(context_texts, replace_texts, focus):
    """Placeholder summariser (ladder/abstracts stand-in): the first 60 characters of every replaced block."""
    parts = []
    for text in replace_texts:
        flat = " ".join(text.split())
        parts.append(flat[:60] + ("..." if len(flat) > 60 else ""))
    return "Summary (stub, no LLM): " + " | ".join(parts)


def fill_line(chars, context_length, chars_per_token=CHARS_PER_TOKEN):
    """``fill: N characters (about T tokens, P% of the window)``; the share only when the window is known."""
    tokens = chars // chars_per_token
    text = "fill: %d characters (about %d tokens" % (chars, tokens)
    if context_length:
        text += ", %d%% of the %d-token window" % (round(100.0 * tokens / context_length), context_length)
    return text + "; conversation blocks only, system prompt and tool schemas not counted)"


def _room_chars(config, context_length, fill):
    """Characters LOD may still add before the cleanup line; None when no line applies."""
    if not context_length or not config.cleanup_fraction:
        return None
    return max(0, int(config.cleanup_fraction * context_length * config.chars_per_token) - fill)


def run_context_ops(store, session, args, messages, *, config, is_real_user_msg, context_length=0,
                    known=None):
    """Execute one ``context_ops`` call and return the tool result text.

    ``messages``: the live conversation (rows with ``message_uid``); they are registered first, so the call
    sees the whole current context, and protection is computed from them. Result text: a summary line, one line per
    op (applied / rejected with reason), the fill level after the ops, then the loaded content (if any).
    """
    if not session:
        return "context_ops error: no session is bound to the context engine"
    if not isinstance(args, dict) or not isinstance(args.get("ops"), str):
        return "context_ops error: argument `ops` must be a string with one op per line"
    if not isinstance(messages, list):
        return "context_ops error: the live message list is not available, nothing was changed"
    ops = parse_ops(args["ops"], config.limits)
    if not ops:
        return "context_ops: no ops given\n" + fill_line(store.fill_chars(session), context_length, config.chars_per_token)
    turn = sum(1 for m in messages if is_real_user_msg(m))
    by_uid = register_messages(store, session, messages, turn, known)
    protected = protected_blocks(messages, by_uid, is_real_user_msg, config.keep_users, config.keep_pairs)
    real_users = real_user_blocks(messages, by_uid, is_real_user_msg)
    before = store.fill_chars(session)
    results = apply_ops(store, session, ops, author="main_llm", turn=turn, protected=protected,
                        is_real_user=real_users, max_ids=config.limits.max_ids,
                        room_chars=_room_chars(config, context_length, before),
                        loaded_to_frontier=False, complete_pairs=config.id_style == "tools_only",
                        chars_per_token=config.chars_per_token, search_max_hits=config.search_max_hits,
                        search_summary_chars=config.search_summary_chars)
    applied = sum(1 for r in results if r.status == "applied")
    lines = ["context_ops: %d applied, %d rejected" % (applied, len(results) - applied)]
    loaded = []
    for r in results:
        line = "line %d %s %s" % (r.line_no, r.code, r.status)
        if r.new_block is not None and r.code in ("FLD", "LOD"):
            line += " (new block %s)" % block_id.encode(r.new_block)
        extra = [part for part in (r.loaded_text, r.reason) if part]
        if extra:
            line += ": " + "; ".join(extra)
        lines.append(line)
        if r.content:
            loaded.append(r.content)
    text = "\n\n".join(loaded)
    lines.append(fill_line(store.fill_chars(session) + len(text), context_length, config.chars_per_token))
    if text:
        lines += ["", text]
    return "\n".join(lines)
