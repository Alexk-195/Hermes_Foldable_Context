# Ticket 1017 Result

The lynx_blocks plugin now tells the model when to clean up and runs the real SUMMARIZE call. A cleanup notice (fill level, largest foldable
blocks, `context_ops` syntax) is given exactly once per crossing of the cleanup line, at turn start through `pre_llm_call` and inside a tool loop
through `transform_tool_result`; the "already notified" state is a database table. SUM goes through `ctx.llm.complete` with a prompt, optional
model, timeout and its own `usage` row; any failure rejects the op. Checked with the dev Hermes in tmux: a notice fired, the model reacted with
`context_ops` (two FLD), and one real SUM was applied.

## Changes Made
- `hermes_plugin/lynx_blocks/notices.py` (new, pure): `fill_tokens` (real `prompt_tokens` + own estimate), `overhead_tokens`, `observe` (re-arm),
  `check_notice` (decide + record), `candidates` (largest foldable units from the database), `build_notice`.
- `hooks.py` (new, pure): `LynxHooks.pre_llm_call` and `.transform_tool_result` (stateless, one connection per thread), `make_hooks`.
- `summariser.py` (new, pure): `SUM_SYSTEM_PROMPT`, `build_messages`, `LlmSummariser` (calls `llm.complete`, worker-thread timeout, usage callback; raises on error, timeout, empty text).
- `tree_store.py`: table `notices` (append-only, in `TABLES`), `usage` columns `window_tokens`, `op_id`, `source` (added to an existing database by `_init_schema`),
  `log_usage(..., window_tokens, op_id, source)`, `last_usage` (only `source='main'`), `last_window`, `last_notice`, `add_notice(only_after=...)` (compare-and-insert in one transaction).
- `engine.py`: `llm` constructor argument, `llm_handle()`, `_sum_summariser()` (injected one, else `LlmSummariser`), `_record_sum_usage`, `_observe()` after each response and each `context_ops` call; usage rows carry window and op ID; own size uses `chars_per_token` and the corrected overhead.
- `__init__.py`: `register(ctx)` passes `ctx.llm` to the engine and registers both hooks. `plugin.yaml`: `provides_hooks` gains `transform_tool_result`.
- `context_ops_tool.py`: new `EngineConfig` fields `chars_per_token`, `sum_model`, `sum_provider`, `sum_timeout`, `sum_max_tokens` (+ env vars); tool description tells the model not to write block IDs at the start of its replies; `fill_line` takes `chars_per_token`.
- `message_blocks.py`: `strip_echo` (leaf text of assistant rows and rendering).
- Tests: `tests/test_notices.py` (22, pure), `tests/test_notices_hermes.py` (10, Hermes), additions in `test_tree_store.py` (notices trigger, migration), `test_compaction_engine.py` (overhead semantics).
- Dev config `/home/mint/.hermes_dev/config.yaml`: `plugins.enabled` gained `lynx_blocks` (rest unchanged; backup `/home/mint/.hermes_dev/config.yaml.bak_1017`).
- `tickets/open/1010_ticket.md` updated (decision 6, point 4, SUMMARIZE, Notes); `1017_ticket.md` criteria ticked.

## Testing
Pure tests in this repo: `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q` gives `193 passed, 4 skipped in 7.15s`.

Whole suite incl. Hermes-importing tests (command from 1015_ticket_result.md, all files of the directory):
`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev PYTHONPATH=/home/mint/hermes_dev <venv python> -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests/ -q -p no:cacheprovider` gives `240 passed in 50.64s`
(`test_notices_hermes.py` alone: `10 passed in 1.19s`). `conftest.py` still replaces `HERMES_HOME` with a temp dir and `LYNX_BLOCKS_DB` per test; the dev home is not touched by tests.

Acceptance criteria:
- Once per crossing, turn start and tool loop: `test_notice_at_turn_start_once_per_crossing`, `test_notice_in_a_tool_loop_appends_to_the_new_result_only`, `test_turn_start_notice_is_not_repeated_in_the_loop`,
  `test_state_comes_from_the_database_not_from_the_instance`, `test_two_instances_racing_notify_once` (4 threads, one notice), and through the real Hermes entry points
  `test_notice_at_turn_start_through_the_hermes_collector_once` (`_collect_pre_llm_call_context`), `test_notice_in_a_tool_loop_through_the_hermes_transform_hook` (`_apply_transform_tool_result_hook`),
  `test_engine_rearms_after_a_fold_and_notifies_the_next_crossing`, `test_update_from_response_rearms_on_real_tokens_and_logs_window`.
- Injection does not change sent bytes: `test_injection_never_changes_bytes_already_sent` (earlier request is a byte-identical prefix of the next one; the later renderings keep the notice bytes), `test_turn_start_notice_extends_only_the_current_user_message`.
- SUM: fake `ctx.llm` success (prompt, model/timeout/max_tokens passed, usage row `source='sum'`), failure (`RuntimeError`, `PermissionError` = trust refusal), timeout (hung call, op rejected in < 2.5 s), empty answer, no llm, summary longer than sources,
  runs outside the write lock (another connection takes `BEGIN IMMEDIATE` during the call), through the engine, `llm_handle` through `get_plugin_context_engine`.

## Notes
### Decisions
1. **Tool-loop injection is a `transform_tool_result` hook.** The ticket named "append to the newest not yet persisted tool result like `_maybe_inject_iteration_budget_warning`". No engine hook runs between a tool's return and the flush that persists its row, and `select_context`
   only sees rows already stamped durable, so the only place to extend a not yet persisted result is `transform_tool_result` (runs "after `post_tool_call`, before the result enters context", i.e. at the moment the budget warning is applied). Same effect: `"\n\n" + notice` appended to the new row, nothing sent or persisted changes. `context_ops` results are skipped (they report the fill).
2. **ctx.llm path.** `register(ctx)` runs twice: the context-engine loader passes a collector (no `llm`, no-op `register_hook`; its engine is the one agents use), the general plugin system (`plugins.enabled: [lynx_blocks]`, `plugin.yaml`) passes the real context and registers a second engine holding `ctx.llm`.
   The agent's engine finds it with `hermes_cli.plugins.get_plugin_context_engine()` (`llm_handle()`). Without the `plugins.enabled` entry there are no hooks and SUM is rejected with "no ctx.llm available (enable the plugin: plugins.enabled: [lynx_blocks] ...)". A model override additionally needs `plugins.entries.lynx_blocks.llm.allow_model_override: true` (fail-closed trust gate); the default (main model) needs nothing.
3. **Fill level.** `real` (last usage row's `prompt_tokens` + characters the caller says were added) while no op was written since that request (the usage row stores the op ID), else `own` = frontier characters / `chars_per_token` + overhead. Overhead = `prompt_tokens` minus the estimated frontier of the same request.
   This replaces the 1016 formula (`prompt_tokens - rendered_size/4`): `rendered_size` includes the system prompt, so the old overhead lacked it and the own size came out about 7k tokens too low in the manual check (false re-arm, second notice for one crossing). `engine._overhead_tokens` uses the new one too, so `should_compress` and the emergency ladder are now correct as well; `test_fold_aware_size_counts_the_overhead_the_provider_measured` was adapted. Old usage rows (no op ID) fall back to the old formula.
   `chars_per_token` (default 4) applies to fill level, notices, `context_ops` report and the own size; the emergency ladder of `compress()` keeps its internal 4.
4. **Once per crossing, state in the database.** Table `notices`: newest row `notice` (given) or `rearm` (fill seen below the line since). A notice is written compare-and-insert against the newest row id in one write transaction, so concurrent instances notify once. Only reliable observations re-arm
   (engine: after each response with the real `prompt_tokens`, after each `context_ops` call with the own size); the hooks never do, because inside a tool loop their estimate misses unregistered results of the same step and would notify twice.
5. **Window.** The hooks have no access to the engine, so the window is stored with each usage row (`usage.window_tokens`). A session therefore gets its first notice after its first API call (a first-turn tool loop is covered). `cleanup_fraction` 0 switches notices off.
6. **Candidates from the database.** The tool-loop hook has no message list, so protection is approximated (newest `keep_users + 1` user leaves; newest `keep_pairs` tool pairs after the newest user leaf); a tool call and its results are one unit, listed as `B-a,B-b` with `call -> result` first lines. `context_ops` checks the real protection when ops arrive. The notice text asks for one `context_ops` call before carrying on (a softer first wording was ignored by the cheap test model).
7. **Echo stripping, safe version.** `strip_echo` removes leading `[B-x]` tags only when the ID has a valid check character, only at the very start of an assistant text, and also in a first text part and the first Anthropic text block. It is applied to the stored leaf text and in rendering (so a visible leaf shows exactly one prefix); the Hermes row itself is never changed. Tool description and notice both say not to write block IDs at the start of replies.
   The model still echoed `[B-xx] ok` in the manual check, so the stripping is needed. For a session whose rows were echoed before this change the rendered bytes change once (a one-time cache miss).
8. **SUM details.** Prompt keeps decisions and reasons, paths, identifiers, commands, error messages (quoted), numbers, user requests, open points; invents nothing; background (`c=`) blocks are marked read only. No `temperature` is sent (some models reject it). `max_tokens` 2000 default. The timeout is also enforced by a worker thread (a hung provider call is abandoned, its result dropped).
   A failed call writes no usage row. SUM usage rows have `source='sum'`, input tokens in `prompt_tokens`, cache numbers, input characters in `rendered_size`; `last_usage` ignores them. The emergency `compress()` does not use SUM.

### Manual check (dev Hermes, tmux `hermes`, `LYNX_BLOCKS_CLEANUP_FRACTION` lowered)
Window 1.05 M tokens, system prompt + tools about 14.9k tokens per request, cache hit about 90 % after the first call. Lines used: 0.005 (5.25k) and 0.01533 (16.1k). Findings:
- **Tool-loop notice** (line 0.005): fired once on the first `read_file` result (`notices` row place `tool_loop`), not repeated; the model finished the task without reacting (everything was protected: "No foldable blocks"; the first wording was soft).
- **Turn-start notice and reaction** (line 0.01533, two small reads, then a turn with 4.5k characters of filler): notice at turn start (fill 16700 of line 16096), the model called `context_ops` with two FLD ops (`FLD B-2W,B-3T prior read_file on README returned first three lines`, `FLD B-4R acknowledged ok`), then `rearm` was recorded.
  A repeat run with the final wording: notice once at turn start, the cheap model (gpt-6-luna) did not call `context_ops` this time and, correctly, no second notice followed (this run is after the overhead fix).
- **Real SUM**: asked explicitly for `SUM r=B-6M..B-7J ...`; `ops` row `SUM ... main_llm applied`, a `usage` row `source='sum'` (360 input tokens, 1397 characters), the summary shown with `[sources: ...]`, the model quoted it correctly.
- **Bugs found and fixed during the check:** the own-size overhead (decision 3); a reused block directory of an older run made the engine raise "block file exists already" (my setup mistake, not a code bug; a fresh directory fixed it).
- **Gotcha:** the dev CLI starts a background `hermes_cli.main ... gateway run` process that keeps the environment of the first start; `LYNX_BLOCKS_*` variables only change after exiting the CLI and killing that dev gateway (checked by `HERMES_HOME=/home/mint/.hermes_dev` in its environ). Done after each run; none left running.
- **Cost:** about 24 provider calls in total over four starts (about 15 to 17k prompt tokens each, mostly cached), of which 1 was the SUM call (360 input tokens). Hermes exited, the tmux pane is cleared at a shell prompt, the Hermes worktree has no changes.

### Open points / for later tickets
- A model may ignore a notice (seen once with gpt-6-luna); there is no escalation by design (once per crossing). 1018 can measure how often a notice leads to a `context_ops` call.
- Foldable candidates are approximate; injected user rows (skills, `/steer`) count as user leaves in the notice only.
- Real figure and own estimate both lag by rows not yet registered (the previous reply at turn start; earlier results of the same parallel tool step); this can only delay a notice, never repeat it.
- The emergency `compress()` still writes generated stubs; letting it use SUM is possible later.
