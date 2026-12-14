# Ticket 1230: Move our Hermes changes into separate files to shrink the diff against upstream

Our fork (`/home/mint/hermes_dev`, branch `lynx-blocks`) is 4 commits ahead of `upstream/main`:
21 files, +683/-134 lines, of which about 520 added lines are already in new files or tests.
Every edit to a file Hermes owns is a future merge conflict, so the aim is that each existing file keeps
at most one or two lines of hook (an import and a call), and the logic lives in files only we touch.
Measured with `git diff --stat upstream/main...HEAD`.

Analysis of the current diff, by feature (commits 4472b01927 flex, 9d2b4a980c Tool Search bridge,
92175f5336 display_usage, a9ceb02e05 split helpers):

## Suggested refactorings (most value first)

1. **Pure noise in existing files: revert it (about 60 changed lines, zero risk).**
   - `agent/agent_runtime_helpers.py`: the `__all__` list was reflowed (-24/+8). Restore the one-name-per-line list.
   - `hermes_cli/models.py`: a blank line was deleted in `model_supports_ultrafast`; the docstrings of
     `resolve_fast_mode_overrides` and `_model_dedup_key` were rewritten (done to satisfy the line guards).
   - `agent/fast_mode.py`: comment rewrap.
   Keep only the functional changes. If the pre-push file-line guard complains, the real fix is item 2/3, not reformatting.

2. **Tool Search / engine-tools bridge: one new module instead of edits in five files.**
   Already partly done (`agent/tool_search_bridge.py`, 97 lines). Remaining edits in existing files:
   - `agent/tool_executor.py` (+101/-?): `via_bridge` field on `_ToolCallRef` and `_ParsedCall`, the `_with_direct_tip`
     helper, the changed `_parse_tool_call` and the `engine_defs` keyword. Move `_with_direct_tip` and the `via_bridge` decision
     (`is_via_bridge(agent, name, original_name, parse_error, scope_block)`) into `tool_search_bridge.py`; keep one call each in `_parse_tool_call` and `_resolve_sequential_dispatch`.
     Consider carrying `via_bridge` in the existing `middleware_trace`/`ParsedCall` extras to avoid new dataclass fields in upstream classes.
   - `agent/agent_runtime_helpers.py`, `agent/tool_executor.py`, `tools/calls.py`: the `engine_tool_defs` keyword is threaded through
     `invoke_tool`, `_resolve_sequential_dispatch`, `handle_function_call`, `_dispatch_bridge_tool`. Replace it with a lookup the bridge does itself
     (e.g. `tool_search_bridge.engine_tool_defs_for(agent)` stored in a contextvar set once per turn, or resolved from the `agent` already
     available in the callers) so `tools/calls.py` signatures stay untouched. Alternative if the parameter is kept: pass it only in the one place and drop the duplicate in `invoke_tool`.
   - `tools/deferral.py` (+40): move `DIRECT_TOOL_HINT`, `_direct_record`, `engine_tool_aliases` into `tool_search_bridge.py` (or `tools/deferral_engine.py`);
     `dispatch_tool_search` / `dispatch_tool_describe` keep a single wrapper call that merges the engine entries. Prefer wrapping from outside
     (`tool_search_bridge.search_with_engine_tools(...)` calling `dispatch_tool_search`, and post-processing the JSON) so `deferral.py` is not edited at all.
   - `agent/inline_tool_executors.py`: move `context_engine_tool_defs` to `tool_search_bridge.py` (it is not an inline executor).

3. **Context engine hooks: keep the two ABC methods, move the rendering.**
   - `agent/context_engine.py` (+15: `display_usage`, `system_prompt_block`): unavoidable as an extension point (this is the plugin API),
     but they should be the whole footprint. Propose both upstream as a small PR; if rejected, they stay as is.
   - `agent/context_breakdown.py` (+31): move `_engine_display_usage` and the `logging` import into a new `agent/context_engine_hooks.py`
     (together with the `system_prompt_block` guard from `agent/system_prompt.py`). Leave one line in `compute_session_context_breakdown`
     (`reading = engine_display_usage(comp, messages) or ...`) and one in `_memory_parts` (`parts += engine_prompt_parts(agent)`).

4. **OpenRouter flex tier: gather into one provider-side module.**
   - Already new: `hermes_cli/models_reasoning_caps.py` (+81, holds `openrouter_flex_overrides`). Rename or add `hermes_cli/openrouter_flex.py`
     so the name says what it is, and also host `get_usage_cost` logic (now +16 in `plugins/model-providers/openrouter/__init__.py`;
     keep a 1-line delegate there) and the `is_flex`/`fast_applies` helpers.
   - Four sites repeat "flex is not fast": `gateway/session_local.py` (2 places), `tui_gateway/server.py` (1), `hermes_cli/models.py` (1 branch).
     Introduce `agent.fast_mode.is_fast_tier(tier)` (or a new `FAST_TIERS = STATIC_TIERS - {"flex"}` in a new module) and use it in those lines,
     so a later tier needs one edit and the sites carry no `!= 'flex'` literal. Better: keep `flex` out of `STATIC_TIERS` and add a second set
     `OTHER_STATIC_TIERS` in our module, so upstream code that tests `STATIC_TIERS` needs no change at all (check the readers of `STATIC_TIERS` and
     `SERVICE_TIER_WORDS` first, flex must still parse in `/fast` and `agent.service_tier`).
   - `agent/turn_finalizer.py` (+5/-2): read the tier through one helper `usage_service_tier(agent)` placed in our module.

5. **Docs and tests.** `apps/docs/.../configuration.mdx` (+17) and `configuring-models.md` should move to one new page
   (`apps/docs/content/en/user-guide/lynx-blocks.md`, linked from the existing page by one line). Tests are already in new files; keep it so.

## Expected result
Edits in existing Hermes files shrink from 15 files / about 140 touched lines to about 12 files / 25 lines
(one import + one call per hook), and the 4 commits become rebase-friendly. Estimate: 1 day, refactoring only, no behaviour change.

## Acceptance Criteria
- [ ] `git diff --stat upstream/main...HEAD -- ':!tests' ':!apps'` shows at most 25 changed lines in files that exist upstream
      (excluding `agent/context_engine.py`, the plugin API).
- [x] Item 1 reverted first (own commit), then items 2 to 5, each its own commit.
- [x] No behaviour change: the full Hermes tests for `tests/agent/test_context_breakdown.py`, `test_openrouter_flex.py`,
      `tests/tools/test_tool_search_engine_tools.py` and the plugin suite (`hermes_plugin/lynx_blocks/tests`) pass before and after.
- [x] The pre-push file-line guards pass without reformatting upstream code.
- [x] After the rebase onto the current `upstream/main`, no conflict in the hook lines of the 4 commits (try `git rebase upstream/main` on a scratch branch).
- [ ] Gateway and CLI start and the model still sees `Tool Search` engine hints (smoke: ask for a `FLD` through `tool_call`).

## Notes
- Measured against `upstream/main...HEAD`; the commit `a9ceb02e05` (split helpers for the pre-push line guards) already moved
  `tool_search_bridge.py` out of `tool_executor.py`, this ticket continues in that direction.
- Do not change the plugin, only Hermes. Hermes dev install: `/home/mint/hermes_dev`, branch `lynx-blocks`; remember the
  dev Python 3.14 environment for tests (see the plugin README).
- Open question for the owner: propose `display_usage`, `system_prompt_block` and the engine-tools-in-Tool-Search change upstream as PRs;
  if accepted, items 2 and 3 become unnecessary.

## Related Tickets
- Related: #1150 to #1220 (plugin side of the same features)
