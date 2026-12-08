# Ticket 1016 Result

Every Hermes compaction path now works with the `lynx_blocks` engine. The engine decides on its own fold-aware size (`should_compress` is True only above
the emergency line, default 90 % of the window), writes request-only folds into Hermes' stored rows (durable commit, confirmed by Hermes before anything is
recorded) and has an emergency ladder in `compress()` that always shrinks the stored list while keeping every block and obeying the protection rules.
Overflow recovery, gateway hygiene and manual `/compress` run against the real Hermes code in tests and never end in `compression_exhausted` unless nothing
at all can be folded. The old open point (one `message_uid` in two sessions) did affect compaction and is solved: every session has its own tree.

## Changes Made
- `hermes_plugin/lynx_blocks/compaction.py` (new, pure Python): `pending_difference` (stored rows vs frontier), `build_rows` (stub rows with engine uids), `compress_rows` (commit + ladder),
  generated stubs, `tag_tail`, `tool_pairs_ok`, `foldable`. Emergency folds go through `tree_ops.apply_ops` with author `emergency_compress`.
- `engine.py`: `should_compress`, `should_compress_info` (always `(bool, None)`), `should_compress_preflight`, `has_content_to_compress`, `compress(..., bypass_cooldown)`, `update_model`
  (`threshold_tokens` = 0.90 x window), `on_session_start` (commit confirmation), `on_session_reset`, `emit_automatic_compaction_status = False`, `protect_first_n = protect_last_n = 0`,
  `emergency_line()`, `own_tokens()`, per-session `_known` cache.
- `message_blocks.py`: `stub_uid` / `stub_block` / `is_stub_row` (session bound), stub rows are not leaves; `build_request` handles them.
- `tree_store.py`: `message_uid` is unique per session (index `blocks_session_uid`, the old global index is dropped when a database is opened); table `commits`; `Store.record_commit`, `last_commit`, `last_usage`.
- `context_ops_tool.py`: `EngineConfig.emergency_fraction` (`LYNX_BLOCKS_EMERGENCY_FRACTION`, 0.90) and `emergency_target` (`LYNX_BLOCKS_EMERGENCY_TARGET`, 0.50).
- Tests (new): `tests/test_compaction.py` (pure), `tests/test_compaction_engine.py` (needs Hermes), `tests/test_compaction_hermes.py` (real `AIAgent` and gateway, needs Hermes); changed: `conftest.py`
  (throw-away `HERMES_HOME` set before any import), `test_message_blocks.py` (session mismatch test became the per-session test), `test_tree_store.py`.
- `tickets/open/1010_ticket.md`: spec updated (commit rows and confirmation, ladder triggers, `commits` table, per-session uids, new settings); `1016_ticket.md`: criteria ticked.

## Testing
Pure parts, in this repo: `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q` gives `169 passed, 3 skipped in 6.34s`
(the three Hermes-importing files are skipped there).

Hermes-importing tests (command from 1015, the worktree on `PYTHONPATH`):
`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q -p no:cacheprovider`
gives `206 passed in 46.11s` (everything; `test_engine.py` + the two new Hermes files alone: `37 passed in 39.88s`). The Hermes worktree stays clean (`git status` empty). `conftest.py` replaces
`HERMES_HOME` with a temp dir before Hermes is imported (the dev home's `auth.json` was touched by a first run, so no test may use it); every test uses a temp `LYNX_BLOCKS_DB`.

Acceptance criteria:
- Overflow and hygiene through our `compress()`, never `compression_exhausted`: `test_overflow_goes_through_our_compress_and_never_ends_in_compression_exhausted` (real `AIAgent`, scripted provider error, trigger `overflow`,
  retry succeeds, stub row stored), `test_overflow_after_everything_was_committed_still_shrinks`, `test_above_the_emergency_line_our_own_should_compress_drives_the_ladder`,
  `test_gateway_hygiene_calls_our_compress_with_a_large_transcript` (real gateway scaffolding of Hermes' `test_session_hygiene.py`, real hygiene `AIAgent`, trigger `gateway_hygiene`, 2,401 rows shrink, block map consistent),
  `test_gateway_hygiene_message_count_valve_reaches_our_compress` (5,001 rows, default limit 5000; our compress runs, all rows are blocks; 18 s because every block is a file). The one honest exhausted case (everything protected) is
  `test_overflow_with_nothing_left_to_fold_is_the_only_exhausted_case` (turn fails, as it must). `compression.enabled: false`: `test_compression_disabled_overflow_fails_the_turn_without_reset_and_without_compress`
  (`compaction_disabled`, no `_compress_context` call at all, no `compression_exhausted`, rows unchanged).
- Rendering unchanged after a durable commit: `test_preflight_commit_writes_the_stub_into_the_stored_rows_and_rendering_is_unchanged` (real commit through `engine_preflight`; the rendering of the stored rows reloaded from
  Hermes' database equals the request-only rendering before; the system prompt is not part of the comparison) and pure `test_rendering_is_unchanged_by_the_commit`.
- Built-in `ContextCompressor` never used: fixture `builtin_calls` makes `ContextCompressor.__init__/compress/should_compress/should_compress_preflight/prune_tool_results_only` fail and records calls; every Hermes test asserts it
  stayed empty (checked once that it fires when `context.engine: compressor`); `test_the_configured_engine_is_ours_and_the_builtin_is_never_built`.

Also covered: preflight commit exactly once (`calls == ["engine_preflight"]`), second turn quiet, confirmation recorded only after Hermes accepted (`last_commit`), a discarded result is never recorded, rotation is not recorded,
a commit that would grow is not made and not asked for again, ladder ends >5 % (aimed at 10 %) smaller with protection and tool pairs intact, group fold, manual `/compress` fold, Hermes' persistence marker not counted as shrink,
branch copies (same rows in two sessions) commit independently, host lowering `threshold_tokens` does not move our line, host call shape of `compress` (`_supported_compression_kwargs`).

Manual check (tmux `hermes`, dev Hermes, `LYNX_BLOCKS_DB` in the scratchpad, 5 short turns, then `/compress`): Hermes printed `Compressed: 20 -> 18 messages, ~3,296 -> ~2,513 tokens`; the engine log said
`compress(): ladder, 20 -> 18 rows, 1 new emergency folds`; the database had one `FLD` with author `emergency_compress` and a `commits` row; Hermes' `state.db` held 18 active and 20 compacted rows of the session.
The first attempt (tiny rows) correctly reported "no changes": folding rows shorter than their stub gains nothing. Hermes was exited, the tmux pane is at a shell prompt.

## Notes
### Decisions
1. **Acceptance signal:** after `_commit_compaction` succeeded Hermes calls `on_session_start(session, boundary_reason="compression", old_session_id=...)` on the engine (also in place). `compress()` only remembers what it returned
   (`_pending`); that hook writes the `commits` row (table `commits`: session, op, rows). Rejected results (growth guard, no progress, lease, timeout) never reach the hook; the next `compress()` overwrites the memory.
   Emergency folds are tree ops and stay (they are lossless and rendered at once); only the commit record waits. A rotation (`in_place: false`) is not followed (warning): keep `in_place: true`.
2. **Stored rows after a commit:** visible leaf = its original row (copy without `_db_persisted`), inner node = `user` row `{role, content = rendered node, message_uid = stub_uid(session, block)}`, folded leaves gone, unstamped rows at the end
   pass through, the carried suffix gets `_compaction_tail` (Hermes archives those originals as superseded duplicates). Stub rows carry no other keys (strict providers). They are recognised by uid and are never leaves, never real user messages
   (`engine._real_user`), never used as request rows: they are rendered from the node, so rendering equals the request-only rendering byte for byte. If Hermes merges a stub row with a neighbouring user row on restore, the leaf is rendered from its
   file instead (nothing is lost, replay data of that old row is).
3. **When a commit is needed:** the blocks the stored rows stand for differ from the frontier (restricted to blocks with a stored row). Stateless, so hygiene agents, clones and restarts agree. Host effect: `_ensure_compressed_keeps_last_assistant_reply`
   puts the newest plain assistant reply back if we folded it; it is ignored in the comparison while it is the newest and costs one more commit later (test `..._costs_one_extra_commit_and_then_converges`).
4. **At most one commit per turn:** Hermes asks `should_compress_preflight` once at turn start and runs exactly one pass (`_engine_preflight_maintenance`); the engine's ticket (list identity or length + last uid) tells that call from others.
   Emergency calls (own `should_compress`, overflow) are separate and bounded by `compression.max_attempts`. A commit that would not shrink (`out >= in` tokens, which Hermes' growth guard would refuse and count as a strike) is not made and the
   same difference is not asked for again.
5. **Ladder triggers** (`compress()` cannot see the trigger; it sees its arguments): `bypass_cooldown=True` is passed only by overflow recovery -> fold to the target; `force` is manual `/compress` -> fold to the target; otherwise the ladder runs only if our size
   is above the emergency line. Hygiene, idle and cache-edge calls therefore commit, and fold only in a real emergency. Goal: fold-aware size at `emergency_target` x window (0.50) and stored list at most 90 % of the input (Hermes needs fewer rows or < 95 % of rough tokens; verified in
   `turn_context.compression_made_progress` and `turn_overflow`). Runs of neighbouring unprotected units (a tool pair is one unit) become one stub each (50 blocks at most); a fold whose stub is not smaller is skipped; then neighbouring stubs are group-folded.
   Stubs are generated without an LLM: counts per role plus the start of three blocks.
6. **Own size:** frontier characters / 4 plus the overhead (prompt tokens of the last response minus the rendered conversation, from the `usage` row). Rows not registered yet are not in it (one request of lag; the pre-API check after `select_context` sees them).
   The line is `context_length x emergency_fraction`, not `threshold_tokens`: the host lowers that attribute when the (unused) auxiliary summary model has a smaller window.
7. **`should_compress_info`** returns `(bool, None)` always: a reason makes Hermes warn and skip the preflight commit. `compression_count` stays 0 (Hermes warns "compressed N times" at 2). `protect_first_n = protect_last_n = 0`, else Hermes skips the preflight for
   transcripts of 10 rows or fewer.
8. **message_uid in two sessions (1015 open point):** it did affect compaction (a commit computed from the wrong tree would have replaced the stored rows of a branch copy). `blocks.message_uid` is now unique per session, every session registers its own blocks, the engine forgets its
   uid cache when the session changes, stub uids contain a session hash (stub rows of another session are ordinary rows). Seen live: Hermes' background self-improvement review runs a fork with its own session id and the same uids. A copy starts with a fresh tree (no folds of the parent).
9. Hermes-side seams found: the compaction boundary refreshes the tool schemas and rebuilds the system prompt (cache miss, accepted); `_fold_todo_snapshot` appends the todo list to the last user row (only with an active todo list; that row's request text then differs from its block file, the block stays the original);
   `check_compression_model_feasibility` warns "No auxiliary LLM provider ... older messages will be cut without a summary" when no `auxiliary.compression` provider is set, which does not apply to our engine (configure any aux provider to silence it).

### Open points / for later tickets
- A transcript that is large only in fields we do not count (reasoning, replay data, images) can keep Hermes' own estimate above its threshold although our size is small; the ladder then does not fold. Not seen; revisit with the measurement in 1018.
- Registering a large transcript at once is slow (5,001 blocks = 5,001 files, 18 s); only the first request of a session or a first hygiene pass pays it.
- A restored history in which Hermes merged a stub row with a following user row renders that leaf from its file (see decision 2); not reproduced in the tests.
- 1017: fill notices, cleanup trigger, real SUM call; the cleanup line (65 %) and the emergency line (90 %) are independent settings.
