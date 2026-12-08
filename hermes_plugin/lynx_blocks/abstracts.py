# @file_purpose Background worker for LLM abstracts of large leaves (abstract blocks with abstract_of edge): scan, model calls outside the write lock, single writer thread, retry limits, clean shutdown
# @keywords abstracts AbstractWorker worker_for stop_all poke wait_idle pending_abstracts abstract_of abstract block kind abstract stub_abstract background thread daemon failures retry shutdown atexit large leaf min_chars
"""Abstracts of large leaves (ticket 1025; parent 1010 "Central concept").

Pure Python, no Hermes imports. Every leaf above ``abstract.min_chars`` gets a short summary written by the model, stored as a
block of its own (``blocks/<B-ID>.md`` with the content only, kind ``abstract``) with an ``abstract_of`` edge to the leaf.
Abstracts are never frontier nodes; :mod:`headlines` (stubs, notices) and :mod:`compaction` (emergency summaries) use them.

**Who works when.** The engine only calls :meth:`AbstractWorker.poke` (after a request was built); that returns at once. One
worker object per database path lives in the process (:func:`worker_for`) and owns one daemon thread (``lynx-abstracts``):

* it asks the *database* what is pending (:meth:`Store.pending_abstracts`: leaves above the threshold without an
  ``abstract_of`` edge; engine instances keep no list, a restart or another process finds the same work);
* it starts at most ``parallel`` short daemon threads for the model calls (no database, no lock held while a model works);
* it is the only thread that writes: the finished texts come back through a queue and are stored one by one with
  :meth:`Store.add_abstract` (1014 write order: reserved number, block file, one short transaction), so a second connection
  of the process or another process can write at any time.

**Failures.** A failed call (error, timeout, empty text, text not shorter than the leaf) is remembered in memory with a back-off
(``RETRY_SECONDS`` times the number of failures) and given up after ``MAX_FAILURES``; a restart tries again. The leaf simply
stays without an abstract; the headline fallback applies.

**Shutdown.** :meth:`AbstractWorker.stop` (also at interpreter exit) sets a flag and joins the thread: a write that has begun is
finished, no new one begins, model calls still running are abandoned (daemon threads, results dropped), so no block is left
half-written.
"""
import atexit
import logging
import queue
import threading
import time

log = logging.getLogger("lynx_blocks.abstracts")

RETRY_SECONDS = 60.0  # back-off after a failed call, times the number of failures of that leaf
MAX_FAILURES = 3  # then the leaf is given up until the process restarts
RESCAN_SECONDS = 60.0  # the worker looks at the database at least this often while it has been poked
FORGET_SECONDS = 3600.0  # a session that has not poked for this long is no longer scanned
CANDIDATES = 8  # leaves looked at per scan


class StubAbstracter:
    """Development placeholder (``sum.stub``): the first characters of the block, no model call."""

    def abstract(self, text, timeout=None, on_usage=None):
        flat = " ".join(text.split())
        return "Abstract (stub, no LLM): " + flat[:300]


class _Params:
    """What the newest poke of a session asked for."""

    def __init__(self, min_chars, parallel, abstracter, timeout, record_usage):
        self.min_chars, self.parallel, self.abstracter, self.timeout = min_chars, max(1, int(parallel)), abstracter, timeout
        self.record_usage = record_usage  # f(store, session, result, input_chars)


class AbstractWorker:
    """Background creation of abstracts for one database. ``store_factory``: ``() -> Store`` (called in the worker thread)."""

    def __init__(self, store_factory, idle_wait=RESCAN_SECONDS):
        self._store_factory = store_factory
        self._idle_wait = idle_wait
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._quiet = threading.Event()
        self._quiet.set()
        self._stop = threading.Event()
        self._thread = None
        self._sessions = {}  # session -> (_Params, time of the last poke)
        self._dirty = False
        self._active = {}  # leaf -> thread of a running model call
        self._results = queue.Queue()  # (session, leaf, text or None, error or None, usage list, params)
        self._failures = {}  # leaf -> (count, time of the last failure)
        self.stats = {"created": 0, "failed": 0, "duplicate": 0}

    # ------------------------------------------------------------------ API for the engine

    def poke(self, session, min_chars, parallel, abstracter, timeout=None, record_usage=None):
        """Ask for a look at the database. Never blocks and never touches the database itself."""
        if self._stop.is_set() or abstracter is None:
            return
        with self._lock:
            self._sessions[session] = (_Params(min_chars, parallel, abstracter, timeout, record_usage), time.monotonic())
            self._dirty = True
            self._quiet.clear()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="lynx-abstracts", daemon=True)
                self._thread.start()
        self._wake.set()

    def wait_idle(self, timeout=10.0):
        """Block until nothing is pending or running (tests, shutdown); True if the worker got quiet within ``timeout``."""
        return self._quiet.wait(timeout)

    def stop(self, wait=10.0):
        """Finish a write that has begun, start no new one, abandon running model calls; join the thread for ``wait`` seconds."""
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(wait)

    # ------------------------------------------------------------------ the worker thread

    def _run(self):
        try:
            store = self._store_factory()
        except Exception:
            log.warning("abstract worker could not open the database", exc_info=True)
            self._quiet.set()
            return
        try:
            while not self._stop.is_set():
                self._wake.wait(self._idle_wait)
                if self._stop.is_set():
                    break
                self._wake.clear()
                with self._lock:
                    self._dirty = False
                self._drain(store)
                if not self._stop.is_set():
                    self._dispatch(store)
                with self._lock:
                    if not self._dirty and not self._active and self._results.empty():
                        self._quiet.set()
        except Exception:
            log.warning("abstract worker stopped by an error", exc_info=True)
        finally:
            self._quiet.set()
            try:
                store.close()
            except Exception:
                pass

    def _drain(self, store):
        """Store the finished abstracts (the only place that writes)."""
        while True:
            try:
                session, leaf, text, error, usage, params = self._results.get_nowait()
            except queue.Empty:
                return
            with self._lock:
                self._active.pop(leaf, None)
            if self._stop.is_set():
                continue  # no write begins after stop()
            if params.record_usage is not None:
                for result, chars in usage:  # the call was made and paid for, whatever came out of it
                    try:
                        params.record_usage(store, session, result, chars)
                    except Exception:
                        log.warning("could not record the abstract usage row", exc_info=True)
            if error is None:
                try:
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError("the model returned no text")
                    text = text.strip()
                    size = store.info(leaf)["size"]
                    if len(text) >= size:
                        raise ValueError("the abstract (%d characters) is not shorter than the block (%d)" % (len(text), size))
                    new = store.add_abstract(session, leaf, text)
                    self.stats["created" if new else "duplicate"] += 1
                    if new:
                        log.info("abstract B-%s written for block %s (%d -> %d characters)", new, leaf, size, len(text))
                    continue
                except Exception as exc:  # a write problem counts as a failure of this leaf
                    error = "%s: %s" % (type(exc).__name__, exc)
            count = self._failures.get(leaf, (0, 0))[0] + 1
            self._failures[leaf] = (count, time.monotonic())
            self.stats["failed"] += 1
            log.warning("abstract of block %s failed (%d of %d tries): %s", leaf, count, MAX_FAILURES, error)

    def _blocked(self):
        """Leaves not to be tried now: running calls and failures that are in back-off or given up."""
        now = time.monotonic()
        out = set(self._active)
        for leaf, (count, when) in self._failures.items():
            if count >= MAX_FAILURES or now - when < RETRY_SECONDS * count:
                out.add(leaf)
        return out

    def _dispatch(self, store):
        now = time.monotonic()
        with self._lock:
            for session in [s for s, (_, t) in self._sessions.items() if now - t > FORGET_SECONDS]:
                del self._sessions[session]
            sessions = list(self._sessions.items())
        for session, (params, _) in sessions:
            room = params.parallel - len(self._active)
            if room <= 0:
                return
            skip = self._blocked()
            for leaf in store.pending_abstracts(session, params.min_chars, min(CANDIDATES, room), skip):
                try:
                    text = store.content(leaf)
                except OSError:
                    continue
                thread = threading.Thread(target=self._call, args=(session, leaf, text, params), daemon=True,
                                          name="lynx-abstract-call")
                with self._lock:
                    self._active[leaf] = thread
                thread.start()

    def _call(self, session, leaf, text, params):
        """One model call, in its own thread; no database access here (the writer thread stores the text and the usage row)."""
        usage = []
        try:
            out = params.abstracter.abstract(text, timeout=params.timeout, on_usage=lambda r, c: usage.append((r, c)))
            result = (session, leaf, out, None, usage, params)
        except Exception as exc:
            result = (session, leaf, None, "%s: %s" % (type(exc).__name__, exc), usage, params)
        self._results.put(result)
        self._wake.set()


_WORKERS = {}
_WORKERS_LOCK = threading.Lock()


def worker_for(db_path, store_factory):
    """The process-wide worker of a database file (made on first use)."""
    key = str(db_path)
    with _WORKERS_LOCK:
        worker = _WORKERS.get(key)
        if worker is None or worker._stop.is_set():
            worker = _WORKERS[key] = AbstractWorker(store_factory)
        return worker


def stop_all(wait=10.0):
    """Stop every worker of the process (shutdown, interpreter exit)."""
    with _WORKERS_LOCK:
        workers = list(_WORKERS.values())
        _WORKERS.clear()
    for worker in workers:
        worker.stop(wait)


atexit.register(stop_all)
