# Ticket 1230 Result

All five items are done as five commits on `lynx-blocks` in `/home/mint/hermes_dev` (not pushed). There is no behaviour change:
the tests listed below pass before and after, and the plugin suite is identical (575 passed, 2 skipped).
The fork's changes to upstream-owned files are now hook lines. The "at most 25 changed lines" target is not met (see Deviations).

## Changes Made
Commits, oldest first, on top of the existing 4:
- `0575b18c48` Item 1: reverted the formatting noise. `agent_runtime_helpers.__all__` is one name per line again, and the blank line and the two docstrings in `hermes_cli/models.py` are restored. The `fast_mode.py` comment wording is back to upstream, so only the two functional `flex` entries remain.
- `c611a4a8f4` Item 2: Tool Search / engine-tools bridge.
  - `context_engine_tool_defs`, the `via_bridge` decision (`is_via_bridge`), the direct-call tip (`with_direct_tip`) and `engine_tool_kwargs` now live in `agent/tool_search_bridge.py`.
  - `DIRECT_TOOL_HINT`, `_direct_record` and `engine_tool_aliases` moved to the new `tools/deferral_engine.py`.
  - `agent/inline_tool_executors.py` is back to upstream.
  - `tools/deferral.py` keeps one-line hooks: the import, the `engine_tool_defs` parameter, the corpus line, `mark_direct(...)` and a describe branch.
- `9a2969280b` Item 3: new `agent/context_engine_hooks.py` holds `engine_display_usage` and `engine_prompt_parts` (the logging and guards that were in `context_breakdown.py` and `system_prompt.py`). `context_breakdown.py` is now 1 import + 1 changed line, and `system_prompt.py` is 1 import + 1 line. `ContextEngine.display_usage` and `system_prompt_block` stay in `agent/context_engine.py` as the plugin API.
- `79c4956ec5` Item 4: new `hermes_cli/openrouter_flex.py` holds the flex endpoint lookup and route gate, `flex_usage_cost`, `is_fast_tier` and `usage_service_tier`.
  - `models_reasoning_caps.py` now differs from upstream by one re-export line only.
  - The openrouter plugin's `get_usage_cost` is a 2-line delegate.
  - `turn_finalizer`, `session_local` (2 places) and `tui_gateway/server` use `usage_service_tier` / `is_fast_tier`, so they no longer carry a `!= 'flex'` literal.
  - `tests/agent/test_openrouter_flex.py` and `tests/tools/test_tool_search_engine_tools.py` import from the new modules.
- `d88970780f` Item 5: the flex section moved to the new page `apps/docs/content/en/user-guide/lynx-blocks.md`. `configuring-models.md` is back to upstream, and `configuration.mdx` keeps one link line.

## Testing
Run with the test-environment venv (`gen-0dca...`), `PYTHONPATH=/home/mint/hermes_dev`:
- Baseline before any change: 424 passed, 8 skipped for `test_context_breakdown`, `test_openrouter_flex`, `test_tool_search_engine_tools`, plus related `tests/agent` and `tests/tools` (context engine, fast mode, ultrafast, system prompt, turn finalizer, inline executors, tool executor, tool search, deferral, calls) and `tests/hermes_cli` / `tests/gateway` fast and service-tier tests. After item 5: identical, 424 passed, 8 skipped.
- Extra after the refactor: 177 passed (connector batches, scope gate, mcp parked tools, browser vault, session_local, regional tier, usage pricing, reasoning caps) and 82 passed (tui_gateway fast, usage pricing). I did not run these before the refactor, so they have no baseline.
- Plugin suite `hermes_plugin/lynx_blocks/tests`: 575 passed, 2 skipped, both before and after.
- `scripts/check --only health` (the file-line ratchet the pre-push hook runs): 0 blocking at HEAD. Intermediate commits `0575b18c48`, `c611a4a8f4` and `9a2969280b` still trip FILE_LINES on `models.py` or `agent_runtime_helpers.py`, because the noise revert comes first as the ticket requires. If the pre-push hook judges each commit, squash those commits first. The ruff pre-commit hook passed on every commit.
- Scratch rebase of all 9 commits onto the current `upstream/main` in a temporary worktree (since removed): clean, no conflicts. The three key test files pass on the rebased tree (33 passed).
- Import smoke of `tui_gateway.server`, `gateway.session_local`, `agent.tool_executor` and the other hooked modules passes.
- Not done: the live gateway/CLI smoke ("ask for FLD through tool_call"). I was told not to restart the gateway or tmux Hermes, so the owner should run it.

## Before / After diff stats
`git diff --numstat upstream/main...HEAD -- ':!tests' ':!apps'`, existing upstream files only (+/-):

| File | Before | After |
|---|---|---|
| `agent/tool_executor.py` | 23 / 78 | 11 / 77 |
| `agent/agent_runtime_helpers.py` | 11 / 26 (reflowed `__all__`) | 2 / 2 |
| `tools/deferral.py` | 35 / 5 | 12 / 5 |
| `tools/calls.py` | 11 / 6 | 5 / 5 |
| `agent/context_breakdown.py` | 29 / 2 | 2 / 1 |
| `agent/system_prompt.py` | 9 / 0 | 2 / 0 |
| `agent/inline_tool_executors.py` | 9 / 0 | 0 |
| `hermes_cli/models_reasoning_caps.py` | 81 / 0 | 2 / 0 |
| `hermes_cli/models.py` | 6 / 6 | 3 / 3 |
| `plugins/model-providers/openrouter/__init__.py` | 16 / 0 | 4 / 0 |
| `agent/turn_finalizer.py` | 3 / 2 | 2 / 3 |
| `gateway/session_local.py` | 2 / 2 | 4 / 4 |
| `tui_gateway/server.py` | 1 / 1 | 2 / 2 |
| `agent/fast_mode.py` | 4 / 4 | 2 / 2 |
| `agent/context_engine.py` (excluded, plugin API) | 15 / 0 | 15 / 0 |

Whole range (excluding tests and apps): before 16 files, +352/-132 (measured at `a9ceb02e05`). After 18 files, +402/-99, of which 3 are new files, `agent/context_engine_hooks.py`, `hermes_cli/openrouter_flex.py` and `tools/deferral_engine.py`.
Docs: before +17/-2 in 2 files; after +2 in 1 existing file, plus the new `lynx-blocks.md`.

## Notes
Deviations and choices (the lowest-risk alternative each time):
- **Changed-line target.** Existing upstream files carry about 50 added lines. `tool_executor.py` still carries -77. Those are the `_tool_search_scoped_names`, `_canonical_tool_name` and `_unwrap_tool_search_call` functions that commit `a9ceb02e05` moved to `tool_search_bridge.py`. `tool_executor.py` has about 4 lines of headroom under the file-line ratchet, so moving them back would fail the guard. It is one contiguous deletion and conflicts only if upstream edits those functions. Without it, tool_executor's hooks are 11 lines.
- **Ticket premise was wrong.** `hermes_cli/models_reasoning_caps.py` is an upstream file (the +81 was our addition to it), not a new file. The flex code now lives in `hermes_cli/openrouter_flex.py`, and `models_reasoning_caps.py` has one re-export line.
- **`engine_tool_defs` plumbing** (item 2): I kept the keyword through `handle_function_call` and `_dispatch_bridge_tool` rather than a per-turn contextvar. The concurrent tool path runs in executor threads that would not inherit a contextvar, so a contextvar could change behaviour. `invoke_tool` still passes the engine defs (dropping the duplicate there would change the concurrent path). It now does so through `handle_function_call_with_engine_tools`, so `agent_runtime_helpers.py` does not grow.
- **`deferral.py` is wrapped from inside, not from outside.** Wrapping `dispatch_tool_search` and post-processing its JSON would change ranking and limits. The engine entries must join the search corpus, so `deferral.py` keeps about 12 lines of hooks.
- **`via_bridge` fields** stay on `_ToolCallRef` and `_ParsedCall`. The tests and the sequential dispatch rely on them, and a side channel would be riskier.
- **`flex` stays in `STATIC_TIERS` and `SERVICE_TIER_WORDS`** (item 4). `run_turn_prepare`, `session_tui_config`, `session_worker_construct`, the CLI mixin, `delegation` and `subagents.tuning` all read `STATIC_TIERS` and must still accept flex. The sites no longer carry a `!= 'flex'` literal, but each still gets one changed import line.
- **File-line guard.** I satisfied it without reformatting: `agent_runtime_helpers.py` stays at +0 lines, and `models.py` collapses the 3-line `models_reasoning_caps` import it had to edit anyway into one line (net 0). That is why `models_reasoning_caps.py` re-exports `openrouter_flex_overrides`.
- **Docs.** The new page is not registered in `apps/docs/src/lib/navigation-data.ts`, to avoid another upstream edit. It is reachable through the link in `configuration.mdx`.
- Not touched: the plugin, `~/.hermes_dev` config and the running gateway. Nothing pushed, and the ticket is not closed.
