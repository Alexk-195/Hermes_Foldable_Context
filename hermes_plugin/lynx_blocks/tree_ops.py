# @file_purpose Semantics of the context_ops ops on the knowledge tree: apply_ops runs FLD LOD DRP SRC in one transaction with per-op validation and results
# @keywords tree_ops apply_ops OpResult format_results resolve_items FLD LOD DRP SRC protected is_real_user room_chars LineRange line range partial LOD replace tool pair frontier order range resolution authorised_by loaded_from loaded_chars loaded size token estimate
"""Apply parsed ``context_ops`` ops (see :mod:`ops_parser`) to the knowledge tree (ticket 1014, ticket 1010
"Operations", "Protected").

One call of :func:`apply_ops` is one database transaction; every op gets its own result (``applied`` or
``rejected`` with a reason) and its own ``ops`` row. A rejected op changes nothing and does not stop the others.
Numbers for new nodes are reserved before the transaction; a number of a rejected op is marked ``unused``. Ops run in
order on a working frontier, so later ops of the same call see the effect of earlier ones.

Rules, in the order they are checked:

* a range ``B-a..B-d`` is resolved in frontier order: every context node from a to d inclusive; both ends must
  be in the context and d must not come before a; the limit ``max_ids`` applies to the resolved blocks;
* ``unknown ID`` (well formed, not in the database; numbers without a finished block count as unknown) versus
  ``not in the current context`` (exists, but folded, summarized or dropped);
* FLD and DRP act only on context nodes that are not protected and whose tool pair is complete in the
  op; FLD/DRP are all-or-nothing per op, LOD validates each reference on its own;
* LOD (ticket 1020): the only limit is the room before the cleanup line; items may be line ranges ``B-x:<from>-<to>``
  (stored on the ``loaded_from`` edge, shown in the item header); lines that an earlier LOD result still carries in the
  context are not loaded again; ``replace=<ids>`` drops old copies in the same op (DRP rules);
* PRT (ticket 1180) permanently protects frontier blocks (table ``protections``, never deleted); those blocks are rejected by
  FLD, DRP and LOD ``replace=`` like the transient protections. It writes no frontier snapshot;
* SRC (ticket 1110) searches the stored blocks (:mod:`search`); it only reads: no frontier snapshot, no block state, but an
  ``ops`` row (query in ``raw``, number of hits in ``reason``). The index backfill of older blocks runs before the transaction;
* DRP drops any unprotected block and leaves no trace of it in the context: its result only names the dropped IDs (no
  headlines; ticket 1110 removed the hidden-facts note of ticket 1024). Ticket 1220 removed ``u=``; old drops keep their
  ``authorised_by`` edge. A dropped block stays loadable by its ID.

The caller passes the protection inputs (``protected``: set of block numbers; ``is_real_user``: callable or set).

Split (ticket 1260): the hint/line-error methods and the LOD methods of ``_Call`` live in :mod:`tree_ops_parts` (mixins), the
shared helpers (``_Reject``, ``_name`` and others) in :mod:`tree_ops_base`. All old names are still importable from here.
"""
from dataclasses import dataclass
from typing import List, Optional

try:
    from . import block_id, headlines, search
    from .ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, ListOp, LoadOp, ProtectOp, SrcOp, rule_tag
    from .tree_ops_base import _loaded_info, _name, _names, _Reject, _short_text, _subtract, _union  # noqa: F401 (old names)
    from .tree_ops_parts import HintMixin, LoadMixin
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import headlines
    import search
    from ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, ListOp, LoadOp, ProtectOp, SrcOp, rule_tag
    from tree_ops_base import _loaded_info, _name, _names, _Reject, _short_text, _subtract, _union  # noqa: F401 (old names)
    from tree_ops_parts import HintMixin, LoadMixin


@dataclass
class OpResult:
    """Result of one op. ``reason`` explains a rejection; for an applied LOD it lists skipped references.
    ``new_block`` is the new node (FLD/LOD), ``content`` the text LOD loaded."""

    line_no: int
    raw: str
    code: str
    status: str  # "applied" | "rejected"
    reason: str = ""
    op_id: Optional[int] = None
    new_block: Optional[int] = None
    content: Optional[str] = None
    fill_before: int = 0
    fill_after: int = 0
    loaded_chars: Optional[dict] = None  # applied LOD: per source block and total (also in ops.parsed)
    loaded_text: str = ""  # applied LOD: short size phrase for the result line
    resolved: str = ""  # ticket 1250: what the ranges of the line hit, ``B-a..B-d = 14 blocks (B-a, ... B-d)``; also for rejected lines


STUB_WARN_FOLDED = 20000  # ticket 1250: FLD warns when the stub is under 1 percent of the folded size and that size is above this
PERMANENT_REASON = "permanently protected (PRT); it cannot be folded or dropped"


RANGE_LIST_LIMIT = 12  # a resolved range is listed in full up to this many blocks, above it the first 3 and last 3


_RULE_MARKS = (  # reason text of message_blocks.protected_blocks / PERMANENT_REASON -> rule (ticket 1250; a test covers every reason)
    ("system prompt", "system"), ("real user message", "user"), ("tool pairs", "recent"),
    ("in progress", "running"), ("(PRT)", "PRT"))


def rule_of(reason):
    """The rule (key of ``ops_parser.RULES``) behind a protection reason text, or None for an unknown reason."""
    for mark, rule in _RULE_MARKS:
        if mark in reason:
            return rule
    return None


def format_results(results):
    """One line per op: ``line N CODE applied`` / ``line N CODE rejected: reason``; the blocks a range hit come first
    (ticket 1250), an applied LOD also states the loaded size."""
    lines = []
    for r in results:
        extra = [part for part in (r.resolved, r.loaded_text, r.reason) if part]
        lines.append("line %d %s %s%s" % (r.line_no, r.code, r.status, ": " + "; ".join(extra) if extra else ""))
    return "\n".join(lines)


class _Call(HintMixin, LoadMixin):
    """State of one apply_ops call: the working frontier and the limits."""

    def __init__(self, store, tx, session, frontier, protected, is_real_user, max_ids,
                 room_chars, pool, loaded_to_frontier=True, complete_pairs=False,
                 chars_per_token=4, now=None):
        self.store, self.tx, self.session = store, tx, session
        self.now = now
        self.chars_per_token = chars_per_token
        self.last_loaded = None  # set by an applied LOD: {"parsed": ..., "text": ...}
        self.pool = pool  # kind -> reserved block numbers not yet used
        self.frontier = frontier
        self.protected_reasons = dict(protected) if isinstance(protected, dict) \
            else {block: "protected" for block in protected}
        for block in store.protected_ids(session):  # ticket 1180: permanent PRT protection joins the transient rules
            self.protected_reasons.setdefault(block, PERMANENT_REASON)
        self.protected = frozenset(self.protected_reasons)
        self.is_real_user = is_real_user if callable(is_real_user) or is_real_user is None \
            else frozenset(is_real_user).__contains__
        self.max_ids = max_ids
        self.room_chars = room_chars
        self.loaded_total = 0  # characters loaded by earlier LOD ops of this call
        self.call_loads = []  # (source, first line, last line, loaded block) of earlier LOD ops of this call
        self._tool_leaves = None
        self.loaded_to_frontier = loaded_to_frontier
        self.complete_pairs = complete_pairs
        self.search_cfg = {"max_hits": 10, "summary_chars": 300}  # set by apply_ops
        self.list_rows = DEFAULT_LIMITS.list_rows  # set by apply_ops
        self.ranges = []  # ticket 1250: (label, blocks) of every range resolved by the current op
        self.src_pending = 0

    def take(self, kind):
        """A reserved block number for a new node (reserved before the transaction, one per FLD/LOD op)."""
        return self.pool[kind].pop(0)

    # ---------------------------------------------------------------- shared checks

    def resolved_text(self):
        """Ticket 1250: what the ranges of the current op hit, ``B-a..B-d = 14 blocks (B-a, B-c, ... B-d)``; ``""`` without ranges.
        Above ``RANGE_LIST_LIMIT`` blocks only the first 3 and last 3 are named."""
        parts = []
        for label, blocks in self.ranges:
            names = [_name(b) for b in blocks]
            shown = ", ".join(names) if len(names) <= RANGE_LIST_LIMIT else "%s, ... %s" % (", ".join(names[:3]), ", ".join(names[-3:]))
            parts.append("%s = %d block%s (%s)" % (label, len(names), "" if len(names) == 1 else "s", shown))
        return "; ".join(parts)

    def resolve(self, items, on_frontier, what, skipped=None, cap=True):
        """Resolve ID items (ints and IdRange) to block numbers. Ranges are resolved in frontier order.

        ``on_frontier``: plain IDs must be in the context too (FLD/DRP) or only exist (LOD).
        Returns numbers in context order (``on_frontier``) or in written order. A bad item raises _Reject, or,
        when a ``skipped`` list is given (LOD), is appended to it and the other items still count.
        """
        pos = {b: i for i, b in enumerate(self.frontier)}
        errors, out, seen = [], [], set()

        def add(b):
            if b not in seen:
                seen.add(b)
                out.append(b)

        for it in items:
            if isinstance(it, block_id.IdRange):
                ends = [(_name(e), pos.get(e)) for e in (it.start, it.end)]
                bad = [n + self.near_text(e) for (n, p), e in zip(ends, (it.start, it.end)) if p is None]
                if bad:
                    errors.append("range %s: %s not in the current context (both ends must be)"
                                  % (block_id.format_item(it), " and ".join(bad)))
                elif ends[1][1] < ends[0][1]:
                    errors.append("range %s: %s comes before %s in the context"
                                  % (block_id.format_item(it), _name(it.end), _name(it.start)))
                else:
                    span = self.frontier[ends[0][1]:ends[1][1] + 1]
                    self.ranges.append((block_id.format_item(it), span))
                    for b in span:
                        add(b)
            else:
                if self.store.info(it) is None:
                    errors.append("%s: unknown ID%s" % (_name(it), self.near_text(it) if on_frontier else ""))
                elif on_frontier and it not in pos:
                    errors.append("%s: %s%s" % (_name(it), self.not_in_context(it), self.near_text(it)))
                else:
                    add(it)
        if errors and skipped is None:
            raise _Reject("; ".join(errors), "context")
        if errors:
            skipped.extend(errors)
        if cap and len(out) > self.max_ids:
            raise _Reject("%s resolves to %d blocks, limit %d" % (what, len(out), self.max_ids), "limit")
        if on_frontier:
            out.sort(key=pos.__getitem__)
        return out

    def check_removable(self, ids, what):
        """Protection and tool pairs for blocks that leave the context (``ids`` are all in the context). Returns the blocks
        to remove: ``ids``, plus (with ``complete_pairs``, ticket 1023) the other members of their tool pairs that are in the
        context, in context order; otherwise a missing pair member is a rejection."""
        if self.complete_pairs:
            on, chosen = set(self.frontier), set(ids)
            extra = {m for b in ids for m in self.store.pair_group(b) if m in on} - chosen
            if extra:
                pos = {b: i for i, b in enumerate(self.frontier)}
                ids = sorted(chosen | extra, key=pos.__getitem__)
        grouped = {}
        for block in ids:
            reason = self.protected_reasons.get(block)
            if reason:
                grouped.setdefault(reason, []).append(block)
        if grouped:
            raise _Reject("\n".join("%s: %s%s" % (_names(blocks), reason, rule_tag(rule_of(reason)) if rule_of(reason) else "")
                                    for reason, blocks in grouped.items()))
        chosen, on = set(ids), set(self.frontier)
        for b in ids:
            missing = sorted(m for m in self.store.pair_group(b) if m in on and m not in chosen)
            if missing:
                raise _Reject("%s: tool call and result must be handled together, %s missing in %s"
                              % (_name(b), _names(missing), what), "pair")
        return list(ids)

    def replace_in_frontier(self, removed, new_block):
        """New frontier: ``new_block`` at the place of the first removed node, the others gone (``None``: all gone)."""
        gone = set(removed)
        out = []
        for b in self.frontier:
            if b in gone:
                if new_block is not None and b == removed[0]:
                    out.append(new_block)
            else:
                out.append(b)
        self.frontier = out

    def readable(self, bid):
        """Block can be shown: it exists; returns an error text or None. Every existing block is readable, dropped or not
        (decision on ticket 1110; since ticket 1220 there is no ``u=`` distinction; SRC output is unchanged)."""
        if self.store.info(bid) is None:
            return "unknown ID"
        return None

    # ---------------------------------------------------------------- ops

    def search(self, op, op_id):
        """SRC: read only; the hits are the op's ``content`` (they reach the model in the tool result)."""
        try:
            text, reason = search.run_search(self.store, self.session, op, self.frontier, pending=self.src_pending,
                                             max_hits=self.search_cfg["max_hits"],
                                             summary_chars=self.search_cfg["summary_chars"],
                                             now=self.now)
        except search.SearchError as exc:
            raise _Reject(str(exc)) from None
        return None, text, reason

    def fold(self, op, op_id):
        try:
            ids = self.check_removable(self.resolve(op.ids, True, "FLD"), "FLD")
        except _Reject as exc:
            raise _Reject(str(exc) + self.hint(op.ids, "folded", lambda e: "FLD %s %s" % (e, _short_text(op.text)))) from None
        new = self.tx.new_block(self.take("fold"), op.text, op_id)
        for i, b in enumerate(ids):
            self.tx.add_edge(new, b, "fold", i, op_id)
            self.tx.set_state(b, "folded", new, op_id)
        self.replace_in_frontier(ids, new)
        folded = sum(self.store.info(b)["size"] for b in ids)
        warning = ""
        if folded > STUB_WARN_FOLDED and len(op.text) * 100 < folded:  # ticket 1250: a warning only, never a rejection
            warning = "stub is %d chars for %d chars folded; LOD %s brings the detail back" % (len(op.text), folded, _name(new))
        return new, None, warning

    def protect(self, op, op_id):
        """PRT (ticket 1180): permanent, non-destructive protection of frontier blocks; all-or-nothing per line."""
        ids = self.resolve(op.ids, True, "PRT")
        have = self.store.protected_ids(self.session)
        new = [b for b in ids if b not in have]
        for b in new:
            self.tx.add_protection(self.session, b, op_id)
            self.protected_reasons[b] = PERMANENT_REASON
        self.protected = frozenset(self.protected_reasons)
        already = [b for b in ids if b in have]
        parts = []
        if new:
            parts.append("protected permanently %s" % _names(new))
        if already:
            parts.append("already protected %s" % _names(already))
        return None, None, "; ".join(parts)

    def drop(self, op, op_id):
        try:
            ids = self.check_removable(self.resolve(op.ids, True, "DRP"), "DRP")
        except _Reject as exc:
            raise _Reject(str(exc) + self.hint(op.ids, "dropped", lambda e: "DRP %s%s" % (
                e, "" if not op.reason else " " + op.reason))) from None
        for b in ids:
            self.tx.set_state(b, "dropped", None, op_id)
        self.replace_in_frontier(ids, None)
        names = _names(ids)
        return None, None, "dropped %s (loadable by ID, findable with SRC)" % (names if len(ids) <= 12 else "%d blocks" % len(ids))

    def list_blocks(self, op, op_id):
        """LST (ticket 1250): read only. Without IDs the whole context in context order; with IDs exactly those blocks (a range
        as FLD resolves it, in context order). Blocks that are not in the context are listed too, marked, after the ones
        that are; unknown IDs are skipped with a note. At most ``list_rows`` rows."""
        skipped = []
        if op.ids:
            pos = {b: i for i, b in enumerate(self.frontier)}
            found = self.resolve(op.ids, False, "LST", skipped, cap=False)
            found = sorted((b for b in found if b in pos), key=pos.__getitem__) + [b for b in found if b not in pos]
        else:
            found = list(self.frontier)
        shown = found[:self.list_rows]
        rows = []
        for b in shown:
            reason = self.protected_reasons.get(b)
            flag = ""
            if reason:
                rule = rule_of(reason)
                flag = "PRT" if reason == PERMANENT_REASON else "protected: %s" % (rule or "protected")
            note = "" if b in self.frontier else self.not_in_context(b)
            rows.append(search.block_row(self.store, b, flag, note))
        head = "LST: %d block%s in context order" % (len(found), "" if len(found) == 1 else "s")
        if len(found) > len(shown):
            head = "LST: %d of %d blocks in context order" % (len(shown), len(found))
        text = "\n".join([head] + rows)
        if len(found) > len(shown):
            text += "\n... %d more not shown (row cap %d); narrow it with a range, e.g. LST %s..%s" % (
                len(found) - len(shown), self.list_rows, _name(found[len(shown)]), _name(found[-1]))
        reason = ("listed %d of %d blocks" % (len(shown), len(found))) if len(found) > len(shown) else "listed %d" % len(found)
        if skipped:
            reason += "; skipped: " + "; ".join(skipped)
        return None, text, reason

    # ---------------------------------------------------------------- LOD

def _parsed(op):
    """JSON-able form of a parsed op (IDs as ``B-x`` text); FLD/LOD free text stays only in ``ops.raw``; a DRP ``reason=`` is also kept as ``user_reason``."""
    d = {"code": op.code}
    for key in ("ids", "r", "c"):  # r also for LOD replace=
        if hasattr(op, key):
            d[key] = [block_id.format_item(i) for i in getattr(op, key)]
    if getattr(op, "u", None) is not None:
        d["u"] = _name(op.u)
    if getattr(op, "reason", None):  # DRP reason= (ticket 1190); distinct from ops.reason, the machine result detail
        d["user_reason"] = op.reason
    if isinstance(op, SrcOp):
        d["here"] = op.here  # the query stays in ops.raw
    return d


def apply_ops(store, session, ops, *, author="main_llm", turn=None, protected=(), is_real_user=None,
              max_ids=DEFAULT_LIMITS.max_ids,
              room_chars=None, loaded_to_frontier=True, complete_pairs=False, chars_per_token=4,
              search_max_hits=10, search_summary_chars=300, index_budget=3.0, now=None, list_rows=DEFAULT_LIMITS.list_rows):
    """Apply parsed ops (output of ``ops_parser.parse_ops``, :class:`LineError` entries included) in order, in one
    transaction; returns one :class:`OpResult` per entry. Every entry is logged in ``ops``.

    ``protected``: block numbers that must not be folded, summarized or dropped. ``is_real_user``: callable
    ``block number -> bool`` (or a set) telling real user messages from injected ones. ``max_ids``:
    limit on blocks after range resolution.
    ``room_chars``: room left before the cleanup line, the only LOD limit (None = no limit; ticket 1020 removed the per-call
    limit); sizes are rendered characters. ``now``: epoch seconds anchoring the SRC ``now:`` line and the display of resolved bounds; the SRC bounds themselves are
    resolved by the parser (``parse_ops(..., now=...)``). Tests inject both with the same fixed clock.
    ``loaded_to_frontier``: a LOD result block is appended to the frontier (default); with
    False it is only recorded (file, ``loaded_from`` edges, ``OpResult.content``) and the caller delivers the text itself
    (ticket 1015: the ``context_ops`` tool result row carries the content and is the leaf). ``complete_pairs`` (ticket 1023, id style
    ``tools_only``: the call has no ID the model sees): a tool call and its result are removed together when only one is named. ``chars_per_token``:
    estimate for the token count in the size an applied LOD reports (ticket 1032). ``search_max_hits`` / ``search_summary_chars``:
    limits of a SRC result (ticket 1110); ``index_budget``: seconds a SRC call may spend indexing older blocks first. An exception (storage problem)
    rolls the whole call back.
    """
    results = []
    kinds = {"FLD": "fold", "LOD": "loaded"}
    wanted = [kinds[o.code] for o in ops if not isinstance(o, LineError) and o.code in kinds]
    # step a: fix the numbers for good before anything is written (see tree_store docstring)
    numbers = [n for n, _ in store.reserve(session, [(k, None, None, None) for k in wanted])] if wanted else []
    pool = {k: [n for n, w in zip(numbers, wanted) if w == k] for k in kinds.values()}
    src_pending = 0
    if any(isinstance(o, SrcOp) for o in ops):  # before the transaction: no write lock while old blocks are indexed
        store.index_pending(index_budget)
        src_pending = store.unindexed_count()
    with store.transaction(numbers) as tx:
        call = _Call(store, tx, session, store.frontier(session), protected, is_real_user,
                     max_ids, room_chars, pool, loaded_to_frontier, complete_pairs,
                     chars_per_token, now=now)
        call.search_cfg = {"max_hits": search_max_hits, "summary_chars": search_summary_chars}
        call.src_pending = src_pending
        call.list_rows = list_rows
        fill = store._fill(call.frontier)
        for op in ops:
            op_id = tx.next_op_id()
            before = fill
            if isinstance(op, LineError):
                res = OpResult(op.line_no, op.raw, "ERR", "rejected", call.line_error(op))
                parsed = None
            else:
                parsed = _parsed(op)
                res = OpResult(op.line_no, op.raw, op.code, "applied")
                call.last_loaded = None
                call.ranges = []
                handler = {"FLD": call.fold, "LOD": call.load, "DRP": call.drop,
                           "PRT": call.protect, "SRC": call.search, "LST": call.list_blocks}[op.code]
                try:
                    res.new_block, res.content, res.reason = handler(op, op_id)
                    if call.last_loaded is not None:
                        res.loaded_chars = call.last_loaded["parsed"]
                        res.loaded_text = call.last_loaded["text"]
                        parsed["loaded_chars"] = res.loaded_chars
                    if op.code not in ("SRC", "PRT", "LST"):  # SRC, LST and PRT leave the frontier alone: no new snapshot
                        tx.set_frontier(session, op_id, call.frontier)
                        fill = store._fill(call.frontier)
                except _Reject as exc:
                    res.status, res.reason = "rejected", str(exc)
                res.resolved = call.resolved_text()
            res.op_id, res.fill_before, res.fill_after = op_id, before, fill
            tx.add_op(op_id, session, turn, res.code, op.raw, parsed, author, res.status, res.reason, before, fill)
            results.append(res)
        for n in (n for left in pool.values() for n in left):  # reserved but not used (rejected ops)
            tx.set_state(n, "unused", None, None)
    return results
