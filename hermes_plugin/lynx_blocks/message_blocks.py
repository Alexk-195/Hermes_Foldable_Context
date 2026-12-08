# @file_purpose Hermes message rows to knowledge-tree leaves and back: leaf registration by message_uid, request rendering of the frontier, protection sets
# @keywords message_blocks leaves_from_messages register_messages build_request render_leaf prefix_content heal_tool_pairs protected_blocks message_uid pair_uid tool_call_id anthropic_content_blocks replay data request_messages conversation_messages
"""Bridge between Hermes message dicts and the knowledge tree (ticket 1015; parent 1010 "How the plugin works" 1, 7).

Pure Python, no Hermes imports: the Hermes helpers that need Hermes (real user message test) are passed in.

Rendering (:func:`build_request`) is a pure function of the database state and its input:

* ``api_messages`` is the request Hermes assembled: ``[system, prefill..., one row per conversation row]``;
  ``conversation_messages`` are the persisted rows (with ``message_uid``). The request rows are matched to the
  conversation rows from the end (the head is kept as it is).
* every conversation row with a ``message_uid`` is registered as a leaf (idempotent); the frontier of the session
  is then rendered in its order. A visible leaf keeps its request message (so injected context, replay data of
  rows that stay visible and cache bytes stay as Hermes built them) with ``[B-x] `` in front of its text. A
  stub, summary or loaded block is a new ``user`` message with its rendered text; folded rows are not rendered at
  all, so their provider replay data (``anthropic_content_blocks``, Codex items, reasoning) disappears with them.
* rows without ``message_uid`` (not yet persisted) may only be a suffix of the conversation; they are passed
  through unchanged after the frontier and get their ID at the next request.
* the result keeps Hermes' role structure: the head (system, prefill) first, a tool result always right after
  the assistant row that holds its call; a tool result whose call is not in the context (can only come from a
  broken tree) becomes a plain ``user`` message instead of an orphan.
"""
import hashlib
import json
import logging
import re

try:
    from . import block_id
    from .tree_store import Leaf
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from tree_store import Leaf

log = logging.getLogger("lynx_blocks.message_blocks")

_TEXT_PART_TYPES = (None, "text", "input_text", "output_text")


def _get(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def message_uid(msg):
    """The row's ``message_uid`` if it is a non-empty string, else None."""
    uid = msg.get("message_uid")
    return uid if isinstance(uid, str) and uid else None


STUB_UID_PREFIX = "b10cb10c"  # 8 hex digits; then 8 digits of the session hash, then the block number as 16 digits


def _session_tag(session):
    return hashlib.sha1(str(session).encode("utf-8")).hexdigest()[:8]


def stub_uid(session, bid):
    """The ``message_uid`` of the stored row that stands for the inner node ``bid`` of ``session`` (ticket 1016:
    the host keeps engine-set uids through a commit, so the row can be recognised later). 32 hex digits: marker,
    session hash, block number. The session is part of it, so the stub rows of a branch copy (another session)
    are not mistaken for this session's inner nodes."""
    return "%s%s%016x" % (STUB_UID_PREFIX, _session_tag(session), bid)


def stub_block(session, uid):
    """The inner node a stub row's ``message_uid`` names in ``session``, or None for any other uid."""
    if (session and isinstance(uid, str) and len(uid) == 32 and uid.startswith(STUB_UID_PREFIX)
            and uid[8:16] == _session_tag(session)):
        try:
            return int(uid[16:], 16)
        except ValueError:
            return None
    return None


def is_stub_row(session, msg):
    """True for a stored row the engine wrote for an inner node (fold stub, summary) of ``session``."""
    return isinstance(msg, dict) and stub_block(session, message_uid(msg)) is not None


_ECHO = re.compile(r"\s*\[(B-[0-9A-Za-z]+)\][ \t]*\n?")


def strip_echo(text):
    """Remove echoed block IDs (``[B-7K3Q] ``) from the start of an assistant text (ticket 1017: models copy the prefix
    they see on every message). Only IDs with a valid check character at the very start are removed, so ordinary text
    that merely looks like a tag stays. The stored Hermes row is never changed; leaf text and rendering both strip."""
    if not isinstance(text, str):
        return text
    while True:
        m = _ECHO.match(text)
        if not m:
            return text
        try:
            block_id.decode(m.group(1))
        except Exception:
            return text
        text = text[m.end():]


def _strip_echo_content(content):
    """``strip_echo`` on a message ``content``: a string, or the first text part of a part list."""
    if isinstance(content, str):
        return strip_echo(content)
    if isinstance(content, list):
        for i, part in enumerate(content):
            if isinstance(part, dict) and part.get("type") in _TEXT_PART_TYPES and isinstance(part.get("text"), str):
                if i == 0:
                    return [dict(part, text=strip_echo(part["text"]))] + list(content[1:])
                break
            if isinstance(part, str):
                if i == 0:
                    return [strip_echo(part)] + list(content[1:])
                break
    return content


def content_text(content):
    """Text of a message ``content`` (string, list of parts or None); non-text parts become ``[type]``."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") if part.get("type") in _TEXT_PART_TYPES else None
                parts.append(text if isinstance(text, str) else "[%s]" % (part.get("type") or "part"))
        return "\n".join(parts)
    return str(content)


def call_ids(msg):
    """Provider ids of the tool calls of an assistant message."""
    return [i for i in (_get(tc, "id") for tc in msg.get("tool_calls") or ()) if isinstance(i, str) and i]


def call_text(tc):
    """One tool call as text: ``[tool call name] arguments``."""
    fn = _get(tc, "function")
    name, args = _get(fn, "name"), _get(fn, "arguments")
    if not isinstance(args, str):
        args = json.dumps(args, sort_keys=True, ensure_ascii=False)
    return "[tool call %s] %s" % (name, args)


def leaf_text(msg):
    """The block content of a row: its text, plus its tool calls for an assistant row."""
    text = content_text(msg.get("content"))
    if msg.get("role") == "assistant":
        text = strip_echo(text)
    parts = [text]
    parts += [call_text(tc) for tc in msg.get("tool_calls") or ()]
    return "\n".join(p for p in parts if p)


def leaves_from_messages(messages, session=None):
    """``[(index, Leaf)]`` for every row with a ``message_uid`` (stub rows of inner nodes of ``session`` excluded). A tool result names the assistant row that holds
    its call (nearest preceding call with that ``tool_call_id``) as ``pair_uid``."""
    out, last_call = [], {}
    for i, msg in enumerate(messages):
        uid = message_uid(msg)
        if is_stub_row(session, msg):  # an inner node of this session, not a leaf
            continue
        role = msg.get("role")
        pair = last_call.get(msg.get("tool_call_id")) if role == "tool" else None
        if role == "assistant" and uid:
            for cid in call_ids(msg):
                last_call[cid] = uid
        if uid:
            out.append((i, Leaf(str(role), leaf_text(msg), uid, pair)))
    return out


def register_messages(store, session, messages, turn=None, known=None):
    """Register the rows of ``messages`` as leaves (new ones are appended to the frontier, in order).

    ``known``: optional dict ``message_uid -> block`` the caller keeps as a cache of what is registered already
    (registrations are never undone, so it can only be too small). Returns ``{message_uid: block number}``.
    """
    known = {} if known is None else known
    wanted = [(i, leaf) for i, leaf in leaves_from_messages(messages, session)]
    todo = [leaf for _, leaf in wanted if leaf.message_uid not in known]
    if todo:
        for leaf, bid in zip(todo, store.register_leaves(session, todo, turn)):
            known[leaf.message_uid] = bid
    return {leaf.message_uid: known[leaf.message_uid] for _, leaf in wanted}


# ---------------------------------------------------------------------------------------------------- rendering

def prefix_content(content, prefix):
    """``content`` with ``prefix`` in front of its text: ``"[B-x] text"``; a part list gets a leading text part."""
    if isinstance(content, str):
        return "%s %s" % (prefix, content) if content else prefix
    if isinstance(content, list):
        return [{"type": "text", "text": prefix}] + list(content)
    return prefix


def _prefix_anthropic_blocks(blocks, prefix):
    """Ordered Anthropic blocks (replayed instead of ``content``) with the ID in front of the first text block;
    without a text block a new one goes after the leading thinking blocks (they must stay first)."""
    out = [dict(b) if isinstance(b, dict) else b for b in blocks]
    for b in out:
        if isinstance(b, dict) and b.get("type") == "text":
            b["text"] = "%s %s" % (prefix, b["text"]) if b.get("text") else prefix
            return out
    at = 0
    while at < len(out) and isinstance(out[at], dict) and out[at].get("type") in ("thinking", "redacted_thinking"):
        at += 1
    out.insert(at, {"type": "text", "text": prefix})
    return out


def _strip_echo_blocks(blocks):
    """Anthropic blocks with the echo removed from the first text block."""
    out = [dict(b) if isinstance(b, dict) else b for b in blocks]
    for b in out:
        if isinstance(b, dict) and b.get("type") == "text":
            b["text"] = strip_echo(b.get("text"))
            break
    return out


def render_leaf(api_msg, bid):
    """The request message of a visible leaf: ``api_msg`` with the block ID in front of its text."""
    prefix = "[%s]" % block_id.encode(bid)
    msg = dict(api_msg)
    assistant = msg.get("role") == "assistant"
    msg["content"] = prefix_content(_strip_echo_content(msg.get("content")) if assistant else msg.get("content"), prefix)
    blocks = msg.get("anthropic_content_blocks")
    if assistant and isinstance(blocks, list) and blocks:
        msg["anthropic_content_blocks"] = _prefix_anthropic_blocks(_strip_echo_blocks(blocks), prefix)
    return msg


def render_node(node):
    """A frontier node that has no request row: stub, summary, loaded block, or a leaf whose row is not in the
    conversation any more. Always plain text; roles ``user`` (inner nodes, tool results) or the leaf's own."""
    role = node.role if node.kind == "leaf" and node.role in ("user", "assistant") else "user"
    return {"role": role, "content": node.text}


def heal_tool_pairs(messages):
    """A tool result must follow the assistant row that holds its call: any other tool result becomes ``user``."""
    out, open_ids = [], None
    for msg in messages:
        role = msg.get("role")
        if role == "assistant":
            open_ids = set(call_ids(msg)) or None
        elif role == "tool":
            if not (open_ids and msg.get("tool_call_id") in open_ids):
                log.warning("tool result without its call in the rendered context; sent as user text")
                msg = {"role": "user", "content": content_text(msg.get("content"))}
        else:
            open_ids = None
        out.append(msg)
    return out


def _aligned(api_messages, conv_messages):
    """Offset of the conversation rows inside the request, or None when they do not line up."""
    offset = len(api_messages) - len(conv_messages)
    if offset < 0:
        return None
    for i, conv in enumerate(conv_messages):
        api = api_messages[offset + i]
        if (api.get("role") != conv.get("role") or api.get("tool_call_id") != conv.get("tool_call_id")
                or call_ids(api) != call_ids(conv)):
            return None
    return offset


def build_request(store, session, api_messages, conv_messages, *, known=None, turn=None, rendered=None):
    """Register new rows and render the frontier into a request message list; None means "leave the request alone"
    (fail open: no alignment, a missing uid in the middle, or the newest user row is not in the context).

    ``rendered``: optional callable ``session -> [Rendered]`` (the engine's cache); default ``store.render``.
    """
    if not conv_messages:
        return None
    offset = _aligned(api_messages, conv_messages)
    if offset is None:
        log.warning("request rows do not line up with the conversation rows; request left unchanged")
        return None
    uids = [message_uid(m) for m in conv_messages]
    first_unstamped = next((i for i, u in enumerate(uids) if u is None), len(uids))
    if any(u is not None for u in uids[first_unstamped:]):
        log.warning("a conversation row without message_uid is followed by one with; request left unchanged")
        return None
    stamped = conv_messages[:first_unstamped]
    by_uid = register_messages(store, session, stamped, turn, known)
    leaf_rows = [i for i in range(first_unstamped) if uids[i] in by_uid]  # stub rows are not leaves
    api_by_block = {by_uid[uids[i]]: api_messages[offset + i] for i in leaf_rows}
    nodes = (rendered or store.render)(session)
    users = [i for i in leaf_rows if conv_messages[i].get("role") == "user"]
    if users and by_uid[uids[users[-1]]] not in {n.block_id for n in nodes}:
        # the newest user message is protected, so it can only be missing when the tree does not belong to this session
        log.warning("newest user row is not in the context frontier (session mismatch?); request left unchanged")
        return None
    out = []
    for node in nodes:
        api_msg = api_by_block.get(node.block_id)
        out.append(render_leaf(api_msg, node.block_id) if api_msg is not None and node.kind == "leaf"
                   else render_node(node))
    out.extend(api_messages[offset + first_unstamped:])  # rows not persisted yet, unchanged
    return list(api_messages[:offset]) + heal_tool_pairs(out)


# ---------------------------------------------------------------------------------------------------- protection

def protected_blocks(conv_messages, by_uid, is_real_user_msg, keep_users=2, keep_pairs=3):
    """Map protected block numbers to their rule and next step (ticket 1021).

    * the current user message (newest real user row) and the ``keep_users`` real user rows before it;
    * the last ``keep_pairs`` tool pairs (assistant row with calls and its results) after the current user message;
      a call that is the newest row (the ``context_ops`` call being executed) is protected on top, not counted.
    * a system row, if one is present in the input, is never changed.
    ``by_uid``: ``{message_uid: block}`` of the registered rows; ``is_real_user_msg``: Hermes' real-user test.
    """
    prot = {}

    def add(i, reason):
        uid = message_uid(conv_messages[i])
        if uid in by_uid:
            prot[by_uid[uid]] = reason

    for i, msg in enumerate(conv_messages):
        if msg.get("role") == "system":
            add(i, "the system prompt is never changed")
    real = [i for i, m in enumerate(conv_messages) if m.get("role") == "user" and is_real_user_msg(m)]
    for i in real[-(keep_users + 1):] if keep_users >= 0 else []:
        if keep_users:
            reason = "protected as the current or one of the last %d real user messages; fold it later" % keep_users
        else:
            reason = "protected as the current real user message; fold it later"
        add(i, reason)
    start = real[-1] if real else -1
    pairs = [i for i in range(start + 1, len(conv_messages))
             if conv_messages[i].get("role") == "assistant" and conv_messages[i].get("tool_calls")]
    if pairs and pairs[-1] == len(conv_messages) - 1:  # the call being executed right now: always protected, not counted
        current = pairs.pop()
        calls = conv_messages[current].get("tool_calls") or ()
        is_context_ops = any(_get(_get(call, "function"), "name") == "context_ops" for call in calls)
        reason = ("the context_ops call in progress cannot be changed" if is_context_ops
                  else "the tool call in progress cannot be changed")
        add(current, reason)
    for i in pairs[-keep_pairs:] if keep_pairs > 0 else []:
        reason = "protected as one of the last %d tool pairs of the running turn; " \
                 "fold them after more tool calls or in a later turn" % keep_pairs
        add(i, reason)
        j = i + 1
        while j < len(conv_messages) and conv_messages[j].get("role") == "tool":
            add(j, reason)
            j += 1
    return prot


def real_user_blocks(conv_messages, by_uid, is_real_user_msg):
    """Set of block numbers of real user rows (for ``DRP B-x u=B-y``)."""
    return {by_uid[message_uid(m)] for m in conv_messages if message_uid(m) in by_uid and is_real_user_msg(m)}
