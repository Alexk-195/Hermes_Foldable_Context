# @file_purpose Durable commit and emergency ladder of the lynx_blocks engine: stored rows vs frontier, stub rows with engine uids, folding of the oldest unprotected blocks, size and progress rules
# @keywords compaction emergency sections summaries headline stub keep_task compress_rows pending_difference build_rows emergency ladder group fold stub row stub_uid emergency_compress should_compress_preflight tool pairs progress 5 percent compression_exhausted tree_ops apply_ops protected
"""Durable commit and emergency compaction (ticket 1016; parent 1010 "How the plugin works" 3 and 5).

Pure Python, no Hermes imports (the token estimator is passed in).

**What "stored rows" and "frontier" mean.** Hermes keeps a stored message list (rows with ``message_uid``); the
knowledge tree keeps the frontier, the context the model sees. ``select_context`` renders the frontier into every
request, so folds work at once as request-only changes. A *durable commit* writes the frontier into the stored list:
a leaf that is still visible stays as its original row, an inner node (fold stub, summary) becomes a new ``user`` row
whose ``message_uid`` is ``message_blocks.stub_uid(session, block)`` and whose content is the rendered text of the
node, a folded leaf disappears. Rendering of the committed list is byte-identical to the request-only rendering:
visible leaves keep their request message, stub rows are recognised by their uid and rendered from the node again.

**Pending difference** (:func:`pending_difference`): the commit is needed exactly when the blocks the stored rows
stand for differ from the frontier (restricted to blocks that have a stored row). The newest plain assistant reply is
ignored when the frontier folded it: the host re-inserts that row at every commit (``_ensure_compressed_keeps_last_
assistant_reply``), so it would stay a difference forever.

**Ladder** (:func:`compress_rows`):

1. commit what is pending (request-only folds);
2. only when the context is above the emergency line, or the call is a manual ``/compress`` or a provider-proven
   overflow: fold the oldest unprotected blocks in sections (one per turn, split so that one summary call fits the model)
   into inner nodes (author ``emergency_compress``, through :func:`tree_ops.apply_ops`, so every fold is an ``ops`` row,
   edges and a block file). Ticket 1140: a section becomes a ``fold`` node whose text is the summariser's text
   (:mod:`emergency`, written before and outside any database write); without a text (no summariser, budget used up, call
   failed or timed out, text not shorter than its sources) it becomes a ``fold`` node whose stub lists the headlines of its
   children (:mod:`headlines`), so the ladder always shrinks;
3. protection rules are the ones of ``context_ops`` plus the first real user message (the task; ``emergency.keep_task``), and
   a tool call is never separated from its results;
4. still too big: group-fold the oldest stubs and summaries (a fold of folds, or a headline list).

It stops when the fold-aware size is at the target (``emergency_target`` of the window) and the stored list is at
least ``MIN_SHRINK`` smaller. Hermes' own progress rule (``turn_context.compression_made_progress``, overflow scoring
in ``turn_overflow``) is: fewer rows, or fewer than 95 % of the rough tokens; the ladder aims at 90 % so the rule holds
with margin. Nothing foldable (everything protected) returns None: the list stays as it is.
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

try:
    from . import block_id, emergency
    from .message_blocks import (call_ids, content_text, is_stub_row, leaf_text, message_uid, protected_blocks,
                                 real_user_blocks, register_messages, stub_block, stub_uid)
    from .ops_parser import FoldOp
    from .settings import DEFAULTS
    from .tree_ops import apply_ops
    from .tree_store import span
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import emergency
    from message_blocks import (call_ids, content_text, is_stub_row, leaf_text, message_uid, protected_blocks,
                                real_user_blocks, register_messages, stub_block, stub_uid)
    from ops_parser import FoldOp
    from settings import DEFAULTS
    from tree_ops import apply_ops
    from tree_store import span

log = logging.getLogger("lynx_blocks.compaction")

CHARS_PER_TOKEN = DEFAULTS["chars_per_token"]
MIN_SHRINK = 0.10  # the ladder aims at a stored list this much smaller (Hermes demands more than 5 %)
RUN_LIMIT = 50  # blocks per generated fold
ROUNDS = 4  # planning rounds of the leaf ladder


def default_estimate(messages):
    """Fallback token estimate (the engine passes Hermes' own ``estimate_messages_tokens_rough``)."""
    return sum(len(leaf_text(m)) + 4 for m in messages) // CHARS_PER_TOKEN


@dataclass
class CommitPlan:
    """The stored list a commit would write: ``rows`` and, per row, ``origin`` = index of the input row it is a copy of
    (None for a new stub row); ``op_id`` the frontier version it contains."""

    rows: List[Dict[str, Any]]
    origin: List[Optional[int]]
    op_id: int
    new_nodes: int = 0
    mode: str = ""
    notes: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------------- state

class _State:
    """Stored rows of one list set against the frontier of the session."""

    def __init__(self, store, session, messages, by_uid, nodes):
        self.session, self.messages, self.nodes, self.by_uid = session, messages, nodes, by_uid
        self.frontier = {n.block_id: n for n in nodes}
        self.rows_by_block = {}  # block -> index of its (last) stored row
        self.stored = []  # blocks the stored rows stand for, in row order, each once (its last row)
        order = {}
        self.unstamped_from = len(messages)
        for i, msg in enumerate(messages):
            uid = message_uid(msg)
            if uid is None:
                self.unstamped_from = min(self.unstamped_from, i)
                continue
            bid = stub_block(session, uid) or by_uid.get(uid)
            if bid is not None:
                order[bid] = i
        for bid, i in sorted(order.items(), key=lambda kv: kv[1]):
            self.stored.append(bid)
            self.rows_by_block[bid] = i
        self.anchor = host_anchor_block(messages, order)

    def expected(self):
        """The frontier restricted to what the stored list can hold: inner nodes and leaves that have a row."""
        return [n.block_id for n in self.nodes if n.kind != "leaf" or n.block_id in self.rows_by_block]

    def actual(self):
        """The blocks of the stored rows, without the host-pinned reply when the frontier folded it."""
        return [b for b in self.stored if not (b == self.anchor and b not in self.frontier)]


def host_anchor_block(messages, order):
    """Block of the newest plain assistant reply (text, no tool calls) among the stored rows, or None: the host keeps
    that row live at every commit."""
    index = {i: b for b, i in order.items()}
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if (m.get("role") == "assistant" and not m.get("tool_calls") and i in index
                and content_text(m.get("content")).strip()):
            return index[i]
    return None


def pending_difference(store, session, messages, *, known=None, turn=None, rendered=None):
    """``(differs, signature)``: whether the stored rows differ from the frontier; ``signature`` names the differing
    blocks (the same difference gives the same signature). Registers new rows first, like ``select_context`` does."""
    by_uid = register_messages(store, session, messages, turn, known)
    nodes = (rendered or store.render)(session)
    state = _State(store, session, messages, by_uid, nodes)
    expected, actual = state.expected(), state.actual()
    if expected == actual:
        return False, frozenset()
    return True, frozenset(set(expected) ^ set(actual)) or frozenset({-1})


# ---------------------------------------------------------------------------------------------------- rows

def _copy_row(msg):
    row = dict(msg)
    row.pop("_db_persisted", None)  # Hermes' persistence marker: a committed copy is inserted anew
    return row


def build_rows(state, op_id):
    """The stored list for the current frontier: ``CommitPlan`` (rows, origin). Rows without ``message_uid`` at the end
    of the input pass through unchanged. None when an unstamped row sits between stamped ones."""
    messages = state.messages
    if any(message_uid(m) for m in messages[state.unstamped_from:]):
        return None
    rows, origin = [], []
    for n in state.nodes:
        if n.kind == "leaf":
            i = state.rows_by_block.get(n.block_id)
            if i is not None:
                rows.append(_copy_row(messages[i]))
                origin.append(i)
        else:
            rows.append({"role": "user", "content": n.text, "message_uid": stub_uid(state.session, n.block_id)})
            origin.append(None)
    for i in range(state.unstamped_from, len(messages)):
        rows.append(_copy_row(messages[i]))
        origin.append(i)
    return CommitPlan(rows, origin, op_id)


def tag_tail(plan, messages, tag="_compaction_tail"):
    """Tag the rows at the end of the new list that are the very rows at the end of the old one (Hermes archives their
    originals as superseded duplicates, not as compacted)."""
    j, k = len(plan.rows) - 1, len(messages) - 1
    while j >= 0 and k >= 0 and plan.origin[j] == k:
        plan.rows[j][tag] = True
        j -= 1
        k -= 1


def _tagged_rows(plan, messages, tag="_compaction_tail"):
    """Copies of the plan's rows with the tail tag of :func:`tag_tail` applied (the plan itself is not changed)."""
    rows = list(plan.rows)
    j, k = len(rows) - 1, len(messages) - 1
    while j >= 0 and k >= 0 and plan.origin[j] == k:
        rows[j] = dict(rows[j], **{tag: True})
        j -= 1
        k -= 1
    return rows


def tool_pairs_ok(rows):
    """No tool result without the assistant row that holds its call right before it (results of one call may follow each
    other); no call in the middle that is missing a result. Calls without results at the very end are the running turn."""
    open_ids = None
    for i, m in enumerate(rows):
        role = m.get("role")
        if role == "assistant":
            if open_ids:
                return False  # the previous call never got its results
            open_ids = set(call_ids(m)) or None
        elif role == "tool":
            if not open_ids or m.get("tool_call_id") not in open_ids:
                return False
            open_ids.discard(m.get("tool_call_id"))
        else:
            if open_ids:
                return False
            open_ids = None
    return True


# ---------------------------------------------------------------------------------------------------- emergency folds

def _units(store, state, protected):
    """Foldable units of leaf blocks, oldest first: a tool pair (call and results) is one unit; a unit with a protected
    or stub member is skipped. Each unit is a list of blocks in frontier order."""
    pos = {n.block_id: i for i, n in enumerate(state.nodes)}
    out, seen = [], set()
    for n in state.nodes:
        b = n.block_id
        if n.kind != "leaf" or b in seen or b not in state.rows_by_block:
            continue
        group = sorted((m for m in store.pair_group(b) if m in pos), key=pos.__getitem__)
        seen.update(group)
        if any(m in protected or state.frontier[m].kind != "leaf" or m not in state.rows_by_block for m in group):
            continue
        out.append(group)
    return out


def _runs(units, pos, limit=RUN_LIMIT, breaks=(), size=None, max_chars=None, min_chars=0):
    """Group units into runs of blocks that are neighbours in the frontier (one fold per run, at most ``limit`` blocks). A
    tool pair that is not contiguous in the frontier stands alone. A new run also starts at a unit that begins with a block of
    ``breaks`` (a real user message: one run per turn, small turns are merged until a run has ``min_chars``) and when ``size(unit)`` characters would take the run above
    ``max_chars`` (one summary call must fit the model)."""
    runs, cur, cur_chars = [], [], 0
    for unit in units:
        chars = size(unit) if size else 0
        if pos[unit[-1]] - pos[unit[0]] + 1 != len(unit):
            if cur:
                runs.append(cur)
            runs.append(list(unit))
            cur, cur_chars = [], 0
        elif (cur and pos[unit[0]] == pos[cur[-1]] + 1 and len(cur) + len(unit) <= limit
              and not (unit[0] in breaks and cur_chars >= min_chars)
              and (max_chars is None or cur_chars + chars <= max_chars)):
            cur.extend(unit)
            cur_chars += chars
        else:
            if cur:
                runs.append(cur)
            cur, cur_chars = list(unit), chars
    if cur:
        runs.append(cur)
    return runs


def _apply_fold(store, session, run, text, turn, protected, is_real_user):
    """One generated FLD through ``tree_ops`` (author ``emergency_compress``); returns the OpResult."""
    raw = "FLD %s %s" % (span(run), text)
    op = FoldOp(1, raw, list(run), text)
    [res] = apply_ops(store, session, [op], author="emergency_compress", turn=turn, protected=protected,
                      is_real_user=is_real_user, max_ids=10 ** 6)
    return res


@dataclass
class Outcome:
    plan: Optional[CommitPlan]
    reason: str = ""


def compress_rows(store, session, messages, *, config, is_real_user, known=None, estimate=default_estimate,
                  line_tokens=0, target_tokens=0, overhead_tokens=0, must_shrink=False, to_target=False,
                  summaries=None):
    """Compute the committed stored list (and run the emergency ladder when it is called for); see the module doc.

    ``line_tokens``: emergency line (0 = unknown, never above); ``target_tokens``: where the ladder stops (0 = only the
    stored-list shrink counts); ``overhead_tokens``: system prompt and tool schemas added to the fold-aware size;
    ``must_shrink``: provider proven overflow, shrink whatever it takes; ``to_target``: manual ``/compress``, fold down
    to the target. Without these two the ladder runs only above the line, so a plain commit stays a commit.
    ``summaries``: an :class:`emergency.Summaries` (summariser, time budget, chunk size); without it the folds are headline
    stubs. Returns :class:`Outcome`: ``plan`` None means "leave the list as it is" (reason says why).
    """
    turn = sum(1 for m in messages if is_real_user(m))
    by_uid = register_messages(store, session, messages, turn, known)
    nodes = store.render(session)
    state = _State(store, session, messages, by_uid, nodes)
    in_tokens = estimate([_strip(m) for m in messages])  # without Hermes' persistence markers, like the new rows

    def own_tokens():
        return store.fill_chars(session) // config.chars_per_token + overhead_tokens

    def stored_tokens(plan):
        return estimate(_tagged_rows(plan, messages))  # as Hermes will see them: the tail rows carry the archive tag

    plan = build_rows(state, store.latest_op_id(session))
    if plan is None:
        return Outcome(None, "a row without message_uid sits between rows that have one")
    own = own_tokens()
    ladder = must_shrink or to_target or bool(line_tokens and own > line_tokens)
    new_nodes = 0
    if ladder:
        summaries = summaries or emergency.Summaries()
        protected = _protected(messages, by_uid, is_real_user, config, summaries, store, session)
        for _ in range(ROUNDS):
            out_tokens = stored_tokens(plan)
            own = own_tokens()
            if (not target_tokens or own <= target_tokens) and out_tokens <= in_tokens * (1 - MIN_SHRINK):
                break
            goals = dict(goal_own=max(0, own - target_tokens) if target_tokens else 0,
                         goal_stored=max(0, out_tokens - int(in_tokens * (1 - MIN_SHRINK))), estimate=estimate)
            made = _fold_round(store, session, state, protected, turn, is_real_user, summaries,
                               chars_per_token=config.chars_per_token, leaf=True, **goals)
            if not made:  # no leaf left (or none worth folding): group-fold the stubs
                made = _fold_round(store, session, state, protected, turn, is_real_user, summaries,
                                   chars_per_token=config.chars_per_token, leaf=False, **goals)
            if not made:
                break
            new_nodes += made
            state = _State(store, session, messages, by_uid, store.render(session))
            plan = build_rows(state, store.latest_op_id(session))
            if plan is None:
                return Outcome(None, "a row without message_uid sits between rows that have one")
        plan.new_nodes = new_nodes
    plan.mode = "ladder" if ladder else "commit"
    out_tokens = stored_tokens(plan)
    if plan.rows == [_strip(m) for m in messages] or not (out_tokens < in_tokens):
        return Outcome(None, "no shrink possible (%d -> %d tokens, %d new folds)" % (in_tokens, out_tokens, new_nodes))
    if not tool_pairs_ok(plan.rows):
        log.error("the committed list would split a tool pair; list left unchanged")
        return Outcome(None, "tool pair check failed")
    tag_tail(plan, messages)
    return Outcome(plan, "")


def _strip(m):
    return {k: v for k, v in m.items() if k != "_db_persisted"}


def fold_for_request(store, session, messages, *, config, is_real_user, known=None, estimate=default_estimate,
                     line_tokens=0, target_tokens=0, overhead_tokens=0, summaries=None):
    """Emergency folds without a commit, for the request about to be built (ticket 1022). Returns the number of new inner nodes.

    Above the emergency line (``line_tokens``, own fill-aware size plus ``overhead_tokens``) the oldest unprotected units
    are folded until the size is at ``target_tokens`` (the same units, protection and stubs as the ladder of
    :func:`compress_rows`: all but the last K tool pairs of the running turn, nothing of the newest N real user messages).
    The folds are ``ops`` rows like any other, so ``select_context`` renders them into this very request; the stored rows
    are written later by the normal durable commit. This is what keeps a long tool loop below the line: Hermes' own
    compression passes in a turn are capped (``compression.max_attempts``, 3) and every one of them counts, ours does not.

    ``summaries`` (ticket 1024): as for :func:`compress_rows`; its budget is the time the request may wait for summaries (the
    sections that have none by then get headline stubs, so the request is never held longer).
    """
    if not line_tokens:
        return 0
    turn = sum(1 for m in messages if is_real_user(m))
    by_uid = register_messages(store, session, messages, turn, known)

    def own_tokens():
        return store.fill_chars(session) // config.chars_per_token + overhead_tokens

    if own_tokens() <= line_tokens:
        return 0
    state = _State(store, session, messages, by_uid, store.render(session))
    summaries = summaries or emergency.Summaries()
    protected = _protected(messages, by_uid, is_real_user, config, summaries, store, session)
    made = 0
    for _ in range(ROUNDS):
        own = own_tokens()
        if target_tokens and own <= target_tokens:
            break
        goals = dict(goal_own=max(0, own - target_tokens) if target_tokens else 0, goal_stored=0, estimate=estimate)
        new = _fold_round(store, session, state, protected, turn, is_real_user, summaries,
                          chars_per_token=config.chars_per_token, leaf=True, **goals)
        if not new:  # no leaf left (or none worth folding): group-fold the stubs
            new = _fold_round(store, session, state, protected, turn, is_real_user, summaries,
                              chars_per_token=config.chars_per_token, leaf=False, **goals)
        if not new:
            break
        made += new
        state = _State(store, session, messages, by_uid, store.render(session))
    return made


TASK_REASON = "the first user message (the task) is kept by the emergency folds"


def _protected(messages, by_uid, is_real_user, config, summaries, store=None, session=None):
    """Protection of the emergency folds: the ``context_ops`` rules plus, with ``keep_task`` (default), the first real user
    message of the list (the task; ticket 1024, finding 6 of 1018). Its block becomes ``summaries.task``, the background of
    every summary call. Only the emergency ladder keeps it: the model can still fold or drop it itself."""
    protected = protected_blocks(messages, by_uid, is_real_user, config.keep_users, config.keep_pairs)
    if getattr(config, "emergency_keep_task", True):
        for m in messages:
            uid = message_uid(m)
            if m.get("role") == "user" and uid in by_uid and is_real_user(m):
                protected = dict(protected)
                protected.setdefault(by_uid[uid], TASK_REASON)
                summaries.task = by_uid[uid]
                break
    if store is not None and session is not None:  # ticket 1180: permanent PRT protection
        permanent = store.protected_ids(session)
        if permanent:
            protected = dict(protected) if isinstance(protected, dict) else {b: "protected" for b in protected}
            for b in permanent:
                protected.setdefault(b, "permanently protected (PRT)")
    return protected


def _node_chars(state, pos, unit):
    return sum(len(state.nodes[pos[b]].text) for b in unit)


def _fold_round(store, session, state, protected, turn, is_real_user, summaries, *, goal_own, goal_stored, estimate,
                chars_per_token, leaf):
    """Fold the oldest foldable blocks until the planned savings reach the goals (token estimates); returns the number of
    new inner nodes. ``leaf`` False: group-fold the stubs instead. Sections (one per turn, split to fit one summary call)
    become summaries written by the summariser when ``summaries`` is active, else (or when a call fails) headline stubs."""
    pos = {n.block_id: i for i, n in enumerate(state.nodes)}
    if leaf:
        units = _units(store, state, protected)
        chosen, own_saved, stored_saved = [], 0, 0
        for unit in units:
            if own_saved >= goal_own and stored_saved >= goal_stored and chosen:
                break
            chosen.append(unit)
            own_saved += _node_chars(state, pos, unit) // chars_per_token
            stored_saved += estimate([state.messages[state.rows_by_block[b]] for b in unit])
        real = real_user_blocks(state.messages, state.by_uid, is_real_user)
        runs = _runs(chosen, pos, breaks=real, size=lambda u: _node_chars(state, pos, u), max_chars=summaries.chunk_chars,
                     min_chars=emergency.MIN_SECTION_CHARS)
    else:  # group-fold the stubs: runs of two or more neighbouring inner nodes, oldest first
        inner = [n.block_id for n in state.nodes if n.kind != "leaf"]
        run, runs, chars = [], [], 0
        for b in inner:
            size = len(state.nodes[pos[b]].text)
            if run and pos[b] == pos[run[-1]] + 1 and len(run) < RUN_LIMIT and chars + size <= summaries.chunk_chars:
                run.append(b)
                chars += size
            else:
                if len(run) > 1:
                    runs.append(run)
                run, chars = [b], size
        if len(run) > 1:
            runs.append(run)
    return _fold_runs(store, session, state, pos, runs, protected, turn, is_real_user, summaries, leaf)


def _fold_runs(store, session, state, pos, runs, protected, turn, is_real_user, summaries, leaf):
    """One inner node per run: an LLM-written summary as a FLD through ``apply_ops`` (text from the summariser, run outside any
    database lock), or, without a usable text, a fold with the headline stub. A run whose stub or summary would not be smaller is skipped."""
    sizes = [sum(len(state.nodes[pos[b]].text) for b in run) for run in runs]
    task = summaries.task if summaries.task in pos and summaries.task in state.frontier else None
    background = [state.nodes[pos[task]].text] if task is not None and len(state.nodes[pos[task]].text) <= 4000 else []
    wanted = [i for i, run in enumerate(runs) if sizes[i] >= emergency.MIN_SUMMARY_CHARS and task not in run]
    texts = {}
    if summaries.active() and wanted:
        results = summaries.run([(background, [emergency.summary_input(store, b, state.nodes[pos[b]].text) for b in runs[i]])
                                 for i in wanted])
        texts = {i: t for i, t in zip(wanted, results) if t}
    made = 0
    for i, run in enumerate(runs):
        summary = texts.get(i)
        if summary:
            if leaf:
                extra = emergency.tools_line(store, run)
                if extra:
                    summary = summary + "\n" + extra
            res = _apply_fold_text(store, session, run, summary, turn, protected, is_real_user,
                                   [state.nodes[pos[b]].text for b in run])
            if res is not None and res.status == "applied":
                made += 1
                summaries.stats["summaries"] += 1
                continue
            if res is None:
                log.warning("emergency summary missing or not shorter than its sources; headline stub instead")
            else:
                log.warning("emergency summary rejected (%s); headline stub instead", res.reason)
        stub = (emergency.headline_stub if leaf else emergency.group_headline_stub)(store, run, sizes[i])
        if stub is None or len(stub) + 40 >= sizes[i]:
            continue  # the stub would not be smaller than what it replaces
        res = _apply_fold(store, session, run, stub, turn, protected, is_real_user)
        if res.status == "applied":
            made += 1
            summaries.stats["headline_stubs"] += 1
        else:
            log.warning("emergency fold rejected: %s", res.reason)
    return made


def _apply_fold_text(store, session, run, text, turn, protected, is_real_user, replace_texts):
    """One generated FLD (author ``emergency_compress``) with the already written text; None when the text is missing or not
    shorter than its sources. The fold edges and the folded state carry the ladder output."""
    text = text.strip() if isinstance(text, str) else ""
    if not text or len(text) >= sum(len(t) for t in replace_texts):
        return None
    return _apply_fold(store, session, run, text, turn, protected, is_real_user)


def foldable(store, session, messages, *, config, is_real_user, known=None, rendered=None):
    """True when an emergency ladder could fold at least one unit (``has_content_to_compress``)."""
    by_uid = register_messages(store, session, messages, None, known)
    state = _State(store, session, messages, by_uid, (rendered or store.render)(session))
    protected = _protected(messages, by_uid, is_real_user, config, emergency.Summaries(), store, session)
    if _units(store, state, protected):
        return True
    fold_nodes = [n for n in state.nodes if n.kind != "leaf" and n.block_id not in protected]
    return len(fold_nodes) > 1
