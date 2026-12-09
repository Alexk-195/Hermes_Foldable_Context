# Ticket 1070 Result

Summary: the in-loop cleanup notice is now a request-only message at the end of the request (role `user`, after the last
tool result), marked as coming from the context engine. It is no longer appended to tool results. Not stored, not a block.
Emergency folding and the notice table / crossing / re-arm / `notice_step` logic are unchanged.

## Findings in Hermes (/home/mint/hermes_dev, read only)
- `pre_llm_call` context: appended to the **current user message** (`agent/turn_context.py:118-138`, `1382-1431`; composed
  by `compose_user_api_content`), kept as the row's `api_content` sidecar. So at turn start it already is outside tool output;
  kept, only the wording changed.
- Hermes' own mid-conversation notes: it never inserts a `system` message mid-conversation. Its budget / run-budget / stall
  guard / empty-response notes are appended to the newest **tool result** text (`agent/turn_iteration_prep.py:48-90`,
  `agent/conversation_loop.py:~140-165`, `run_agent.py:1325-1360`, `agent/turn_empty_response.py:85-103`); that is what 1070
  deliberately avoids. Its mid-conversation rows of its own are `user` rows (interrupt correction
  `agent/conversation_loop.py:355-366`) or user/assistant (compaction summary role choice, `agent/context_compressor.py:4842-4871`).
- Request pipeline: `select_context` runs at `agent/turn_request_assembly.py:173` (`_apply_context_engine_selection`,
  `agent/conversation_loop.py:1371-1425`); afterwards `_sanitize_api_messages`, `_drop_thinking_only_and_merge_users`
  (adjacent user rows are merged; `tool` then `user` is untouched) run, so our trailing row passes through them.
- Chosen: role `user`, last position. `system` mid-conversation is avoided by Hermes itself (some providers reject it);
  `tool` is impossible (needs a call ID). `tool` -> `user` is accepted by OpenAI-compatible APIs and the Anthropic adapter folds
  it into one user turn with the tool_result blocks.

## Changes Made
- `hermes_plugin/lynx_blocks/engine.py`: `select_context` calls new `_append_loop_notice`: if the request and the conversation
  end with tool rows, `notices.check_notice(..., "tool_loop", extra_chars=<new tool rows>, registered=True)`; a due notice is
  appended as `{"role": "user", "content": text}` to the returned list (copy only; stored rows, blocks and `_last_rendered_size` unaffected).
- `notices.py`: `fill_tokens` / `check_notice` got `registered` (new rows are already leaves, so the extra characters count
  only for the real figure, not twice for the own estimate). New wording: `[CONTEXT ENGINE NOTICE - <title> | from the lynx_blocks
  context engine, not from a tool or the user]`, then the action (`context_ops` call) first, then fill figures; urgency texts reordered to start with the action.
  Size about as before.
- `hooks.py`: `transform_tool_result` only appends the re-read hint of 1024 (still about the file just read); no notice.
  `pre_llm_call` unchanged (turn start, user message).
- Docs: note in `tickets/done/1010_ticket.md` (1070 supersedes the tool-loop placement). CONTRIBUTING.md does not describe placement: unchanged.
- Tests: `test_notices.py` (hook adds no notice; standing notice rules; notice size out of fill/overhead), `test_notices_hermes.py` (3 new engine tests through the real Hermes call site:
  last message user after the tool result, not in any tool content, earlier request bytes byte-identical, not registered / not in
  stored rows also after a durable FLD commit, steps repeat with reminder wording, none when the request ends in a user message;
  standing-notice tests: repeat on consecutive requests, byte-identical prefix, gone after an applied op or below the line, size in usage row; re-arm test adjusted), `test_tool_loop_hermes.py` (notices collected from the requests, results asserted notice-free).

## Testing
- Pure: `321 passed, 17 skipped`.
- Hermes env: `24 files, 392 tests passed, 0 failed, 11 skipped`.

## Notes
- Coordinator change (standing notice): the notice is rendered on every request whose tail is tool rows while the newest `notices`
  row is a `notice`, the fill is at or above the cleanup line and no `main_llm` op with result `applied` exists since that row's
  `created_at` (`notices.standing_notice`; the text is rebuilt with current fill and largest blocks, wording level of the row). Rows are
  still written only by `check_notice` at a new crossing or step. The request prefix is unchanged between requests (tests). It stops after an
  applied op, or when the fill is below the line (re-arm). A request that ends in a user message (turn start) gets no trailing notice; there
  the `pre_llm_call` text in the user message applies as before.
- Overhead skew fixed: `usage.notice_chars` (new nullable column, migrated) records the notice size of each request; `fill_tokens` (real)
  and `overhead_tokens` subtract it, so the transient notice does not inflate fill or overhead.
- Since the engine, not the hook, now fires in a tool loop, the first notice after a user message can also come from
  `select_context` when the request already ends in tool rows (the hook at turn start and the engine share the same table, so no double notice).
- Provider risk: a trailing `user` row after `tool` is accepted by OpenAI-compatible and Anthropic (merged) APIs; not tested live. Some strict
  templates (local servers with a chat template that requires user/assistant alternation) might complain; the main agent should check live.
- Fail open: any error in the notice path leaves the request without notice; if `build_request` returns None no notice is given.
