# @file_purpose Summary calls and fallback stub texts of the emergency folds: time budget, parallel calls, clipping of oversized input, headline-list stubs
# @keywords emergency Summaries budget deadline parallel summariser call clip chunk headline_stub group_headline_stub tools_line focus fallback timeout in-loop compress emergency_compress
"""Helpers of the emergency folds (ticket 1024; parent 1010 "Emergency compress()").

Pure Python, no Hermes imports. :mod:`compaction` splits the foldable blocks into sections and asks :class:`Summaries` for
one summary text per section; a section without a text (no summariser, budget used up, call failed or timed out) becomes a
fold node whose stub lists the headlines of its children (:func:`headline_stub`).

**Time.** One :class:`Summaries` object is made per ``compress()`` / in-loop fold call and owns a deadline (the budget).
Every call gets the time that is left as its timeout; calls run in parallel (``parallel`` threads, the model calls, not the
database); what has no answer when the deadline is reached is given up and its thread's late result is dropped. The calls
run before any database write, so no write lock is held while a model works (the texts are handed to ``apply_ops`` as a
lookup summariser, which keeps its own checks: sources listed by the engine, summary shorter than its sources).
"""
import concurrent.futures
import inspect
import logging
import time

try:
    from . import block_id, headlines
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    import headlines

log = logging.getLogger("lynx_blocks.emergency")

MIN_CALL_SECONDS = 3.0  # less time than this left: no new summary call
MIN_SECTION_CHARS = 4000  # a turn starts a new section only when the section before it has this many characters
MIN_SUMMARY_CHARS = 600  # smaller sections get a headline stub only (a call costs more than it saves)
HEAD_WIDTH = 90  # width of one headline in a stub
STUB_MAX = 1200  # characters of a headline stub
FOCUS = ("Emergency fold: the context is full, so these older blocks are replaced by your summary and put away. Keep what the "
         "agent needs to carry on: what the user asked for, decisions and reasons, files and commands, results, errors, "
         "open points.")


def clip(text, limit):
    """``text`` cut to ``limit`` characters by dropping the middle (head and tail stay), with a marker that says so."""
    if len(text) <= limit:
        return text
    keep = max(200, limit - 80)
    head, tail = keep * 2 // 3, keep - keep * 2 // 3
    return "%s\n[... %d characters omitted ...]\n%s" % (text[:head], len(text) - head - tail, text[-tail:])


ABSTRACT_INPUT_MIN = 5000  # a leaf of at least this many characters with an abstract goes into a summary call as its abstract


def summary_input(store, bid, text):
    """The text of block ``bid`` as input of an emergency summary call: ``text`` (the rendered block), or, for a large leaf that has
    an abstract (ticket 1025), the abstract with a note of the original's size: a cheaper call that keeps the gist; the original
    stays loadable. Without an abstract, or for a small block, ``text`` unchanged."""
    if len(text) < ABSTRACT_INPUT_MIN:
        return text
    abstract = store.abstract_text(bid)
    if not abstract:
        return text
    return "[%s] (abstract of a block of %d characters; the original is put away with the rest) %s" % (
        block_id.encode(bid), len(text), abstract)


def _accepts_timeout(fn):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "timeout" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())


class Summaries:
    """The summary calls of one emergency pass. ``summariser``: ``f(context_texts, replace_texts, focus[, timeout=])`` -> text
    (None = no summaries: every section gets a headline stub); ``budget``: seconds for all calls together (0 = none);
    ``chunk_chars``: largest input of one call; ``parallel``: calls at the same time."""

    def __init__(self, summariser=None, budget=0.0, chunk_chars=60000, parallel=3):
        self.summariser = summariser
        self.chunk_chars = max(2000, int(chunk_chars))
        self.parallel = max(1, int(parallel))
        self.deadline = time.monotonic() + max(0.0, float(budget or 0))
        self.task = None  # block number of the first real user message: background for every summary (or None)
        self.stats = {"summaries": 0, "headline_stubs": 0, "failed": 0, "timed_out": 0}
        self.errors = []

    def remaining(self):
        return self.deadline - time.monotonic()

    def active(self):
        """True while a new call is worth starting."""
        return self.summariser is not None and self.remaining() >= MIN_CALL_SECONDS

    def run(self, jobs):
        """``jobs``: list of ``(context_texts, replace_texts)``; returns a list of summary texts or None, same order. Never
        raises, never waits past the deadline."""
        out = [None] * len(jobs)
        if not jobs or not self.active():
            return out
        with_timeout = _accepts_timeout(self.summariser)

        def call(job):
            context, texts = job
            clipped = [clip(t, self.chunk_chars) for t in texts]
            if with_timeout:
                return self.summariser(context, clipped, FOCUS, timeout=max(1.0, self.remaining()))
            return self.summariser(context, clipped, FOCUS)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=self.parallel, thread_name_prefix="lynx-emergency")
        futures = {pool.submit(call, job): i for i, job in enumerate(jobs)}
        try:
            done, pending = concurrent.futures.wait(futures, timeout=max(0.0, self.remaining()))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)  # never wait for a hung call
        for fut in done:
            try:
                text = fut.result()
            except Exception as exc:
                self.stats["failed"] += 1
                self.errors.append("%s: %s" % (type(exc).__name__, exc))
                continue
            if isinstance(text, str) and text.strip():
                out[futures[fut]] = text.strip()
            else:
                self.stats["failed"] += 1
                self.errors.append("the model returned no text")
        if pending:
            self.stats["timed_out"] += len(pending)
            self.errors.append("%d summary call(s) not answered within the budget" % len(pending))
        if self.errors:
            log.warning("emergency summaries: %s", "; ".join(self.errors[-3:]))
        return out


def tools_line(store, ids):
    """Deterministic line for a summary: the tool calls whose results it replaces (tool and main argument), so the model sees
    what was read or run and uses LOD, not the tool, to get it back; ``""`` without tool results."""
    seen, items = set(), []
    for b in ids:
        call = headlines.call_of(store, b)
        if call:
            item = " ".join(p for p in (call[0], headlines.shorten(call[1], 70)) if p)
            if item not in seen:
                seen.add(item)
                items.append(item)
    if not items:
        return ""
    shown = items[:12]
    text = "Tool results folded here: %s%s. To see one again use LOD, do not read or run it again." % (
        "; ".join(shown), "; ... and %d more" % (len(items) - len(shown)) if len(items) > len(shown) else "")
    return text


def _fit(prefix, entries, suffix, max_chars):
    """``prefix`` + as many ``entries`` as fit + a count of the rest + ``suffix``, within ``max_chars`` (None if not even one fits)."""
    shown = []
    used = len(prefix) + len(suffix) + 30
    for entry in entries:
        if shown and used + len(entry) + 3 > max_chars:
            break
        if not shown and used + len(entry) > max_chars:
            room = max_chars - used
            if room < 24:
                return None
            entry = headlines.shorten(entry, room)
        shown.append(entry)
        used += len(entry) + 3
    rest = len(entries) - len(shown)
    return prefix + " | ".join(shown) + (" | ... and %d more" % rest if rest else "") + suffix


def headline_stub(store, run, source_chars, max_chars=STUB_MAX):
    """Fallback stub of an emergency fold (no summary): the headlines of the children, one per block or tool pair, each with
    the ID that loads it alone. ``None`` when even one headline would not leave the stub clearly smaller than its sources."""
    limit = min(max_chars, int(source_chars * 0.4))
    entries = ["%s %s" % (block_id.encode(b), h) for b, h in headlines.list_headlines(store, run, HEAD_WIDTH)]
    prefix = "emergency fold of %d blocks, no summary; contents: " % len(run)
    suffix = ". LOD restores the originals; do not read files again."
    return _fit(prefix, entries, suffix, limit) if limit >= 110 else None


def group_headline_stub(store, run, source_chars, max_chars=STUB_MAX):
    """Fallback stub of an emergency group fold: the first lines of the folded stubs and summaries."""
    limit = min(max_chars, int(source_chars * 0.4))
    entries = ["%s %s" % (block_id.encode(b), headlines.leaf_headline(store, b, HEAD_WIDTH)) for b in run]
    prefix = "emergency group fold of %d earlier stubs; contents: " % len(run)
    suffix = ". LOD restores them."
    return _fit(prefix, entries, suffix, limit) if limit >= 110 else None
