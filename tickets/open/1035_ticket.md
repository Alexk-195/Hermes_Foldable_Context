# Ticket 1035: Abstracts and SUM fail with Inkling 2 Small ("the model returned no text")

Sub-ticket of 1030. Found in the run of 1032-1034 on Inkling 2 Small (DB
`~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`): 33 leaves have >= 5000 characters, but only 2 abstracts were
written. The dev log `/home/mint/.hermes_dev/logs/agent.log` shows 62 failures
`lynx_blocks.abstracts: abstract of block N failed (k of 3 tries): ValueError: the model returned no text`, while
`plugin_llm.complete ... purpose=lynx_blocks.abstract tokens=2917` shows the call was made and paid for.

Hypothesis (verify first, do not assume): Inkling 2 Small has **mandatory reasoning** (default effort `high`,
OpenRouter `reasoning.mandatory: true`), and the abstract call has `max_tokens: 500` (`abstract.max_tokens`), so the
reasoning uses up the whole budget and no answer text is left. SUM (`sum.max_tokens` 2000) and the emergency summaries
(1024) go through the same path and may fail the same way. The 2 successful abstracts are short (84 and 857 chars).

## Tasks
- Reproduce with one direct call through the same path the plugin uses (`ctx.llm.complete`, see `summariser.py`,
  `abstracts.py`, Hermes `agent/plugin_llm.py` in `/home/mint/hermes_dev`, read-only) or a small script with a mocked
  response; check in the OpenRouter response / Hermes log how many reasoning vs. content tokens came back.
- Fix in the plugin, not in Hermes:
  - Pass a low reasoning effort for plugin calls if `ctx.llm.complete` supports it (check its signature and the
    `extra_body`/`reasoning` handling); `minimal` is the lowest effort Inkling accepts (no `none`).
  - If that is not possible, raise `max_tokens` so reasoning plus answer fit, and make the default safe for reasoning
    models (settings `abstract.max_tokens`, `sum.max_tokens`); document why in `config.example.yaml`.
  - Distinguish "no text because the budget ran out" (`finish_reason == "length"` with empty content) in the log
    message, so the next failure is obvious.
- Tests with a fake LLM that returns empty content and `finish_reason: length` the first time.
- Note in the result how many abstracts succeed after the fix (restart of the dev Hermes is done by the main agent).

## Acceptance Criteria
- [ ] Cause verified and written into the result
- [ ] Abstract and SUM calls return text with Inkling 2 Small
- [ ] Clear log message for an exhausted budget; tests green in both suites
