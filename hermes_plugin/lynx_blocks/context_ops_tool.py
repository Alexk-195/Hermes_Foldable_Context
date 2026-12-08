# @file_purpose The context_ops tool: schema text, EngineConfig from env, run_context_ops (register rows, protection, parse, apply, report with fill level), stub summariser
# @keywords context_ops_tool TOOL_SCHEMA EngineConfig run_context_ops stub_summariser fill_line protection keep_users keep_pairs cleanup_fraction max_load_chars LYNX_BLOCKS_PROTECT_USERS LYNX_BLOCKS_SUM_STUB tool result loaded content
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
    from .ops_parser import DEFAULT_LIMITS, OpsLimits, parse_ops
    from .tree_ops import DEFAULT_MAX_LOAD_CHARS, apply_ops
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from message_blocks import protected_blocks, real_user_blocks, register_messages
    from ops_parser import DEFAULT_LIMITS, OpsLimits, parse_ops
    from tree_ops import DEFAULT_MAX_LOAD_CHARS, apply_ops

TOOL_NAME = "context_ops"
CHARS_PER_TOKEN = 4  # rough estimate used for the fill level

TOOL_DESCRIPTION = (
    "Edit your own context. Every message in your context starts with a block ID like [B-7K3Q]. "
    "One op per line in `ops`:\n"
    "FLD <ids> <stub>  fold blocks into one short stub you write (lossless; the stub lists its sources)\n"
    "LOD <ids>  load back what a stub or summary stands for (arrives in this tool result)\n"
    "DRP <ids>  drop a stub or summary; an original block only as DRP <ids> u=<user block that asked to forget it>\n"
    "SUM [c=<ids>] r=<ids> [focus]  a summary replaces the r blocks (c = read-only background)\n"
    "<ids>: B-a, lists B-a,B-b, ranges B-a..B-d (all blocks between, in context order). "
    "A tool call and its result are always handled together. Protected, cannot be changed: "
    "the system prompt, the current and the last user messages, the newest tool calls. "
    "Ops run at once; the result lists applied and rejected ops with reasons and the fill level."
)

TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": TOOL_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {"ops": {"type": "string", "description": "Ops, one per line, e.g. `FLD B-7K3Q..B-2N8P parsed foo.py`"}},
        "required": ["ops"],
    },
}


def _env_int(name, default):
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_float(name, default):
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


@dataclass
class EngineConfig:
    """Configuration of the engine; ``from_env`` reads ``LYNX_BLOCKS_*`` (the plugin is created without arguments).

    * ``keep_users`` (N, default 2): real user messages protected before the current one (``LYNX_BLOCKS_PROTECT_USERS``);
    * ``keep_pairs`` (K, default 3): newest tool pairs of the running turn that are protected (``LYNX_BLOCKS_PROTECT_PAIRS``);
    * ``max_load_chars``: LOD limit per call in rendered characters (``LYNX_BLOCKS_MAX_LOAD_CHARS``);
    * ``cleanup_fraction``: LOD may not take the fill above this share of the context window (0 = no such limit;
      ``LYNX_BLOCKS_CLEANUP_FRACTION``, default 0.65; the cleanup notice of ticket 1017 will use the same line);
    * ``emergency_fraction``: the emergency line, share of the window above which ``should_compress`` is True and
      ``update_model`` sets ``threshold_tokens`` (``LYNX_BLOCKS_EMERGENCY_FRACTION``, default 0.90);
    * ``emergency_target``: share of the window the emergency ladder of ``compress()`` folds down to
      (``LYNX_BLOCKS_EMERGENCY_TARGET``, default 0.50);
    * ``sum_stub``: use the built-in :func:`stub_summariser` until ticket 1017 connects the real one (``LYNX_BLOCKS_SUM_STUB=1``).
    """

    keep_users: int = 2
    keep_pairs: int = 3
    max_load_chars: int = DEFAULT_MAX_LOAD_CHARS
    cleanup_fraction: float = 0.65
    emergency_fraction: float = 0.90
    emergency_target: float = 0.50
    sum_stub: bool = False
    limits: OpsLimits = field(default_factory=lambda: DEFAULT_LIMITS)

    @classmethod
    def from_env(cls):
        return cls(keep_users=_env_int("LYNX_BLOCKS_PROTECT_USERS", 2), keep_pairs=_env_int("LYNX_BLOCKS_PROTECT_PAIRS", 3),
                   max_load_chars=_env_int("LYNX_BLOCKS_MAX_LOAD_CHARS", DEFAULT_MAX_LOAD_CHARS),
                   cleanup_fraction=_env_float("LYNX_BLOCKS_CLEANUP_FRACTION", 0.65),
                   emergency_fraction=_env_float("LYNX_BLOCKS_EMERGENCY_FRACTION", 0.90),
                   emergency_target=_env_float("LYNX_BLOCKS_EMERGENCY_TARGET", 0.50),
                   sum_stub=os.environ.get("LYNX_BLOCKS_SUM_STUB", "") not in ("", "0"))


def stub_summariser(context_texts, replace_texts, focus):
    """Placeholder for the SUM call (ticket 1017 replaces it): the first 60 characters of every replaced block."""
    parts = []
    for text in replace_texts:
        flat = " ".join(text.split())
        parts.append(flat[:60] + ("..." if len(flat) > 60 else ""))
    return "Summary (stub, no LLM): " + " | ".join(parts)


def fill_line(chars, context_length):
    """``fill: N characters (about T tokens, P% of the window)``; the share only when the window is known."""
    tokens = chars // CHARS_PER_TOKEN
    text = "fill: %d characters (about %d tokens" % (chars, tokens)
    if context_length:
        text += ", %d%% of the %d-token window" % (round(100.0 * tokens / context_length), context_length)
    return text + "; conversation blocks only, system prompt and tool schemas not counted)"


def _room_chars(config, context_length, fill):
    """Characters LOD may still add before the cleanup line; None when no line applies."""
    if not context_length or not config.cleanup_fraction:
        return None
    return max(0, int(config.cleanup_fraction * context_length * CHARS_PER_TOKEN) - fill)


def run_context_ops(store, session, args, messages, *, config, is_real_user_msg, summariser=None, context_length=0,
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
        return "context_ops: no ops given\n" + fill_line(store.fill_chars(session), context_length)
    turn = sum(1 for m in messages if is_real_user_msg(m))
    by_uid = register_messages(store, session, messages, turn, known)
    protected = protected_blocks(messages, by_uid, is_real_user_msg, config.keep_users, config.keep_pairs)
    real_users = real_user_blocks(messages, by_uid, is_real_user_msg)
    if summariser is None and config.sum_stub:
        summariser = stub_summariser
    before = store.fill_chars(session)
    results = apply_ops(store, session, ops, author="main_llm", turn=turn, protected=protected,
                        is_real_user=real_users, summariser=summariser, max_ids=config.limits.max_ids,
                        max_load_chars=config.max_load_chars, room_chars=_room_chars(config, context_length, before),
                        loaded_to_frontier=False)
    applied = sum(1 for r in results if r.status == "applied")
    lines = ["context_ops: %d applied, %d rejected" % (applied, len(results) - applied)]
    loaded = []
    for r in results:
        line = "line %d %s %s" % (r.line_no, r.code, r.status)
        if r.new_block is not None and r.code in ("FLD", "SUM"):
            line += " (new block %s)" % block_id.encode(r.new_block)
        if r.reason:
            line += ": " + r.reason
        lines.append(line)
        if r.content:
            loaded.append(r.content)
    text = "\n\n".join(loaded)
    lines.append(fill_line(store.fill_chars(session) + len(text), context_length))
    if text:
        lines += ["", text]
    return "\n".join(lines)
