# @file_purpose Semantics of the context_ops ops on the knowledge tree: apply_ops runs FLD LOD DRP SUM in one transaction with per-op validation and results
# @keywords tree_ops apply_ops OpResult format_results resolve_items FLD LOD DRP SUM summariser protected is_real_user max_load_chars room_chars tool pair frontier order range resolution authorised_by loaded_from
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
* FLD, SUM ``r=``, DRP act only on context nodes that are not protected and whose tool pair is complete in the
  op; FLD/SUM/DRP are all-or-nothing per op, LOD validates each reference on its own;
* DRP drops any unprotected block; optional ``u=`` records a real user's request and prevents later loading.

The caller passes the protection inputs (``protected``: set of block numbers; ``is_real_user``: callable or set)
and the injected ``summariser(context_texts, replace_texts, focus) -> str``.

The summariser is a slow LLM call and must never run while the write lock of the machine-wide database is held.
So before the transaction each SUM op is resolved and validated read only against the frontier at the start of
the call and, if valid, the summariser is called (an invalid SUM does not trigger a call). Inside the transaction
the op uses that text only if its ``r``/``c`` blocks resolve to the same blocks as before; if an earlier op of the
same call changed them it is rejected ("send SUM in a separate call"). Texts of SUM ops that end up rejected are
simply discarded.
"""
from dataclasses import dataclass
from typing import List, Optional

try:
    from . import block_id
    from .ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, LoadOp, SumOp
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, LoadOp, SumOp

DEFAULT_MAX_LOAD_CHARS = 20000


@dataclass
class OpResult:
    """Result of one op. ``reason`` explains a rejection; for an applied LOD it lists skipped references.
    ``new_block`` is the new node (FLD/SUM/LOD), ``content`` the text LOD loaded."""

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


class _Reject(Exception):
    """An op is invalid; the message is the reason."""


def _name(bid):
    return block_id.encode(bid)


def _names(ids):
    return ", ".join(_name(i) for i in ids)


def format_results(results):
    """One line per op: ``line N CODE applied`` / ``line N CODE rejected: reason``."""
    return "\n".join("line %d %s %s%s" % (r.line_no, r.code, r.status, ": " + r.reason if r.reason else "")
                     for r in results)


class _Call:
    """State of one apply_ops call: the working frontier and the limits."""

    def __init__(self, store, tx, session, frontier, protected, is_real_user, summariser, max_ids, max_load_chars,
                 room_chars, pool, presums=None, loaded_to_frontier=True):
        self.store, self.tx, self.session = store, tx, session
        self.presums = presums or {}  # id(SumOp) -> result of presummarize
        self.pool = pool  # kind -> reserved block numbers not yet used
        self.frontier = frontier
        self.protected = frozenset(protected)
        self.protected_reasons = (protected if isinstance(protected, dict)
                                  else {block: "protected" for block in protected})
        self.is_real_user = is_real_user if callable(is_real_user) or is_real_user is None \
            else frozenset(is_real_user).__contains__
        self.summariser = summariser
        self.max_ids = max_ids
        self.max_load_chars = max_load_chars
        self.room_chars = room_chars
        self.loaded_total = 0  # characters loaded by earlier LOD ops of this call
        self.loaded_to_frontier = loaded_to_frontier

    def take(self, kind):
        """A reserved block number for a new node (reserved before the transaction, one per FLD/SUM/LOD op)."""
        return self.pool[kind].pop(0)

    # ---------------------------------------------------------------- shared checks

    def resolve(self, items, on_frontier, what, skipped=None):
        """Resolve ID items (ints and IdRange) to block numbers. Ranges are resolved in frontier order.

        ``on_frontier``: plain IDs must be in the context too (FLD/SUM r/DRP) or only exist (LOD, SUM c).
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
                bad = [n for n, p in ends if p is None]
                if bad:
                    errors.append("range %s: %s not in the current context (both ends must be)"
                                  % (block_id.format_item(it), " and ".join(bad)))
                elif ends[1][1] < ends[0][1]:
                    errors.append("range %s: %s comes before %s in the context"
                                  % (block_id.format_item(it), _name(it.end), _name(it.start)))
                else:
                    for b in self.frontier[ends[0][1]:ends[1][1] + 1]:
                        add(b)
            else:
                if self.store.info(it) is None:
                    errors.append("%s: unknown ID" % _name(it))
                elif on_frontier and it not in pos:
                    errors.append("%s: %s" % (_name(it), self.not_in_context(it)))
                else:
                    add(it)
        if errors and skipped is None:
            raise _Reject("; ".join(errors))
        if errors:
            skipped.extend(errors)
        if len(out) > self.max_ids:
            raise _Reject("%s resolves to %d blocks, limit %d" % (what, len(out), self.max_ids))
        if on_frontier:
            out.sort(key=pos.__getitem__)
        return out

    def not_in_context(self, bid):
        info = self.store.info(bid)
        by = self.store.authorised_by(bid)
        text = "not in the current context (%s" % info["state"]
        if info["state"] in ("folded", "summarized") and info["node"]:
            text += " into %s" % _name(info["node"])
        if by:
            text += " on request of %s" % _name(by)
        return text + ")"

    def check_removable(self, ids, what):
        """Protection and tool pairs for blocks that leave the context (``ids`` are all in the context)."""
        grouped = {}
        for block in ids:
            reason = self.protected_reasons.get(block)
            if reason:
                grouped.setdefault(reason, []).append(block)
        if grouped:
            raise _Reject("\n".join("%s: %s" % (_names(blocks), reason)
                                    for reason, blocks in grouped.items()))
        chosen, on = set(ids), set(self.frontier)
        for b in ids:
            missing = sorted(m for m in self.store.pair_group(b) if m in on and m not in chosen)
            if missing:
                raise _Reject("%s: tool call and result must be handled together, %s missing in %s"
                              % (_name(b), _names(missing), what))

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
        """Block can be shown: exists and not dropped on user request; returns an error text or None."""
        if self.store.info(bid) is None:
            return "unknown ID"
        if self.store.authorised_by(bid):
            return "dropped on user request, not loadable"
        return None

    # ---------------------------------------------------------------- ops

    def fold(self, op, op_id):
        ids = self.resolve(op.ids, True, "FLD")
        self.check_removable(ids, "FLD")
        new = self.tx.new_block(self.take("fold"), op.text, op_id)
        for i, b in enumerate(ids):
            self.tx.add_edge(new, b, "fold", i, op_id)
            self.tx.set_state(b, "folded", new, op_id)
        self.replace_in_frontier(ids, new)
        return new, None, ""

    def sum_inputs(self, op):
        """Resolve and validate a SUM against the current frontier (read only); returns ``(r, c, context_texts,
        replace_texts)``; raises _Reject."""
        r = self.resolve(op.r, True, "r=")
        c = self.resolve(op.c, False, "c=") if op.c else []
        both = sorted(set(r) & set(c))
        if both:
            raise _Reject("c= and r= overlap at %s; background blocks must not be replaced" % _name(both[0]))
        for b in c:
            err = self.readable(b)
            if err:
                raise _Reject("c= %s: %s" % (_name(b), err))
        self.check_removable(r, "SUM")
        return r, c, [self.store.render_block(b) for b in c], [self.store.render_block(b) for b in r]

    def presummarize(self, op):
        """Before the transaction: validate the SUM read only against the frontier at the start of the call and call
        the summariser (no lock held). Returns ``(inputs, text or None, error or None)`` or None if the op is
        invalid (the transaction will reject it with the proper reason, without any summariser call)."""
        try:
            inputs = self.sum_inputs(op)
        except _Reject:
            return None
        try:
            return inputs, self.summariser(inputs[2], inputs[3], op.text), None
        except Exception as exc:
            return inputs, None, "summariser failed: %s: %s" % (type(exc).__name__, exc)

    def summarize(self, op, op_id):
        pre = self.presums.get(id(op))
        changed = ("r=/c= blocks changed by an earlier op in this call; send SUM in a separate call (%s)")
        try:
            inputs = self.sum_inputs(op)
        except _Reject as exc:
            raise _Reject(changed % exc if pre else str(exc)) from None
        if self.summariser is None:
            raise _Reject("no summariser available")
        if pre is None or pre[0] != inputs:  # same blocks give the same rendered texts (blocks are immutable)
            raise _Reject(changed % "no summary was prepared for the current state")
        r, c, _, replace_texts = inputs
        if pre[2]:
            raise _Reject(pre[2])
        text = pre[1]
        text = text.strip() if isinstance(text, str) else ""
        if not text:
            raise _Reject("summariser returned no text")
        suffix = " [sources: %s]" % ", ".join(_name(b) for b in r)
        if len(text) + len(suffix) >= sum(len(t) for t in replace_texts):
            raise _Reject("summary (%d characters) is not shorter than its sources (%d characters)"
                          % (len(text) + len(suffix), sum(len(t) for t in replace_texts)))
        new = self.tx.new_block(self.take("summary"), text, op_id)
        for i, b in enumerate(r):
            self.tx.add_edge(new, b, "summary", i, op_id)
            self.tx.set_state(b, "summarized", new, op_id)
        for i, b in enumerate(c):
            self.tx.add_edge(new, b, "context", i, op_id)
        self.replace_in_frontier(r, new)
        return new, None, ""

    def drop(self, op, op_id):
        ids = self.resolve(op.ids, True, "DRP")
        self.check_removable(ids, "DRP")
        if op.u is not None:
            if op.u in ids:
                raise _Reject("u= %s is itself dropped by this op" % _name(op.u))
            info = self.store.info(op.u)
            if info is None:
                raise _Reject("u= %s: unknown ID" % _name(op.u))
            if info["kind"] != "leaf" or info["role"] != "user" or not (self.is_real_user and self.is_real_user(op.u)):
                raise _Reject("u= %s is not a real user message" % _name(op.u))
        for b in ids:
            self.tx.set_state(b, "dropped", None, op_id)
            if op.u is not None:
                self.tx.add_edge(b, op.u, "authorised_by", 0, op_id)
        self.replace_in_frontier(ids, None)
        return None, None, ""

    def load(self, op, op_id):
        items, skipped = [], []  # items: blocks whose content is loaded
        refs = self.resolve(op.ids, False, "LOD", skipped)
        for ref in refs:
            err = self.readable(ref)
            if err:
                skipped.append("%s: %s" % (_name(ref), err))
                continue
            kids = self.store.children(ref)
            if kids:  # inner node: its children, one level
                found = kids
            elif ref in self.frontier:
                skipped.append("%s: already in the current context" % _name(ref))
                continue
            else:
                found = [ref]
            for b in found:
                if b not in items:
                    items.append(b)
        if not items:
            raise _Reject("nothing to load; " + "; ".join(skipped))
        parts = [self.store.render_block(b, "LOD ") for b in items]
        sizes = ", ".join("%s %d" % (_name(b), len(p)) for b, p in zip(items, parts))
        text = "\n\n".join(parts)
        total = len(text)
        if self.loaded_total + total > self.max_load_chars:
            raise _Reject("too large to load: %d characters (%d already loaded in this call) exceed the per-call "
                          "limit %d; sizes: %s; ask for fewer blocks" % (total, self.loaded_total,
                                                                         self.max_load_chars, sizes))
        if self.room_chars is not None and self.loaded_total + total > self.room_chars:
            raise _Reject("too large to load: %d characters (%d already loaded in this call) exceed the room left "
                          "%d; sizes: %s; ask for fewer blocks or clean up first"
                          % (total, self.loaded_total, self.room_chars, sizes))
        new = self.tx.new_block(self.take("loaded"), text, op_id)
        for i, b in enumerate(items):
            self.tx.add_edge(new, b, "loaded_from", i, op_id)
        if self.loaded_to_frontier:
            self.frontier = self.frontier + [new]
        self.loaded_total += total
        return new, text, ("skipped: " + "; ".join(skipped)) if skipped else ""


def _parsed(op):
    """JSON-able form of a parsed op (IDs as ``B-x`` text); the free text stays only in ``ops.raw``."""
    d = {"code": op.code}
    for key in ("ids", "r", "c"):
        if hasattr(op, key):
            d[key] = [block_id.format_item(i) for i in getattr(op, key)]
    if getattr(op, "u", None) is not None:
        d["u"] = _name(op.u)
    return d


def apply_ops(store, session, ops, *, author="main_llm", turn=None, protected=(), is_real_user=None,
              summariser=None, max_ids=DEFAULT_LIMITS.max_ids, max_load_chars=DEFAULT_MAX_LOAD_CHARS,
              room_chars=None, loaded_to_frontier=True):
    """Apply parsed ops (output of ``ops_parser.parse_ops``, :class:`LineError` entries included) in order, in one
    transaction; returns one :class:`OpResult` per entry. Every entry is logged in ``ops``.

    ``protected``: block numbers that must not be folded, summarized or dropped. ``is_real_user``: callable
    ``block number -> bool`` (or a set) telling real user messages from injected ones. ``summariser``:
    ``f(context_texts, replace_texts, focus) -> str``. ``max_ids``: limit on blocks after range resolution.
    ``max_load_chars`` / ``room_chars``: LOD limit per call and room left before the cleanup line (None = no limit);
    sizes are rendered characters. ``loaded_to_frontier``: a LOD result block is appended to the frontier (default); with
    False it is only recorded (file, ``loaded_from`` edges, ``OpResult.content``) and the caller delivers the text itself
    (ticket 1015: the ``context_ops`` tool result row carries the content and is the leaf). An exception (storage problem)
    rolls the whole call back.
    """
    results = []
    kinds = {"FLD": "fold", "SUM": "summary", "LOD": "loaded"}
    wanted = [kinds[o.code] for o in ops if not isinstance(o, LineError) and o.code in kinds]
    # step a: fix the numbers for good before anything is written (see tree_store docstring)
    numbers = [n for n, _ in store.reserve(session, [(k, None, None, None) for k in wanted])] if wanted else []
    pool = {k: [n for n, w in zip(numbers, wanted) if w == k] for k in kinds.values()}
    presums = {}
    if summariser is not None:  # summariser calls run before the transaction: no write lock while the LLM works
        start = _Call(store, None, session, store.frontier(session), protected, is_real_user, summariser, max_ids,
                      max_load_chars, room_chars, pool)
        for op in ops:
            if isinstance(op, SumOp):
                pre = start.presummarize(op)
                if pre:
                    presums[id(op)] = pre
    with store.transaction(numbers) as tx:
        call = _Call(store, tx, session, store.frontier(session), protected, is_real_user, summariser, max_ids,
                     max_load_chars, room_chars, pool, presums, loaded_to_frontier)
        fill = store._fill(call.frontier)
        for op in ops:
            op_id = tx.next_op_id()
            before = fill
            if isinstance(op, LineError):
                res = OpResult(op.line_no, op.raw, "ERR", "rejected", op.message)
                parsed = None
            else:
                parsed = _parsed(op)
                res = OpResult(op.line_no, op.raw, op.code, "applied")
                handler = {"FLD": call.fold, "LOD": call.load, "DRP": call.drop, "SUM": call.summarize}[op.code]
                try:
                    res.new_block, res.content, res.reason = handler(op, op_id)
                    tx.set_frontier(session, op_id, call.frontier)
                    fill = store._fill(call.frontier)
                except _Reject as exc:
                    res.status, res.reason = "rejected", str(exc)
            res.op_id, res.fill_before, res.fill_after = op_id, before, fill
            tx.add_op(op_id, session, turn, res.code, op.raw, parsed, author, res.status, res.reason, before, fill)
            results.append(res)
        for n in (n for left in pool.values() for n in left):  # reserved but not used (rejected ops)
            tx.set_state(n, "unused", None, None)
    return results
