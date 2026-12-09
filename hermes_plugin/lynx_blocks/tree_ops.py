# @file_purpose Semantics of the context_ops ops on the knowledge tree: apply_ops runs FLD LOD DRP SUM in one transaction with per-op validation and results
# @keywords tree_ops apply_ops OpResult format_results resolve_items FLD LOD DRP SUM summariser protected is_real_user room_chars LineRange line range partial LOD replace tool pair frontier order range resolution authorised_by loaded_from loaded_chars loaded size token estimate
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
* LOD (ticket 1020): the only limit is the room before the cleanup line; items may be line ranges ``B-x:<from>-<to>``
  (stored on the ``loaded_from`` edge, shown in the item header); lines that an earlier LOD result still carries in the
  context are not loaded again; ``replace=<ids>`` drops old copies in the same op (DRP rules);
* SRC (ticket 1110) searches the stored blocks (:mod:`search`); it only reads: no frontier snapshot, no block state, but an
  ``ops`` row (query in ``raw``, number of hits in ``reason``). The index backfill of older blocks runs before the transaction;
* DRP drops any unprotected block and leaves no trace of it in the context: its result only names the dropped IDs (no
  headlines; ticket 1110 removed the hidden-facts note of ticket 1024). Optional ``u=`` records which real user asked for it,
  with no other effect; a dropped block stays loadable by its ID.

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
    from . import block_id, headlines, search
    from .ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, LoadOp, SrcOp, SumOp
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import headlines
    import search
    from ops_parser import DEFAULT_LIMITS, DropOp, FoldOp, LineError, LoadOp, SrcOp, SumOp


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
    loaded_chars: Optional[dict] = None  # applied LOD: per source block and total (also in ops.parsed)
    loaded_text: str = ""  # applied LOD: short size phrase for the result line


class _Reject(Exception):
    """An op is invalid; the message is the reason."""


def _name(bid):
    return block_id.encode(bid)


def _names(ids):
    return ", ".join(_name(i) for i in ids)


def format_results(results):
    """One line per op: ``line N CODE applied`` / ``line N CODE rejected: reason``; an applied LOD also states the
    loaded size."""
    lines = []
    for r in results:
        extra = [part for part in (r.loaded_text, r.reason) if part]
        lines.append("line %d %s %s%s" % (r.line_no, r.code, r.status, ": " + "; ".join(extra) if extra else ""))
    return "\n".join(lines)


def _loaded_info(segments, parts, total_chars, chars_per_token):
    """Size of an applied LOD: the ``parsed`` dict (per source block and total) and a short phrase for the result
    line. ``segments``: ``(block, first, last, total_lines, whole)``; ``parts``: the rendered text per segment."""
    names = [_name(b) for b, _, _, _, _ in segments]
    per_block, segs = {}, []
    for (b, f, l, _, whole), part, name in zip(segments, parts, names):
        per_block[name] = per_block.get(name, 0) + len(part)
        segs.append({"block": name, "first": f, "last": l, "chars": len(part), "whole": whole})
    tokens = total_chars // chars_per_token
    if len(segments) == 1 and not segments[0][4]:
        b, f, l, _, _ = segments[0]
        text = "loaded %s:%d-%d %d characters (~%d tokens)" % (_name(b), f, l, len(parts[0]), len(parts[0]) // chars_per_token)
    else:
        text = "loaded %d characters (~%d tokens)" % (total_chars, tokens)
        partials = [s for s in segs if not s["whole"]]
        if partials:
            text += " (" + ", ".join("%s:%d-%d %d characters" % (s["block"], s["first"], s["last"], s["chars"])
                                     for s in partials) + ")"
    return {"blocks": per_block, "total": total_chars, "segments": segs}, text


class _Call:
    """State of one apply_ops call: the working frontier and the limits."""

    def __init__(self, store, tx, session, frontier, protected, is_real_user, summariser, max_ids,
                 room_chars, pool, presums=None, loaded_to_frontier=True, complete_pairs=False,
                 chars_per_token=4, now=None):
        self.store, self.tx, self.session = store, tx, session
        self.now = now
        self.chars_per_token = chars_per_token
        self.last_loaded = None  # set by an applied LOD: {"parsed": ..., "text": ...}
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
        self.room_chars = room_chars
        self.loaded_total = 0  # characters loaded by earlier LOD ops of this call
        self.call_loads = []  # (source, first line, last line, loaded block) of earlier LOD ops of this call
        self._tool_leaves = None
        self.loaded_to_frontier = loaded_to_frontier
        self.complete_pairs = complete_pairs
        self.search_cfg = {"max_hits": 10, "summary_chars": 300}  # set by apply_ops
        self.src_pending = 0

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
                bad = [n + self.near_text(e) for (n, p), e in zip(ends, (it.start, it.end)) if p is None]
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
                    errors.append("%s: unknown ID%s" % (_name(it), self.near_text(it) if on_frontier else ""))
                elif on_frontier and it not in pos:
                    errors.append("%s: %s%s" % (_name(it), self.not_in_context(it), self.near_text(it)))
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

    # ---------------------------------------------------------------- suggestions (ticket 1100)

    def near_text(self, number):
        """`` (nearest visible IDs: B-a before, B-b after)`` for a block that is not in the context; ``""`` if none."""
        nums = sorted(self.frontier)
        before = [b for b in nums if b < number]
        after = [b for b in nums if b > number]
        parts = (["%s before" % _name(before[-1])] if before else []) + (["%s after" % _name(after[0])] if after else [])
        return " (nearest visible IDs: %s)" % ", ".join(parts) if parts else ""

    def whole_pairs(self, lo, hi, pos):
        """Frontier positions ``lo..hi`` made to hold whole tool pairs: widened if that touches no protected block,
        else narrowed from the ends; None when nothing is left."""
        def outside(k, a, b):
            return any(m in pos and not a <= pos[m] <= b for m in self.store.pair_group(self.frontier[k]))

        a, b = lo, hi
        while True:
            extra = [pos[m] for k in range(a, b + 1) for m in self.store.pair_group(self.frontier[k])
                     if m in pos and not a <= pos[m] <= b]
            if not extra:
                break
            a, b = min([a] + extra), max([b] + extra)
        if not any(self.frontier[k] in self.protected for k in range(a, b + 1)):
            return a, b
        a, b = lo, hi
        while a <= b:
            if outside(a, a, b):
                a += 1
            elif outside(b, a, b):
                b -= 1
            else:
                return a, b
        return None

    def suggest(self, items, verb):
        """A replacement for the ID items of a rejected op that would be accepted: ``(expression, note)``.

        Range ends that are not in the context are trimmed to the nearest frontier block inside the range; protected
        blocks are cut out; the rest is made whole tool pairs. A single item gives only its largest remaining run
        (one stub, one range); a list keeps every run. The result is checked with the real rules (``resolve`` and
        ``check_removable``), so it is only returned when it would be accepted. ``expression`` is ``""`` when nothing
        valid exists; ``note`` then says so if the whole range is protected."""
        pos = {b: i for i, b in enumerate(self.frontier)}
        ordered = sorted(self.frontier)
        slices = []
        for it in items:
            if isinstance(it, block_id.IdRange):
                i, j = pos.get(it.start), pos.get(it.end)
                if i is None:
                    after = [b for b in ordered if b > it.start]
                    i = pos[after[0]] if after else None
                if j is None:
                    before = [b for b in ordered if b < it.end]
                    j = pos[before[-1]] if before else None
                if i is not None and j is not None and i <= j:
                    slices.append((i, j))
            elif isinstance(it, int) and it in pos:
                slices.append((pos[it], pos[it]))
        wanted = sorted({k for i, j in slices for k in range(i, j + 1)})
        runs, cur = [], []
        for k in wanted:
            if self.frontier[k] in self.protected:
                runs, cur = (runs + [cur], []) if cur else (runs, cur)
                continue
            if cur and k != cur[-1] + 1:
                runs, cur = runs + [cur], []
            cur.append(k)
        if cur:
            runs.append(cur)
        spans = []
        for run in runs:
            span = self.whole_pairs(run[0], run[-1], pos)
            if span is None:
                continue
            if spans and span[0] <= spans[-1][1] + 1:
                span = (spans[-1][0], max(span[1], spans[-1][1]))
                spans.pop()
            spans.append(span)
        if not spans:
            return "", ("nothing in this range can be %s now" % verb) if wanted else ""
        if len(items) == 1:
            spans = [max(spans, key=lambda sp: sp[1] - sp[0])]
        new = [self.frontier[a] if a == b else block_id.IdRange(self.frontier[a], self.frontier[b]) for a, b in spans]
        try:  # the suggestion must pass the same checks as the next op will
            self.check_removable(self.resolve(new, True, "suggestion"), "suggestion")
        except _Reject:
            return "", ""
        return ",".join(block_id.format_item(i) for i in new), ""

    def hint(self, items, verb, build):
        """Text appended to a rejection: ``; suggestion: <op line>`` (``build(expression)``) or the note."""
        expr, note = self.suggest(items, verb)
        if expr:
            return "; suggestion: " + build(expr)
        return "; " + note if note else ""

    def line_error(self, err):
        """Text of a parse error. For a FLD/DRP line with a bad ID the number behind the typo is looked up here, where the
        context is known (the parser has none): the visible block with that number ("did you mean"), or the nearest
        visible IDs, and a suggested line."""
        if not err.op:
            return err.message
        pos = set(self.frontier)
        items, notes, typo = [], [], False
        for part in (p.strip() for p in err.expr.split(",")):
            ends = part.split("..")
            if not part or len(ends) > 2:
                return err.message
            numbers = []
            for text in ends:
                try:
                    number = block_id.decode(text)
                except block_id.InvalidBlockIdError:
                    number = block_id.decode_unchecked(text)
                    if number is None:
                        return err.message
                    typo = True
                    if number in pos:
                        notes.append("%s: did you mean %s?" % (text.strip(), _name(number)))
                    else:
                        known = self.store.info(number) is not None
                        notes.append("%s: no block %s%s" % (text.strip(), _name(number), self.near_text(number)) if not known
                                     else "%s: %s %s%s" % (text.strip(), _name(number), self.not_in_context(number),
                                                          self.near_text(number)))
                numbers.append(number)
            items.append(block_id.IdRange(*numbers) if len(numbers) == 2 else numbers[0])
        if not typo:
            return err.message
        verb = "folded" if err.op == "FLD" else "dropped"
        text = err.rest.strip()
        build = (lambda e: "FLD %s %s" % (e, _short_text(text))) if err.op == "FLD" else \
                (lambda e: ("DRP %s %s" % (e, text)).strip())
        return err.message + "".join("; " + n for n in notes) + self.hint(items, verb, build)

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
            raise _Reject("\n".join("%s: %s" % (_names(blocks), reason)
                                    for reason, blocks in grouped.items()))
        chosen, on = set(ids), set(self.frontier)
        for b in ids:
            missing = sorted(m for m in self.store.pair_group(b) if m in on and m not in chosen)
            if missing:
                raise _Reject("%s: tool call and result must be handled together, %s missing in %s"
                              % (_name(b), _names(missing), what))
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
        """Block can be shown: it exists; returns an error text or None. A block dropped with ``u=`` is readable too: ``u=``
        only records who asked for the drop (decision on ticket 1110)."""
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
        return new, None, ""

    def sum_inputs(self, op):
        """Resolve and validate a SUM against the current frontier (read only); returns ``(r, c, context_texts,
        replace_texts)``; raises _Reject."""
        try:
            r = self.resolve(op.r, True, "r=")
            r = self.check_removable(r, "SUM")
        except _Reject as exc:
            raise _Reject(str(exc) + self.hint(op.r, "summarized", lambda e: "SUM %sr=%s%s" % (
                "c=%s " % ",".join(block_id.format_item(i) for i in op.c) if op.c else "", e,
                " " + _short_text(op.text) if op.text else ""))) from None
        c = self.resolve(op.c, False, "c=") if op.c else []
        both = sorted(set(r) & set(c))
        if both:
            raise _Reject("c= and r= overlap at %s; background blocks must not be replaced" % _name(both[0]))
        for b in c:
            err = self.readable(b)
            if err:
                raise _Reject("c= %s: %s" % (_name(b), err))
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
        try:
            ids = self.check_removable(self.resolve(op.ids, True, "DRP"), "DRP")
        except _Reject as exc:
            raise _Reject(str(exc) + self.hint(op.ids, "dropped", lambda e: "DRP %s%s" % (
                e, "" if op.u is None else " u=" + _name(op.u)))) from None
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
        names = _names(ids)
        return None, None, "dropped %s (loadable by ID, findable with SRC)" % (names if len(ids) <= 12 else "%d blocks" % len(ids))

    # ---------------------------------------------------------------- LOD

    def tool_leaf_ids(self):
        """Tool result leaves of the frontier at the start of the call (a LOD result is delivered as one)."""
        if self._tool_leaves is None:
            ids = list(self.frontier)
            self._tool_leaves = set()
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                self._tool_leaves.update(r[0] for r in self.store.conn.execute(
                    "SELECT id FROM blocks WHERE kind = 'leaf' AND role = 'tool' AND id IN (%s)"
                    % ",".join("?" * len(chunk)), chunk))
        return self._tool_leaves

    def holder(self, loaded, exclude):
        """The context block that carries the text of the loaded block ``loaded``, or None when that text is not in the
        context (not delivered yet, folded, dropped). With ``loaded_to_frontier=False`` the carrier is the tool result
        leaf that contains the text (ticket 1015)."""
        on = set(self.frontier)
        if loaded in on:
            return None if loaded in exclude else loaded
        text = self.store.content(loaded)
        for b in sorted(self.tool_leaf_ids()):
            if b in on and b not in exclude and text in self.store.content(b):
                return b
        return None

    def covered(self, source, exclude):
        """Line ranges of ``source`` that are in the context as earlier LOD results: ``(first, last, holder)``.
        ``exclude``: blocks that are about to be dropped (``replace=``) and so do not count."""
        out, total = [], len(self.store.lines(source))
        for loaded, first, last, _ in self.store.loaded_edges(source):
            holder = self.holder(loaded, exclude)
            if holder is not None:
                out.append((1, total, holder) if first is None else (first, last, holder))
        out += [(first, last, new) for b, first, last, new in self.call_loads if b == source]
        return out

    def load(self, op, op_id):
        skipped, notes = [], []
        replace = self.resolve(op.r, True, "replace=") if op.r else []
        if replace:  # same rules as DRP; an invalid replace= rejects the whole op, nothing is loaded
            replace = self.check_removable(replace, "LOD replace=")
        wanted = {}  # block -> [(first, last)] in written order of the first mention

        def want(b, first, last):
            wanted.setdefault(b, []).append((first, last))

        for item in op.ids:
            if isinstance(item, block_id.LineRange):
                self.want_lines(item, want, skipped, notes)
                continue
            for ref in self.resolve([item], False, "LOD", skipped):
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
                    want(b, 1, len(self.store.lines(b)))
        segments = []  # (block, first, last, total, whole)
        for b, ranges in wanted.items():
            total = len(self.store.lines(b))
            asked = _union(ranges)
            have = self.covered(b, set(replace))
            missing = _subtract(asked, [(f, l) for f, l, _ in have])
            if missing and missing != asked and self.store.info(b)["kind"] in ("fold", "summary"):
                missing = [(1, total)]  # a stub is loaded whole or not at all
            label = _name(b) if asked == [(1, total)] else ",".join("%s:%d-%d" % (_name(b), f, l) for f, l in asked)
            holders = []
            for f, l, h in have:
                if any(f <= al and l >= af for af, al in asked) and _name(h) not in holders:
                    holders.append(_name(h))
            if not missing:
                skipped.append("%s is already in the context as %s" % (label, ", ".join(holders)))
                continue
            if missing != asked and holders:
                notes.append("%s: lines already in the context as %s; loading only %s"
                             % (label, ", ".join(holders), ",".join("%d-%d" % m for m in missing)))
            segments += [(b, f, l, total, (f, l) == (1, total)) for f, l in missing]
        if not segments:
            raise _Reject("nothing to load; " + "; ".join(skipped + notes))
        parts = [self.store.render_block(b, "LOD ") if whole or self.store.info(b)["kind"] in ("fold", "summary")
                 else self.store.render_lines(b, f, l) for b, f, l, _, whole in segments]
        text = "\n\n".join(parts)
        total_chars = len(text)
        if self.room_chars is not None and self.loaded_total + total_chars > self.room_chars:
            raise _Reject(self.too_large(segments, parts, total_chars))
        new = self.tx.new_block(self.take("loaded"), text, op_id)
        for i, (b, f, l, total, whole) in enumerate(segments):
            self.tx.add_edge(new, b, "loaded_from", i, op_id, None if whole else (f, l, total))
            self.call_loads.append((b, f, l, new))
        for b in replace:
            self.tx.set_state(b, "dropped", None, op_id)
        if replace:
            self.replace_in_frontier(replace, None)
            notes.append("dropped %s" % _names(replace))
        if self.loaded_to_frontier:
            self.frontier = self.frontier + [new]
        self.loaded_total += total_chars
        parsed_loaded, text_loaded = _loaded_info(segments, parts, total_chars, self.chars_per_token)
        self.last_loaded = {"parsed": parsed_loaded, "text": text_loaded}
        reason = "; ".join(([("skipped: " + "; ".join(skipped))] if skipped else []) + notes)
        return new, text, reason

    def want_lines(self, item, want, skipped, notes):
        """One ``B-x:<from>-<to>`` item: validate it against the block and hand the clamped range to ``want``."""
        label, b = block_id.format_item(item), item.block
        err = self.readable(b)
        if err:
            skipped.append("%s: %s" % (label, err))
            return
        kids = self.store.children(b)
        if kids:
            skipped.append("%s: %s is a stub of %d blocks (%s); a line range applies to one block, so use LOD %s for the "
                           "blocks, then LOD <block>:<from>-<to> for a part of one"
                           % (label, _name(b), len(kids), _names(kids[:6]) + (", ..." if len(kids) > 6 else ""), _name(b)))
            return
        if b in self.frontier:
            skipped.append("%s: already in the current context" % _name(b))
            return
        total = len(self.store.lines(b))
        if item.start > total:
            skipped.append("%s: %s has only %d lines" % (label, _name(b), total))
            return
        last = total if item.end is None else min(item.end, total)
        if item.end is not None and item.end > total:
            notes.append("%s: %s has only %d lines, loading %d-%d" % (label, _name(b), total, item.start, last))
        want(b, item.start, last)

    def too_large(self, segments, parts, total_chars):
        """Rejection text of a LOD that would lift the fill above the cleanup line: sizes, line counts, ways out."""
        room = max(0, self.room_chars - self.loaded_total)
        sizes = ", ".join("%s%s %d characters, %d lines" % (_name(b), "" if whole else ":%d-%d" % (f, l), len(p),
                                                         l - f + 1) for (b, f, l, _, whole), p in zip(segments, parts))
        big = max(range(len(parts)), key=lambda i: len(parts[i]))
        b, f, l, total, _ = segments[big]
        lines, fit, used = self.store.lines(b), 0, 0
        for line in lines[f - 1:l]:
            used += len(line) + 1
            if used > max(0, room - 40):
                break
            fit += 1
        head = ("%s (%d characters) does not fit" % (sizes, total_chars)) if len(parts) == 1 \
            else ("%d items, %d characters (%s), do not fit" % (len(parts), total_chars, sizes))
        out = ("%s into the room left before the cleanup line (%d characters%s); fold other blocks first, load fewer blocks"
               % (head, room, "" if not self.loaded_total else ", %d already loaded in this call" % self.loaded_total))
        if l - f + 1 > 1:
            out += (", or load a part of %s (LOD %s:<from>-<to>, %d lines%s)"
                    % (_name(b), _name(b), total, "; about %d lines fit" % fit if fit else ""))
        return out


def _short_text(text, limit=80):
    """Stub or focus as shown in a suggested line: at most ``limit`` characters."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _union(ranges):
    """Sorted, merged ``(first, last)`` ranges (touching ranges are merged)."""
    out = []
    for f, l in sorted(ranges):
        if out and f <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], l))
        else:
            out.append((f, l))
    return out


def _subtract(ranges, taken):
    """``ranges`` (sorted, merged) without the lines in ``taken`` (any ``(first, last)`` list)."""
    out = []
    for f, l in ranges:
        pos = f
        for tf, tl in _union(taken):
            if tl < pos or tf > l:
                continue
            if tf > pos:
                out.append((pos, tf - 1))
            pos = max(pos, tl + 1)
        if pos <= l:
            out.append((pos, l))
    return out


def _parsed(op):
    """JSON-able form of a parsed op (IDs as ``B-x`` text); the free text stays only in ``ops.raw``."""
    d = {"code": op.code}
    for key in ("ids", "r", "c"):  # r also for LOD replace=
        if hasattr(op, key):
            d[key] = [block_id.format_item(i) for i in getattr(op, key)]
    if getattr(op, "u", None) is not None:
        d["u"] = _name(op.u)
    if isinstance(op, SrcOp):
        d["here"] = op.here  # the query stays in ops.raw
    return d


def apply_ops(store, session, ops, *, author="main_llm", turn=None, protected=(), is_real_user=None,
              summariser=None, max_ids=DEFAULT_LIMITS.max_ids,
              room_chars=None, loaded_to_frontier=True, complete_pairs=False, chars_per_token=4,
              search_max_hits=10, search_summary_chars=300, index_budget=3.0, now=None):
    """Apply parsed ops (output of ``ops_parser.parse_ops``, :class:`LineError` entries included) in order, in one
    transaction; returns one :class:`OpResult` per entry. Every entry is logged in ``ops``.

    ``protected``: block numbers that must not be folded, summarized or dropped. ``is_real_user``: callable
    ``block number -> bool`` (or a set) telling real user messages from injected ones. ``summariser``:
    ``f(context_texts, replace_texts, focus) -> str``. ``max_ids``: limit on blocks after range resolution.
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
    kinds = {"FLD": "fold", "SUM": "summary", "LOD": "loaded"}
    wanted = [kinds[o.code] for o in ops if not isinstance(o, LineError) and o.code in kinds]
    # step a: fix the numbers for good before anything is written (see tree_store docstring)
    numbers = [n for n, _ in store.reserve(session, [(k, None, None, None) for k in wanted])] if wanted else []
    pool = {k: [n for n, w in zip(numbers, wanted) if w == k] for k in kinds.values()}
    presums = {}
    src_pending = 0
    if any(isinstance(o, SrcOp) for o in ops):  # before the transaction: no write lock while old blocks are indexed
        store.index_pending(index_budget)
        src_pending = store.unindexed_count()
    if summariser is not None:  # summariser calls run before the transaction: no write lock while the LLM works
        start = _Call(store, None, session, store.frontier(session), protected, is_real_user, summariser, max_ids,
                      room_chars, pool, chars_per_token=chars_per_token)
        for op in ops:
            if isinstance(op, SumOp):
                pre = start.presummarize(op)
                if pre:
                    presums[id(op)] = pre
    with store.transaction(numbers) as tx:
        call = _Call(store, tx, session, store.frontier(session), protected, is_real_user, summariser, max_ids,
                     room_chars, pool, presums, loaded_to_frontier, complete_pairs, chars_per_token, now=now)
        call.search_cfg = {"max_hits": search_max_hits, "summary_chars": search_summary_chars}
        call.src_pending = src_pending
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
                handler = {"FLD": call.fold, "LOD": call.load, "DRP": call.drop, "SUM": call.summarize,
                           "SRC": call.search}[op.code]
                try:
                    res.new_block, res.content, res.reason = handler(op, op_id)
                    if call.last_loaded is not None:
                        res.loaded_chars = call.last_loaded["parsed"]
                        res.loaded_text = call.last_loaded["text"]
                        parsed["loaded_chars"] = res.loaded_chars
                    if op.code != "SRC":  # SRC leaves the frontier alone: no new snapshot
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
