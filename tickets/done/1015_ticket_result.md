# Ticket 1015 Result

The Hermes `ContextEngine` of the `lynx_blocks` plugin now connects the knowledge tree (1014) to Hermes: `select_context` registers new rows
as leaf blocks and renders the frontier with block IDs, the `context_ops` tool applies FLD/LOD/DRP/SUM with the protection rules and reports
applied/rejected ops plus the fill level, and `update_from_response` writes a `usage` row per API call. The engine keeps no context state;
a clone sees what another instance wrote. Durable commit / `compress()` (1016) and fill notices / real SUM call (1017) are not part of this ticket.

## Changes Made
- `hermes_plugin/lynx_blocks/message_blocks.py` (new, pure Python): `leaves_from_messages`, `register_messages`, `build_request` (rendering), `render_leaf`,
  `heal_tool_pairs`, `protected_blocks`, `real_user_blocks`.
- `hermes_plugin/lynx_blocks/context_ops_tool.py` (new, pure Python): `TOOL_SCHEMA`, `EngineConfig` (+ `from_env`), `run_context_ops`, `stub_summariser`, `fill_line`.
- `hermes_plugin/lynx_blocks/engine.py`: `LynxBlocksEngine` with `select_context`, `get_tool_schemas`, `handle_tool_call`, `update_from_response`, `bind_session_state`,
  `on_session_start`, `clone_for_agent`, per-thread `Store`, read cache keyed by `(session, MAX(op_id))`, `hermes_real_user_message` (Hermes helper).
- `hermes_plugin/lynx_blocks/__init__.py`: the file-path fallback puts the plugin directory on `sys.path` (sibling modules).
- `tree_ops.py`: new option `apply_ops(..., loaded_to_frontier=True)`; with `False` a LOD result block is recorded (file, `loaded_from` edges, ops row, `OpResult.content`) but not appended to the frontier.
- `tree_store.py`: `Store.usage_count(session)`.
- Tests (new): `tests/conv_helpers.py`, `tests/test_message_blocks.py`, `tests/test_context_ops_tool.py`, `tests/test_engine.py`; extended: `test_tree_ops.py`, `test_tree_store.py`.
- `tickets/open/1010_ticket.md`: LOD delivery, protection counting and rendering roles noted; `1015_ticket.md`: criteria ticked.

## Testing
Pure parts, in this repo (the engine test file is skipped there because it needs Hermes):
`cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q` gives `143 passed, 1 skipped in 5.36s`.

Engine tests that import Hermes (the dev worktree on `PYTHONPATH`; `scripts/run-in-hermes-env python -m pytest` does not work because the Hermes venv has no pytest,
and `scripts/run_tests.sh` is for tests inside the worktree, which must stay untouched):
`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests/test_engine.py -q -p no:cacheprovider`
gives `8 passed in 0.64s`. Every test uses a temporary `LYNX_BLOCKS_DB` (autouse fixture in `conftest.py`).

Acceptance criteria:
- Same state, byte-identical rendering: `test_same_database_state_gives_byte_identical_rendering` (also a second connection and no cache) and `test_select_context_through_the_host_call_site` (real host call site `_apply_context_engine_selection`).
- `context_ops` end to end on a scripted provider: `test_context_ops_end_to_end_on_a_scripted_model` (FLD range, LOD, SUM with a fake summariser, DRP, protection) in `test_engine.py`; per op also in `test_context_ops_tool.py`.
- Protected blocks and split pairs rejected: `test_protected_blocks_are_rejected`, `test_pair_must_be_folded_together_and_typos_differ_from_unknown`, `test_injected_user_rows_are_not_counted_as_real_user_messages` (uses the real Hermes helper).
- A clone sees the folds of another instance (and the reverse): `test_clone_sees_folds_of_another_instance`.

Also covered: replay data of folded assistant rows gone / of visible rows kept (`anthropic_content_blocks` gets the ID in its text block), orphan tool results healed, rows without uid, misaligned request and session mismatch fail open,
multimodal rows, LOD content exactly once, load limits and room, usage rows, tool call from another thread.

Manual check (tmux session `hermes`, dev Hermes, `LYNX_BLOCKS_DB` in the scratchpad, 2 chat turns): turn 1 "Reply with only the word ok." registered the user row at the first request (usage row 1);
turn 2 the model called `context_ops` once with `FLD <id of its reply> said ok`; result `line 1 FLD applied (new block B-5P)` and the fill line. The database held the ops
(`REG`, `REG`, `REG`, `FLD main_llm applied`, `REG`), 6 blocks (the stub as kind `fold`) and 3 usage rows (cache read 14830 tokens on the third call, so the rendered prefix stayed byte-stable). Hermes was exited, the tmux pane is at a shell prompt.

## Notes
### Decisions
1. **LOD content reaches the model exactly once, in the `context_ops` tool result.** `run_context_ops` calls `apply_ops(..., loaded_to_frontier=False)`: the `loaded` block is stored (file, `loaded_from` edges,
   `ops` row) but not on the frontier; the tool result text (report + loaded items) becomes an ordinary tool-result row, registered as a leaf at the next request. So it can be folded like any result, and nothing is rendered twice
   (test). The `loaded` record stays for traceability (op -> block -> sources). The tool returns plain text, not JSON, so loaded content is not JSON-escaped.
2. **The `context_ops` call and result rows are ordinary blocks.** Before the ops run, `handle_tool_call` registers the live `messages` (the assistant row with the call has its `message_uid` already: Hermes flushes the tool-call turn before executing tools), so the ops see the real frontier; the result row is registered by the next `select_context`.
3. **Rendering** (`message_blocks.build_request`): the request is `[system, prefill..., rows]`; the conversation rows are matched from the end (roles, `tool_call_id`, tool call ids must line up, else fail open: `None`, request unchanged).
   A visible leaf keeps its request message (injected context, replay data, `api_content` bytes) with `[B-x] ` in front of its text; stubs, summaries and `loaded` blocks are new `user` messages (safe as the first message after the system prompt; Hermes merges adjacent user messages); a leaf
   whose row is not in the conversation is rendered from its file as text. Rows without `message_uid` (not persisted yet) are allowed only as a suffix and pass through unchanged. Folded assistant rows are not rendered, so `anthropic_content_blocks`, Codex items and reasoning fields vanish with them.
   Visible assistant rows with `anthropic_content_blocks` get the ID into their first text block (after leading thinking blocks), because the adapter replays those blocks instead of `content`.
4. **Role structure:** system first, then the frontier; a tool result is always right after the assistant row of its call because pairs are folded together; `heal_tool_pairs` turns a tool result without its call into a `user` message (only a broken tree can produce one). Fail open (return `None`) also if the newest user row is not in the frontier (session mismatch).
5. **Leaf content:** text plus, for assistant rows, `[tool call name] arguments`; multimodal parts that are not text become `[type]`. A tool result names the assistant row with the nearest preceding call of its `tool_call_id` as pair.
6. **Protection:** the current user message (newest real user row) plus N=2 real user rows before it (so 3), the last K=3 tool pairs after the current user message; a call that is the newest row (the `context_ops` call being executed) is protected on top and not counted among the K. System prompt is not a block. Real user test: `agent.conversation_compression._is_real_user_message`
   (stricter than `_is_real_user_turn`; that is the fallback). `DRP u=` is checked against the real user rows of the live conversation. Configurable: `EngineConfig` / `LYNX_BLOCKS_PROTECT_USERS`, `LYNX_BLOCKS_PROTECT_PAIRS`, `LYNX_BLOCKS_MAX_LOAD_CHARS`, `LYNX_BLOCKS_CLEANUP_FRACTION` (default 0.65: LOD may not take the fill above this share of the window; 0 = off), `LYNX_BLOCKS_SUM_STUB=1`.
7. **SUM:** `LynxBlocksEngine(summariser=...)` is the hook 1017 fills. Without one SUM is rejected with `no summariser available`; `LYNX_BLOCKS_SUM_STUB=1` switches on `stub_summariser` (first 60 characters of each replaced block) for development. Tests use fakes.
8. **Fill level:** rendered characters of the frontier plus the loaded text; about `chars / 4` tokens, share of the window when known; system prompt and tool schemas are not counted (stated in the line). Fill notices and the cleanup trigger are 1017.
9. **State:** `bind_session_state(session_db=None, session_id=None, persistence=None, **kw)` and `on_session_start` only set `session_id`. `clone_for_agent` builds a new engine (config, summariser, budget numbers; no session, no caches). Each thread gets its own `Store` connection (`threading.local`), because Hermes may call the tool or `compress()` from other threads.
   Caches that can only be too small: `message_uid -> block` and the rendered frontier keyed by `(session, MAX(op_id))` (one query per use).
10. **Usage:** `update_from_response` writes `prompt_tokens`, `cache_read_tokens`, `cache_write_tokens`, `api_call` (= rows of the session + 1, so clones do not collide) and `rendered_size` (characters of the messages of the last rendered request, system prompt included). Failures only log.
11. `turn` of an op = number of real user messages in the live conversation. The `ops` author is `main_llm`.

### Open points / for later tickets
- Models may echo the `[B-x]` prefix at the start of their own answers (seen once with gpt-6-luna in the manual check); a later cleanup of stored text is not done here.
- Codex (`codex_message_items`) and Bedrock replay data of visible assistant rows are kept unchanged, so the ID may not reach the model on those wires.
- A `message_uid` shared by two Hermes sessions (branch copies) is registered once, for the first session; for the second the engine fails open (newest user row missing). Handling that belongs with 1016 (durable commit, session rotation).
- The row-to-request match fails open when Hermes drops rows before `select_context` (e.g. interrupted tool tails); then the request goes out unrendered.
- 1016: `compress()` returns the messages unchanged; `should_compress` is False. 1017: fill notices, cleanup trigger, real SUM call.
