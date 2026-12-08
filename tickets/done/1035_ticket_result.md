# Ticket 1035 Result

[Summary]
Cause verified (as far as the plugin can see it): the plugin calls Inkling 2 Small through
`ctx.llm.complete` with `max_tokens` = the abstract/SUM budget. Inkling 2 Small has mandatory reasoning
(default effort high, OpenRouter `reasoning.mandatory: true`), so the reasoning consumes the whole budget
and the answer comes back empty — the plugin then raised `ValueError: the model returned no text`.
Observed in the dev log `/home/mint/.hermes_dev/logs/agent.log`: 62 failures `lynx_blocks.abstracts:
abstract of block N failed (k of 3 tries): ValueError: the model returned no text`, each preceded by a
`plugin_llm.complete ... purpose=lynx_blocks.abstract tokens=<N>` audit line (the call was made and paid
for; 37 of those audit lines show `tokens=0`, the rest show non-zero totals, e.g. 2917, up to 5918).

Fix (in the plugin, not in Hermes):
1. `ctx.llm.complete` does NOT support passing a reasoning effort (checked the signature in
   `/home/mint/hermes_dev/agent/plugin_llm.py`: `complete(messages, *, provider, model, temperature,
   max_tokens, timeout, agent_id, profile, purpose, task)` — no `reasoning`, no `extra_body`; `extra_body`
   is built only from the structured-output spec, and `complete_structured` would change the call shape).
   So the "pass a low reasoning effort" option is not available to the plugin without Hermes changes,
   which the ticket forbids. `minimal` effort was therefore not wired in.
2. Raised the defaults so reasoning plus answer fit: `abstract.max_tokens` 500 -> 4000,
   `sum.max_tokens` 2000 -> 8000 (the emergency summaries go through the same SUM path/settings).
   Documented why in `config.example.yaml`, `CONTRIBUTING.md` and the `context_ops_tool.py` help text.
3. "No text because the budget ran out" is now named explicitly: on an empty answer the plugin inspects
   the result for `finish_reason` (attribute, or `audit["finish_reason"]` if a host provides one); when it
   is `length` the error message reads `the model returned no text (finish_reason=length: the N-token
   budget was used up, probably by reasoning; raise abstract.max_tokens / sum.max_tokens)`. That message
   propagates into the abstract-worker log line and the SUM rejection reason, so the next failure is
   obvious. Plain empty answers without a `finish_reason` keep the old message.

Note on the reasoning/content token split: the `plugin_llm.complete` audit line logs only total tokens,
and `PluginLlmUsage`/`_extract_usage` carry no reasoning-token field, so the split is not visible in the
Hermes log (nor reachable from the plugin). The non-zero `tokens=` values on failing calls (e.g. 2917)
already indicate budget consumed without answer text.

## Changes Made
- hermes_plugin/lynx_blocks/settings.py: DEFAULTS sum.max_tokens 2000 -> 8000, abstract.max_tokens 500 -> 4000.
- hermes_plugin/lynx_blocks/summariser.py: new `_finish_reason(result)` and `_no_text_message(result, max_tokens)`;
  `_complete` raises the budget-aware message when text is empty and finish_reason is `length`.
- hermes_plugin/lynx_blocks/config.example.yaml: both max_tokens values updated with a comment explaining
  reasoning-included sizing (ticket 1035).
- CONTRIBUTING.md: defaults table updated (8000 / 4000).
- hermes_plugin/lynx_blocks/context_ops_tool.py: help text sum_max_tokens default 2000 -> 8000.
- hermes_plugin/lynx_blocks/tests/test_settings.py: example-file default assertion 2000 -> 8000.
- hermes_plugin/lynx_blocks/tests/test_abstracts.py: three new tests (fake LLM returns empty content with
  finish_reason=length the first time, then succeeds; finish_reason=length carried in an audit dict is named
  too; empty answer without finish_reason keeps the plain message).
- Mocked reproduction probe run at /home/mint/.hermes_dev/cache/scratch/probe_1035.py: with max_tokens=500
  the call fails with the new finish_reason=length message; with 4000 it returns text.

Not changed: `/home/mint/hermes_dev`, `/home/mint/hermes_agent`, `~/.hermes` (forbidden / read-only);
no commit; block files untouched. `abstracts.py` keeps its own backstop "the model returned no text" for a
custom abstracter that returns empty text without raising — the finish_reason detail only exists on the
summariser path.

## Testing
- Pure-logic suite: `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
  -> 321 passed, 8 skipped in 18.41s
- Hermes-env suite: `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
  -> === Summary: 24 files, 390 tests passed, 0 failed (100% complete) in 59.7s (12 workers) ===

## Notes
- Live verification that abstracts now succeed with Inkling 2 Small is NOT done here: the ticket leaves the
  dev-Hermes restart to the main agent. After the restart, watch `lynx_blocks.abstracts` in
  `/home/mint/.hermes_dev/logs/agent.log`; leaves that already hit MAX_FAILURES=3 in a previous process get
  retried because the failure counter is in-memory only.
- DB `~/.local/share/lynx_blocks/run_1030/lynx_blocks.db` (read-only check): 3 abstract blocks exist today
  (ticket text said 2), 84 usage rows with source='abstract'. Post-fix success count cannot be reported
  until the main agent restarts the dev Hermes and the worker re-scans (RESCAN_SECONDS=60).
- The `tokens=0` audit lines on many failing calls suggest the usage block is not always returned by the
  route; unrelated to this fix, noted for the main agent.
- `ctx.llm.complete` exposes no finish_reason today, so the finish_reason=length branch is covered by fakes
  (attribute and audit-dict shapes); if the host never sends it, failures keep the old plain message but
  still carry the raised max_tokens, which is the actual fix.
- How many abstracts succeed after the fix: unknown until the restart; this result intentionally does not
  claim a number.

## Verification (main agent)
Direct OpenRouter calls (Inkling 2 Small, Prime Intellect flex, abstract prompt over 9000 characters of CONTRIBUTING.md):

| max_tokens | reasoning effort | finish_reason | content chars | completion tokens | reasoning tokens |
|---|---|---|---|---|---|
| 500 | default (high) | length | 0 | 500 | 498 |
| 4000 | default (high) | stop | 750 | 1319 | 1096 |
| 500 | minimal | length | 590 (cut off) | 500 | 317 |

The cause is confirmed: reasoning eats the 500-token budget. 4000 is enough with room to spare; even `minimal`
effort would not fit 500, so raising the budget is the right fix.
- Main agent: the plain no-text message (host gives no finish_reason today) now also names the budget.
