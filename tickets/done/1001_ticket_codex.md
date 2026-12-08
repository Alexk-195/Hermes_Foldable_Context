# 1001 analysis: codex

Source: Lynx source `codex` (OpenAI Codex, Rust workspace `codex/codex-rs`). All paths are relative to the
Lynx root and carry the file UID (F-...). Line ranges come from the index snapshot.

## Summary

Codex has a single, well-defined context choke point: `ContextManager` (an `Arc<Vec<ResponseItemEnvelope>>`)
is projected by `for_prompt()` and turned into a `Prompt` by `build_prompt()` before every sampling request.
It also already does most of what the idea needs: every item has a stable per-thread `history_sequence`,
cached and cache-write token counts are parsed and passed to extensions, token-threshold triggers fire
before, during and after a turn, and a background ("async") compaction prepares a prefix replacement in
parallel and installs it at the next step boundary (close to "queue + batched apply"). The compiled-in
extension API (`ModelResponseInterceptor`, `TokenUsageContributor`, `ToolContributor`, `ContextContributor`)
covers stripping the op block, counting tokens, and LOAD/memory tools. It does **not** let an extension
rewrite history, so FOLD/REPL/DROP need a core patch. The difficulty comes from size and invariants:
`turn.rs` has 4131 lines and `session/mod.rs` 6738, and Guardian review history, retained context, world
state, rollout replay and the WebSocket incremental-prefix check all depend on history only being changed
in controlled ways. Codex talks only to the OpenAI Responses API (no Anthropic `cache_control`).
**Rating: 4/5. Fork needed** (a small core patch plus a new extension crate registered in the host).

## 1. Context assembly

- **Choke point**: `run_sampling_request` in `codex/codex-rs/core/src/session/turn.rs` (F-B026, 2130-2350).
  On every loop iteration it captures the history (`SamplingInput::capture`, 2120-2128). It then calls
  `history.for_prompt(...)` (2208-2213), attaches executed tool calls (2214-2216) and builds the request
  with `build_prompt(...)` (2217-2222; definition 2074-2112). Compaction requests take the same path
  (`compact.rs` F-AWZH, 313-319).
- **Projection**: `ContextManager::for_prompt` / `for_prompt_annotated` in
  `codex/codex-rs/core/src/context_manager/history.rs` (F-AW2C, 932-960). These run `normalize_history`
  (1395-1414), replace media that can't be resolved, and return a *copy*, so stored history is untouched.
  This is the natural place to render block IDs into the request only.
- **Data model**: `ContextManager` (F-AW2C, 126-178) holds `items: Arc<Vec<ResponseItemEnvelope>>`,
  ordered oldest to newest, plus token info, `history_version` and Guardian review state.
  `ResponseItemEnvelope { item: ResponseItem, metadata: Option<CodexHarnessMetadata> }`
  (`codex/codex-rs/history/src/lib.rs` F-BJ88, 64-71). `ResponseItem` is the Responses-API item enum
  (`codex/codex-rs/protocol/src/models.rs` F-CP0J, 1139-1428): `Message{role,content}`, `Reasoning`,
  `FunctionCall`, `FunctionCallOutput`, `CustomToolCall*`, `Compaction`, `ContextCompaction`,
  `AdditionalTools`, and others.
- **System prompt**: this is not a history item. It goes into `Prompt.base_instructions` (F-B026,
  2097-2104). Developer and context fragments are history items with role `developer` or contextual `user`.
- **Wire request**: `ResponsesApiRequest` is built in `codex/codex-rs/core/src/client.rs` (F-AXEK,
  1386-1406).

## 2. Existing context management

- **Auto-compaction triggers** (all in F-B026):
  - pre-turn: `run_pre_sampling_compact`, 1775-1805
  - mid-turn, after a sampling step when a follow-up is needed: 791-863
  - post-turn, against `model_post_turn_compact_threshold_percent`: 926-973
  - on a `ContextWindowExceeded` error: 981-1010
  - on a model downshift or compaction-hash change: `maybe_run_previous_model_inline_compact`, 1819-1901

  All of them go through `run_auto_compact` (1904-2021). That function picks one of three paths:
  token-budget reset (1940-1954), server-side remote compaction V2 (1956-2003), or local LLM summary
  (2004-2019).
- **Thresholds**: `context_window_token_status_with_config` in `codex/codex-rs/core/src/session/context_window.rs`
  (F-B0FC, 56-133) computes `token_limit_reached` and `turn_end_compaction_threshold_reached`. It uses
  `model_auto_compact_token_limit`, with scope `Total` or `BodyAfterPrefix`.
- **Background compaction**: `codex/codex-rs/core/src/session/async_compaction.rs` (F-B1BK). `maybe_start`
  (55-155) launches a parallel compaction once usage passes `async_compaction_threshold_percent`.
  `take_ready` (157-176) hands the result over only if `history_version` is unchanged (175). It is only
  available for providers with `RemoteCompactionSupport::V2` (42-53).
- **Local summary**: `run_compact_task_inner_impl` (F-AWZH, 268-480) samples with the same turn model,
  using the prompt in `codex/codex-rs/prompts/templates/compact/prompt.md` (F-BGXZ, 1-9; can be
  overridden with `compact_prompt`). `build_compacted_history_with_limit` (F-AWZH, 748-867) keeps pinned
  items (`is_always_retained`) and recent user messages up to `COMPACT_USER_MESSAGE_MAX_TOKENS`, then adds
  the summary.
- **Storage**: compaction is persisted as `RolloutItem::Compacted(CompactedItem)` with a
  `replacement_history` (F-BJ88, 445-472 and 615-636). It is installed through
  `Session::replace_compacted_history` (`codex/codex-rs/core/src/session/mod.rs` F-AZVP, 5218-5260+),
  which ends up in `ContextManager::replace_compacted` (F-AW2C, 1120-1163).
- **Tool-output truncation**: applied when an item is recorded, `truncate_function_output_payload` (F-AW2C,
  891-901). Only live history is truncated; the rollout keeps the full payload (comment at 782).
- **Manual**: there is a `/compact` task (`codex/codex-rs/core/src/tasks/compact.rs` F-AFNJ), plus
  `drop_last_n_user_turns` for rollback (F-AW2C, 1181-1288).

## 3. Response post-processing

- Each completed output item goes through `handle_output_item_done` in
  `codex/codex-rs/core/src/stream_events_utils.rs` (F-B3CF, 355-512). Non-tool items are finalized into a
  UI `TurnItem` (441-463) and then written to history by `record_completed_response_item_with_finalized_facts`
  (464-470; body 93-168).
- **Precedent for hidden markup**: `strip_hidden_assistant_markup` (F-B3CF, 37-44) removes citations and
  `<proposed_plan>` blocks, but only from the UI `TurnItem`. The raw `ResponseItem` is stored unchanged. To
  strip an op block from *history*, the `item` must be rewritten before line 464 (and before line 388 for
  tool calls). That is a small core edit.
- **Streaming**: deltas go through `AssistantMessageStreamParsers` (F-B026, 2552ff) and
  `emit_streamed_assistant_text_delta` (2890-2922), which already hold back partial tags for plan mode. An
  op-block parser can reuse that holdback so the UI never shows ops.
- **Extension route without core edits**: `ModelResponseInterceptor::intercept` can wrap the whole response
  event stream and buffer or transform events (`codex/codex-rs/ext/extension-api/src/model_request.rs`
  F-HCBV, 34-53). It is registered through `ExtensionRegistryBuilder::model_request_contributor`
  (`registry.rs` F-HCQ2, 130). An interceptor could parse and strip the op block from
  `OutputItemDone`/deltas before core sees them, then push the ops into a queue held in `ExtensionData`.

## 4. Message identity

- Every envelope gets `CodexHarnessMetadata.history_sequence`, a thread-local, monotonic append sequence
  that is kept across compaction and resume (F-BJ88, 95-97). It is assigned in `SamplingProgress::record`
  (`codex/codex-rs/core/src/context_manager/sampling.rs` F-57Q0P, 13-23). This is an ideal stable key from
  which to derive a Lynx-style `B-xxxx` UID (Crockford Base32 of the sequence plus a Luhn check character).
- `ResponseItem` variants also carry an optional provider `id: Option<ResponseItemId>` (F-CP0J, 1146, 1162).
  These ids are server-assigned and not suitable as short IDs.
- **Rendering**: metadata is "never model-visible" by design (F-BJ88, 84-102). Rendering the ID only in the
  `for_prompt_annotated` copy (F-AW2C, 945-960), for example as a `[B-7K3Q]` prefix on text content, leaves
  UI (built from TurnItems/events), rollout and persistence unchanged. Constraints:
  - Rendering must be deterministic. Otherwise the WebSocket incremental check sees a prefix mismatch
    (see 5).
  - Encrypted reasoning items and tool-call items cannot carry text. IDs can only be attached to messages
    and tool outputs, or given as a separate index fragment.

## 5. Prompt caching

- Codex speaks only the OpenAI Responses API. `WireApi` has a single variant, `Responses`
  (`codex/codex-rs/model-provider-info/src/lib.rs` F-DY9P, 117-124), and "chat" has been removed (113).
  The source contains no Anthropic `cache_control` (a regex search for "anthropic" only hits plugin-migration
  strings). Caching is OpenAI-style automatic prefix caching, keyed by `prompt_cache_key`
  (`client.rs` F-AXEK, 803-823) and an optional `prompt_cache_options.ttl` (1398-1401).
- **Usage parsing**: `input_tokens_details.cached_tokens` maps to `cached_input_tokens`, and
  `cache_write_tokens` maps to `cache_write_input_tokens` (`codex/codex-rs/codex-api/src/sse/responses.rs`
  F-CDW2, 131-146; struct `TokenUsage` in `codex/codex-rs/protocol/src/protocol.rs` F-CKDV, 2615-2635).
  These are equivalent to Anthropic's `cache_read_input_tokens` / `cache_creation_input_tokens`.
- **Where usage ends up**: stored per response in the rollout (`RolloutItem::TokenUsageRecord`, F-BJ88,
  461), sent to clients, passed to `TokenUsageContributor` (F-AZVP, 6291-6301), included in the
  `model-request` hook input (`codex/codex-rs/hooks/schema/generated/model-request.command.input.schema.json`
  F-B65T, 30-60), and logged in compaction analytics (`CompactionAnalyticsDetails`, F-AWZH, 494-501).
  Per-turn hit/miss measurement is available without core changes.
- **Effect of a mid-context edit**:
  1. It invalidates the provider prefix cache from the edited item onward.
  2. Over WebSocket, `get_incremental_items` (F-AXEK, 1842-1873) fails with `InputMismatch` or
     `InputShortened`. Codex then resends the full input instead of a delta (previous_response_id
     continuation). That is the same cost a compaction already pays, so batching edits rarely (as the idea
     proposes) fits Codex well.
  3. Compaction bumps `history_version` (F-AW2C, 1156), which also discards any pending background
     compaction (F-B1BK, 175).

## 6. Token counting and triggers

- **Tracking**: `ContextManager::get_total_token_usage` (F-AW2C, 1365-1383) combines the last
  server-reported usage with a byte-based estimate of items recorded since
  (`estimated_tokens_since_last_usage`, 1385-1389; `estimate_response_item_model_visible_bytes`, 1564-1683).
  `ContextWindowTokenStatus` (F-B0FC, 7-20) exposes active tokens, limits and remaining tokens.
- **Trigger points for external cleanup**:
  - (a) The post-sampling block in `run_turn` (F-B026, 724-863). Token status is computed there
    (730-734), `async_compaction::maybe_start` runs (744-757) and the roll-over decision is made
    (800-803). A `maybe_apply_block_ops` call fits naturally here, and in `run_pre_sampling_compact`
    (1783-1803).
  - (b) Without core edits, `TokenUsageContributor::on_token_usage` (`contributors.rs` F-HD48, 363-377) is
    called after every response with the `TokenUsageInfo`. An extension can decide there to schedule
    cleanup, but it cannot apply it.
  - (c) `TurnLifecycleContributor::on_turn_stop` / `on_item_completed` (F-HD48, 235-321) observe only.

## 7. Memory / storage

- **Session store**: JSONL rollout (`RolloutItem`, F-BJ88, 445-472) plus a SQLite state DB
  (`codex/codex-rs/state`, F-DE4G). Resume replays the rollout (`session/rollout_reconstruction.rs`
  F-B17V). Folded blocks need a new `RolloutItem` variant, or must reuse `Compacted` with a
  `replacement_history`, so that resume reproduces the folded view.
- **Extension-private state**: `ExtensionData` stores at session, thread and turn scope, which hold the
  queue and fold store in memory. `ThreadLifecycleContributor::on_thread_resume` / `on_thread_stop`
  (F-HD48, 177-222) can rehydrate or flush them.
- **Existing "reload" features**:
  - The `history-notes` extension (`codex/codex-rs/ext/history-notes/src/tools.rs` F-HDTV, 86-100) exposes
    `history.list_windows/list_items/read_item/search_contents` and
    `notes.read_file/write_file/append_to_file/...` tools. This is close to LOAD, but its backend is HTTP
    to the Codex/ChatGPT backend only (`extension.rs` F-HDSX, 47-62).
  - The Memories feature (`codex/codex-rs/memories`, `ext/memories`) offers cross-thread memory with its own
    extract and consolidation models (`codex/codex-rs/config/src/types.rs` F-CGS5, 372-377).
- **External retrieval**: Codex is a full MCP client (`codex/codex-rs/codex-mcp`, `rmcp-client`). A Lynx MCP
  server can be configured, and `LOAD F-.../C-...` can call it or be served by a `ToolContributor`
  (F-HD48, 427).

## 8. Secondary model / subagents

- **Compaction model**: by default the turn model compacts (F-AWZH, 306-340). On a model switch the
  previous model compacts (F-B026, 1836-1899), so a separate model context is already supported.
- **Internal sessions with their own model and provider**: Guardian reviewer (`configure_reviewer` in
  `codex/codex-rs/core/src/guardian/inference.rs` F-5XB69, 60-85, disables auto-compaction for the child)
  and memory consolidation (`InternalSessionSource::MemoryConsolidation`, F-B026, 879-888).
- **Subagents**: multi-agent spawn (`codex/codex-rs/core/src/agent/control/spawn.rs` F-B26W, 587-624)
  inherits the parent `prompt_cache_key`.
- **Conclusion**: a cleanup sub-session on a smaller model (for example `gpt-5.4-nano`) can be modelled on
  the Guardian or memory internal sessions, or simply run as a direct `ModelClient` request like background
  compaction (`run_background_compaction`, F-B1BK, 135).

## 9. Protected parts

- **System prompt**: separate from history (`Prompt.base_instructions`, F-B026, 2097-2104;
  `BaseInstructionsFragment`, F-AWZH, 296-334).
- **User turns**: `is_user_turn_boundary` / `is_instruction_turn_boundary` (F-AW2C, 1849-1873) separate
  real user messages from contextual user fragments and summary messages. `user_message_positions`
  (1879-1887) gives their indices, and `is_model_generated_item` (1827-1847) gives assistant output.
- **Pins**: `retain_across_windows` / `retain_in_children` (F-BJ88, 152-160) and `is_always_retained`
  (350-355) pin items. Compaction honors them (F-AWZH, 757-762). The same pins can mark "never FOLD".
- **Last 1-2 turns**: these can be derived from `user_message_positions`. `trim_pre_turn_context_updates`
  (F-AW2C, 1433-1482) shows the pattern.
- **Caveat**: `retained_context` and the Guardian review history (F-AW2C, 136-157, 1120-1153) track user
  messages for authorization. Dropping or replacing user messages must keep these consistent, which is why
  DROP is the riskiest op here.

## 10. Extension mechanism

- **Extension API** (`codex/codex-rs/ext/extension-api`; traits in `contributors.rs` F-HD48, registry in
  `registry.rs` F-HCQ2, 1-60). Contributors are Rust trait objects, compiled in and registered by the host
  at startup (`codex/codex-rs/app-server/src/extensions.rs` F-D8E2, 74-110, e.g. line 88 installs
  history-notes). There is no dynamic plugin loading, so a new extension means a new crate plus one
  `install(...)` line, and a rebuild.
- **Hooks** (`codex/codex-rs/hooks`) are external commands (pre/post-tool-use, pre/post-compact,
  model-request, stop and others). `pre-compact` can only continue or stop
  (`pre-compact.command.output.schema.json` F-B5XA, 1-24). `model-request` has an input schema but no
  output schema (F-B65T). Hooks can observe and measure but cannot edit context.
- **What an extension can do without core changes**:
  - strip op blocks from the response stream (`ModelResponseInterceptor`)
  - count tokens and schedule cleanup (`TokenUsageContributor`)
  - expose LOAD, memory search and Lynx tools (`ToolContributor`)
  - inject a block-index fragment (`ContextContributor` / `TurnInputContributor`)
- **What needs core changes**:
  - rendering IDs into the projected prompt (`for_prompt_annotated`)
  - applying FOLD/REPL/DROP to `ContextManager.items`
  - persisting the change in the rollout
  - calling the apply step at the turn boundary
- **Verdict**: a fork with a small, well-located core patch. The repo already has precedents for each piece
  (`replace_compacted`, the `async_compaction` candidate/`take_ready` pattern, `strip_hidden_assistant_markup`).

## 11. Effort estimate

**Integration points**

1. `ContextManager::for_prompt_annotated` (F-AW2C, 945-960): render `B-` IDs derived from
   `history_sequence`, and render folded stubs. About 80 LOC.
2. A new `ContextManager::apply_block_ops(ops)` modelled on `replace_compacted` (F-AW2C, 1120-1163). It
   keeps `history_version`, `reset_last_usage_boundary` and review-history consistency, and enforces the
   protection rules from 9. About 200 LOC.
3. A session wrapper plus rollout persistence, either a new `RolloutItem` variant or reuse of `Compacted`
   (F-BJ88, 445-472 and 615-636; F-AZVP, 5218ff), plus replay in `rollout_reconstruction.rs`. About 200 LOC.
4. Trigger: call `maybe_apply_block_ops` next to `async_compaction::maybe_start` / `take_ready` in
   `run_turn` (F-B026, 744-803) and `run_pre_sampling_compact` (1783-1803). It applies when the threshold
   is reached or when the queue touches early blocks. About 60 LOC.
5. Op-block stripping, either as a `ModelResponseInterceptor` in the extension or by editing `item` in
   `handle_output_item_done` (F-B3CF, 388/464), with stream holdback (F-B026, 2552ff). About 150 LOC.
6. Extension crate `ext/context-blocks`: op parser, UID codec, queue in `ExtensionData`, fold store,
   `TokenUsageContributor` trigger, LOAD tool (memory and Lynx MCP), optional cleanup sub-request on a small
   model. About 700 LOC, plus one install line (F-D8E2, ~88).
7. Tests: the repo uses heavy snapshot tests for history shapes (`core/tests/suite/compact*.rs`). About
   400 LOC.

**Total**: roughly 1,600-2,000 LOC.

**Main risks**

- Invariants. Guardian review history and `retained_context` user-authorization tracking, world-state
  baselines, the `history_version` checks of background compaction, and the WebSocket incremental-prefix
  logic all assume history is append-only except for compaction and rollback.
- Only the Responses API is supported. Testing with Claude needs a Responses-compatible gateway, and the
  numbers come from `cached_tokens` / `cache_write_tokens` rather than the Anthropic fields.
- Encrypted reasoning and tool-call items cannot be text-edited. They can only be folded as whole
  call/output pairs, which must stay paired for the API.
- Codex changes fast. A fork of `turn.rs` / `history.rs` will conflict often on rebase.
- Remote compaction V2 and token-budget mode run in parallel and have to be disabled or coordinated.

**Rating: 4 (hard)**. Architecturally, Codex is one of the best-prepared harnesses for this idea: there is a
single projection point, stable per-item sequences, measured cache read and write tokens, multiple
token-threshold trigger sites, a background-prepare / boundary-install pattern, and a typed extension API
that already covers stream interception, token observation and tools. The core still has to change
because no contributor can mutate history, and those changes land in very large, invariant-heavy files
(`turn.rs` 4131 lines, `session/mod.rs` 6738, `history.rs` 1891) where Guardian, retained-context and
rollout-replay rules apply. The Responses-only provider layer also means the Anthropic-specific cache
measurement of ticket 1000 has to be mapped onto OpenAI fields or run through a gateway. The patch itself
is small and well located, but getting it correct is clearly harder than in a small TypeScript harness.

## Key files

| path | lines | UID | role |
|---|---|---|---|
| codex/codex-rs/core/src/session/turn.rs | 724-863, 1775-1805, 1904-2021, 2074-2350 | F-B026 | turn loop, compaction triggers, `build_prompt`, `run_sampling_request` |
| codex/codex-rs/core/src/context_manager/history.rs | 126-178, 877-960, 1120-1163, 1365-1389, 1849-1887 | F-AW2C | `ContextManager`, record, `for_prompt`, `replace_compacted`, token estimate, turn boundaries |
| codex/codex-rs/core/src/context_manager/sampling.rs | 13-23 | F-57Q0P | assigns `history_sequence` (stable item id) |
| codex/codex-rs/history/src/lib.rs | 64-218, 445-472, 615-636 | F-BJ88 | `ResponseItemEnvelope`, `CodexHarnessMetadata`, `RolloutItem`, `CompactedItem` |
| codex/codex-rs/protocol/src/models.rs | 1139-1428 | F-CP0J | `ResponseItem` enum |
| codex/codex-rs/core/src/compact.rs | 268-480, 748-867 | F-AWZH | local summary compaction, what is kept |
| codex/codex-rs/core/src/session/async_compaction.rs | 42-176 | F-B1BK | background compaction, candidate and `take_ready` |
| codex/codex-rs/core/src/session/context_window.rs | 7-20, 56-133 | F-B0FC | token status and thresholds |
| codex/codex-rs/core/src/stream_events_utils.rs | 37-60, 93-168, 355-512 | F-B3CF | output item handling, hidden-markup stripping, history recording |
| codex/codex-rs/core/src/client.rs | 495-568, 803-823, 1386-1406, 1842-1873 | F-AXEK | request build, `prompt_cache_key`, incremental-prefix check |
| codex/codex-rs/codex-api/src/sse/responses.rs | 109-146 | F-CDW2 | usage parsing (cached and cache-write tokens) |
| codex/codex-rs/protocol/src/protocol.rs | 2615-2635 | F-CKDV | `TokenUsage` |
| codex/codex-rs/ext/extension-api/src/contributors.rs | 129-377, 427 | F-HD48 | Context, Lifecycle, TokenUsage and Tool contributor traits |
| codex/codex-rs/ext/extension-api/src/model_request.rs | 1-53 | F-HCBV | `ModelResponseInterceptor` (stream transform) |
| codex/codex-rs/ext/extension-api/src/registry.rs | 1-60, 100-130 | F-HCQ2 | extension registry builder |
| codex/codex-rs/app-server/src/extensions.rs | 74-110 | F-D8E2 | host registers compiled-in extensions |
| codex/codex-rs/ext/history-notes/src/tools.rs | 86-100 | F-HDTV | existing history and notes reload tools |
| codex/codex-rs/model-provider-info/src/lib.rs | 117-124 | F-DY9P | `WireApi` = Responses only |
| codex/codex-rs/prompts/templates/compact/prompt.md | 1-9 | F-BGXZ | compaction prompt |
