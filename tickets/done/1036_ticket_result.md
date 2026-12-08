# Ticket 1036 Result

[Summary]
Abstracts of large leaves are now kept within a hard limit (`abstract.max_chars`, default 1500, the same hard limit as
stub texts; the target of 1000 stays in the prompt). The prompt is stricter and the user message states the limit and the
block's size. An answer above the hard limit gets one shorten retry that sends only the too-long abstract (target 1000);
if it is still too long (or the retry fails), it is cut at a sentence or line boundary and ` [...]` is appended. On a no-text
failure (reasoning used the whole budget) the next try of the same block uses twice the budget, capped at 16000. Usage rows
are written for every call, including the shorten retry and the failed calls (source `abstract`). Existing abstract blocks
are untouched (append-only); only new abstracts follow the new rules.

## Changes Made
- hermes_plugin/lynx_blocks/summariser.py: stricter ABSTRACT_SYSTEM_PROMPT (1000 target, hard limit stated in the request);
  build_abstract_messages(text, max_chars, target) states the limit and the block's size in the user message;
  new build_shorten_messages (the too-long abstract alone, not the block); new cut_at_boundary (sentence/line boundary,
  appends ` [...]`, result at most the limit); new NoTextError(ValueError) raised on empty answers (message unchanged,
  still names the budget / finish_reason=length); LlmSummariser takes max_chars (default from abstract.max_chars) and
  abstract(..., max_tokens=...) overrides the per-call budget; abstract() runs the one shorten retry after an overlong
  answer and falls back to cutting (logs each path taken); both calls record usage (source abstract).
- hermes_plugin/lynx_blocks/abstracts.py: the worker tracks consecutive no-text failures per leaf (self._no_text) and
  passes a doubled budget (base * 2**failures, cap NO_TEXT_BUDGET_CAP = 16000) on the next try, only to abstracters that
  accept a max_tokens kwarg (inspect-based, backwards compatible with existing fakes); StubAbstracter accepts and ignores
  max_tokens; failure tuples carry a no_text marker (NoTextError); no_text count resets on success; MAX_FAILURES unchanged.
- hermes_plugin/lynx_blocks/settings.py: new setting abstract.max_chars (default 1500, env LYNX_BLOCKS_ABSTRACT_MAX_CHARS,
  validated as positive int).
- hermes_plugin/lynx_blocks/context_ops_tool.py: EngineConfig exposes abstract_max_chars (default, refresh).
- hermes_plugin/lynx_blocks/engine.py: the abstract LlmSummariser is created with max_chars from the config.
- hermes_plugin/lynx_blocks/config.example.yaml and CONTRIBUTING.md: document abstract.max_chars (default 1500, env override,
  shorten retry / cut behaviour) and the doubled budget (cap 16000).
- Tests: new tests in tests/test_abstracts.py (too long -> shorten retry succeeds and logs usage for both calls; still too
  long -> cut at a sentence boundary with ` [...]` and <= 1500 chars; shorten retry that fails falls back to cutting; no text
  -> next tries use 4000/8000/16000 with usage rows for all three calls; settings default/file/env/invalid for max_chars;
  cut_at_boundary unit test). One expectation in tests/test_notices.py updated from ValueError to NoTextError (subclass).

## Testing
- Pure suite: /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q
  -> 327 passed, 8 skipped in 19.10s (before the final test-only fixes: 324 passed / 3 failed, all fixed).
- Hermes-env suite: cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh
  /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q
  -> exit=0; "=== Summary: 24 files, 396 tests passed, 0 failed (100% complete) in 57.1s (12 workers) ==="

## Notes
- Not committed (per ticket rules). The pre-existing untracked path .claude/skills/tmux-communication/ is not mine.
- abstract.max_chars is enforced inside LlmSummariser.abstract, so injected abstracters that bypass LlmSummariser are not
  length-checked by the worker; the stub and the engine path are covered.
- A no-text failure of the shorten retry falls back to cutting the original overlong answer (usage row for the failed call
  is still written); the leaf is then stored as cut rather than failed.
- With RETRY_SECONDS = 0 (tests) the worker retries within one poked run; in production the back-off spreads the tries and
  the doubled budget applies to the next try of the same block in the same process.

## Live check (main agent, 22:07-22:09)
After restarting the dev Hermes with the new code: block 841 (6455 chars) first came back with 3042 characters, the
shorten retry brought it to 1448. Block 860 (18 499 chars) came back with 1832; the shorten retry hit the 4000-token
budget with no text, so the answer was cut at a boundary to 1376 characters. Two abstracts of 3523 and 2767
characters at 22:07:22-26 still came from the old process before it stopped. 39 large leaves are still waiting for
abstracts; the worker does them while a session is active.
