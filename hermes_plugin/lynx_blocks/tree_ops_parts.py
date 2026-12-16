# @file_purpose _Call method groups of the context_ops semantics: suggestions and line errors (HintMixin), LOD loading with line ranges and size check (LoadMixin) (split out of tree_ops.py)
# @keywords tree_ops_parts HintMixin LoadMixin not_in_context near_text whole_pairs suggest hint line_error tool_leaf_ids holder covered load want_lines too_large LOD loaded_from replace partial line range probable typo suggestion
"""Method groups of :class:`tree_ops._Call` (tickets 1014, 1020, 1240; split out in ticket 1260).

Each mixin uses the state that :class:`tree_ops._Call` sets up in its constructor (``store``, ``tx``, ``frontier``,
``protected``, ``max_ids`` and so on); it is not usable alone.
"""
try:
    from . import block_id
    from .tree_ops_base import _loaded_info, _name, _names, _Reject, _short_text, _subtract, _union
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from tree_ops_base import _loaded_info, _name, _names, _Reject, _short_text, _subtract, _union


class HintMixin:
    """Context checks, tool-pair hints, typo suggestions and the text of line errors."""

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
        seen = list(self.ranges)  # the check must not add to the ranges the result reports
        try:  # the suggestion must pass the same checks as the next op will
            self.check_removable(self.resolve(new, True, "suggestion"), "suggestion")
        except _Reject:
            return "", ""
        finally:
            self.ranges = seen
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
                (lambda e: ("DRP %s %s" % (e, text)).strip())  # rest is the bare reason text
        return err.message + "".join("; " + n for n in notes) + self.hint(items, verb, build)


class LoadMixin:
    """LOD: what is loaded, which copies already carry the lines, the size check."""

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
            raise _Reject("nothing to load; " + "; ".join(skipped + notes), "load")
        parts = [self.store.render_block(b, "LOD ") if whole or self.store.info(b)["kind"] in ("fold", "summary")
                 else self.store.render_lines(b, f, l) for b, f, l, _, whole in segments]
        text = "\n\n".join(parts)
        total_chars = len(text)
        if self.room_chars is not None and self.loaded_total + total_chars > self.room_chars:
            raise _Reject(self.too_large(segments, parts, total_chars), "load")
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
