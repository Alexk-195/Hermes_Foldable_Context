# @file_purpose The ladder summariser: prompt, call through ctx.llm.complete with timeout, usage row; failure raises so the emergency fold is rejected
# @keywords abstract build_abstract_messages build_shorten_messages cut_at_boundary ABSTRACT_SYSTEM_PROMPT ABSTRACT_MAX_CHARS ABSTRACT_TARGET_CHARS NoTextError max_chars LlmSummariser build_messages EMERGENCY_FOLD_SYSTEM_PROMPT summariser ctx.llm complete PluginLlm timeout sum_model sum_max_tokens usage source sum decisions file paths error messages open points finish_reason length budget reasoning
"""Summarisation through ``ctx.llm.complete``, used to write emergency-ladder folds (ticket 1024).

Pure Python, no Hermes imports: ``llm`` is any object with ``complete(messages, *, model, provider, max_tokens, timeout,
purpose, ...)`` returning ``.text`` and ``.usage`` (Hermes' ``PluginLlm``; tests use a fake).

:class:`LlmSummariser` is the callable ``tree_ops.apply_ops`` expects: ``(context_texts, replace_texts, focus) -> str``.
``apply_ops`` calls it before the write transaction, so no database lock is held during the model call. Any failure
(model error, trust refusal, timeout, empty answer) raises; the op is then rejected with the reason and nothing changes.
The wall-clock timeout is enforced here with a worker thread (the host's own ``timeout`` argument is passed too, but a
hung provider call must not hang the tool); an abandoned worker finishes on its own and its result is dropped.
:meth:`LlmSummariser.abstract` (ticket 1025) is the same call for the abstract of one large block.
"""
import concurrent.futures
import logging

try:
    from .settings import DEFAULTS
except ImportError:  # loaded as a top-level module (tests, loading by file path)
    from settings import DEFAULTS

log = logging.getLogger("lynx_blocks.summariser")

EMERGENCY_FOLD_SYSTEM_PROMPT = (
    "You write a summary of conversation blocks for an AI agent that will continue its work from your summary alone; "
    "the original blocks are put away and the agent cannot see them any more.\n"
    "Keep, precisely: decisions and the reasons given for them; file paths, function, class and variable names, commands "
    "and URLs; error messages (quote them); numbers and results; what the user asked for; open points, unfinished work "
    "and next steps.\n"
    "Invent nothing. Do not guess, do not add advice, do not repeat what is not in the blocks; if something is unclear, "
    "say it is unclear or leave it out.\n"
    "Write plain, compact text (short paragraphs or a flat list), much shorter than the input. Do not start with a block "
    "ID or a preamble. You may name a source block like B-7K3Q where that helps to find a detail again; the list of all "
    "sources is appended automatically."
)


def build_messages(context_texts, replace_texts, focus):
    """The chat messages of one summariser call: system prompt, then background blocks (read only), blocks to summarise, focus."""
    parts = []
    if context_texts:
        parts.append("Background blocks (read only, to judge what matters; do NOT summarise them):\n\n"
                     + "\n\n".join(context_texts))
    parts.append("Blocks to summarise, in context order:\n\n" + "\n\n".join(replace_texts))
    if focus and focus.strip():
        parts.append("Focus requested by the agent: " + focus.strip())
    parts.append("Write the summary now.")
    return [{"role": "system", "content": EMERGENCY_FOLD_SYSTEM_PROMPT}, {"role": "user", "content": "\n\n".join(parts)}]


ABSTRACT_TARGET_CHARS = 1000  # target length asked of the model (ticket 1036)
ABSTRACT_MAX_CHARS = DEFAULTS["abstract"].get("max_chars", 1500)  # hard limit of an abstract (ticket 1036)
ABSTRACT_SYSTEM_PROMPT = (
    "You write the abstract of one large block (a tool result, file content, command output or message) for an AI agent. "
    "The agent will see only your abstract in place of the block until it loads the block again, so it must decide from the "
    "abstract whether it needs the original.\n"
    "Say what the block is (kind of content, source such as the file path, command or URL if the text shows it), what it "
    "contains, and the facts most likely to matter: names of files, functions, classes and variables, errors (quote the "
    "first), key numbers and results, decisions, open points.\n"
    "Invent nothing; do not guess or advise. Plain compact text, no preamble, no block ID.\n"
    "Length: aim for about 1000 characters; never exceed the hard limit stated in the request. "
    "If in doubt, leave details out rather than write more."
)
INPUT_LIMIT = 60000  # characters of a block shown to the abstract call; a larger block is cut in the middle


def build_abstract_messages(text, max_chars=ABSTRACT_MAX_CHARS, target=ABSTRACT_TARGET_CHARS):
    """The chat messages of one abstract call: system prompt, then the block (cut in the middle above INPUT_LIMIT)."""
    if len(text) > INPUT_LIMIT:
        keep = INPUT_LIMIT * 2 // 3
        text = "%s\n[... %d characters omitted ...]\n%s" % (text[:keep], len(text) - INPUT_LIMIT, text[-(INPUT_LIMIT - keep):])
    return [{"role": "system", "content": ABSTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": ("Block (%d characters):\n\n%s\n\nWrite the abstract now. It must be at most "
                                        "%d characters (target about %d); the hard limit is %d characters."
                                        % (len(text), text, max_chars, target, max_chars))}]


def build_shorten_messages(abstract, max_chars=ABSTRACT_MAX_CHARS, target=ABSTRACT_TARGET_CHARS):
    """The chat messages of the one shorten retry (ticket 1036): the too-long abstract alone, not the block again."""
    return [{"role": "system", "content": ABSTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": ("The following abstract is %d characters long. The hard limit is %d characters "
                                        "and the target is about %d. Shorten it to at most %d characters, keeping the "
                                        "facts most likely to matter. Invent nothing, add nothing.\n\n%s"
                                        % (len(abstract), max_chars, target, target, abstract))}]


def cut_at_boundary(text, limit):
    """Cut ``text`` to at most ``limit`` characters at a sentence or line boundary, appending `` [...]`` (ticket 1036)."""
    suffix = " [...]"
    budget = max(1, limit - len(suffix))
    cut = 0
    for index, char in enumerate(text[:budget]):
        if char in ".!?\n":
            cut = index + 1
    if cut == 0:
        cut = budget
    return text[:cut].rstrip() + suffix


class NoTextError(ValueError):
    """The model returned no text (budget used up, probably by reasoning); the next try may use a larger budget."""


def _finish_reason(result):
    """Best effort: the host's ``finish_reason`` of a result, if it exposes one (``ctx.llm.complete`` does not today)."""
    reason = getattr(result, "finish_reason", None)
    if reason is None:
        audit = getattr(result, "audit", None)
        if isinstance(audit, dict):
            reason = audit.get("finish_reason")
    return reason


def _no_text_message(result, max_tokens):
    """The failure message for an empty answer; names an exhausted budget explicitly (ticket 1035)."""
    reason = _finish_reason(result)
    if str(reason or "").strip().lower() == "length":
        return ("the model returned no text (finish_reason=length: the %d-token budget was used up, probably by "
                "reasoning; raise abstract.max_tokens / sum.max_tokens)" % max_tokens)
    return "the model returned no text (budget %d tokens; a reasoning model may have used it up)" % max_tokens


class LlmSummariser:
    """Callable for the summariser. ``llm``: object with ``complete`` or a zero-argument callable returning one (resolved at call
    time, so a late-bound host handle works). ``on_usage(result, input_chars, seconds)`` records the usage row."""

    def __init__(self, llm, *, model=None, provider=None, timeout=DEFAULTS["sum"]["timeout"],
                 max_tokens=DEFAULTS["sum"]["max_tokens"], on_usage=None, max_chars=ABSTRACT_MAX_CHARS):
        self._llm = llm
        self.model = model or None
        self.provider = provider or None
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.on_usage = on_usage
        self.max_chars = max_chars  # hard limit of an abstract (ticket 1036); only used by :meth:`abstract`

    def _resolve(self):
        llm = self._llm
        if llm is not None and not hasattr(llm, "complete") and callable(llm):
            llm = llm()
        if llm is None:
            raise RuntimeError("no ctx.llm available (enable the plugin: plugins.enabled: [lynx_blocks] in config.yaml)")
        return llm

    def __call__(self, context_texts, replace_texts, focus, timeout=None):
        """``timeout``: seconds for this call (default ``self.timeout``; never more): the emergency folds pass the time
        that is left of their budget (ticket 1024)."""
        messages = build_messages(context_texts, replace_texts, focus)
        return self._complete(messages, timeout, "lynx_blocks.sum", self.on_usage)

    def abstract(self, text, timeout=None, on_usage=None, max_tokens=None):
        """The abstract of one large block (ticket 1025): same call path as the ladder summariser (timeout, thread, model settings), own prompt
        and purpose ``lynx_blocks.abstract``. ``on_usage(result, input_chars)`` (default ``self.on_usage``) records the usage row.
        ``max_tokens`` overrides the budget of this call (ticket 1036: the worker doubles it after a no-text failure).
        An answer above ``self.max_chars`` is shortened once by the model (the too-long abstract alone is sent); if it is
        still too long, it is cut at a sentence or line boundary and `` [...]`` is appended."""
        usage_handler = on_usage or self.on_usage
        budget = max_tokens or self.max_tokens
        out = self._complete(build_abstract_messages(text, self.max_chars), timeout, "lynx_blocks.abstract",
                             usage_handler, max_tokens=budget)
        if len(out) <= self.max_chars:
            return out
        log.info("abstract too long (%d characters > %d); asking the model to shorten it", len(out), self.max_chars)
        try:
            shortened = self._complete(build_shorten_messages(out, self.max_chars), timeout, "lynx_blocks.abstract",
                                       usage_handler, max_tokens=budget)
        except Exception as exc:
            log.warning("shorten retry failed (%s: %s); cutting the long abstract at a boundary", type(exc).__name__, exc)
            return cut_at_boundary(out, self.max_chars)
        if len(shortened) <= self.max_chars:
            log.info("shorten retry succeeded (%d -> %d characters)", len(out), len(shortened))
            return shortened
        cut = cut_at_boundary(shortened, self.max_chars)
        log.info("shorten retry still too long (%d characters); cut at a boundary with [...] (%d characters)",
                 len(shortened), len(cut))
        return cut

    def _complete(self, messages, timeout, purpose, on_usage, max_tokens=None):
        llm = self._resolve()
        timeout = min(self.timeout, timeout) if timeout else self.timeout
        budget = max_tokens or self.max_tokens
        kwargs = dict(max_tokens=budget, timeout=timeout, purpose=purpose)
        if self.model:
            kwargs["model"] = self.model
        if self.provider:
            kwargs["provider"] = self.provider
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="lynx-sum")
        future = pool.submit(lambda: llm.complete(messages, **kwargs))
        pool.shutdown(wait=False)  # never wait for a hung call
        try:
            result = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            raise TimeoutError("no answer within %g seconds" % timeout) from None
        if on_usage is not None:
            try:
                on_usage(result, sum(len(m["content"]) for m in messages))
            except Exception:  # logging must never fail the op
                log.warning("could not record the usage row of %s", purpose, exc_info=True)
        text = getattr(result, "text", None)
        if not isinstance(text, str) or not text.strip():
            raise NoTextError(_no_text_message(result, budget))
        return text.strip()
