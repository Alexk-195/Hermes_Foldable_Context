# 1001 analysis: crush

## Summary

Crush (Charmbracelet, Go) builds the whole request context in one place: the `PrepareStep` closure inside
`sessionAgent.Run` in `internal/agent/agent.go`. Every step passes through it, and the closure already
rewrites the message list (it inserts folded prompts, drops empty media and sets the cache markers). The
history comes from SQLite through `preparePrompt` and `Message.ToAIMessage`. Block IDs can be derived from the
existing message UUIDs and rendered at replay time, without touching the UI or the database.

Crush already has the trigger and the side-call pattern this idea needs:
- a token-based auto-compaction trigger (`StopWhen`),
- shell hooks for PreCompact/PostCompact,
- a small-model slot,
- a summary pass that runs as a separate `fantasy.NewAgent` call.

What it lacks is an in-process plugin API: hooks are shell commands and cannot edit the message list. So
FOLD/REPL/LOAD/DROP needs a **fork with core changes** in `internal/agent` and `internal/message`. The changes
are well localised. **Rating: 3/5 (fork, moderate).**

## 1. Context assembly

- **Choke point.** The `PrepareStep` callback in `sessionAgent.Run` gets `options.Messages` from fantasy_lib.
  It returns `prepared.Messages` for every LLM step.
  - Evidence: `crush/internal/agent/agent.go` 1049-1142 (F-NDTK).
  - It applies, in order: queued-prompt folding (`applyFoldedPromptInsertions`, 1070-1089), a reset of
    `ProviderOptions` (1090-1092), `dropEmptyToolMedia` and the media workarounds (1094-1095), the cache markers
    (1097-1111), the system prompt prefix (1113-1115) and the cache warmer (1116-1119).
  - This is the single point where a block-ID renderer and the batched op application can sit.
- **Initial history.** `Run` loads messages with `getSessionMessages` (agent.go 984, 1999-2021, F-NDTK).
  It converts them with `preparePrompt` (1012, 1837-1953). `preparePrompt` adds a todo `<system_reminder>`
  user message for non-subagents (1839-1848). It re-orders tool results right after the assistant message that
  issued their calls (1849-1931).
- **Hand-off to fantasy.** The history goes to `agent.Stream(... Messages: history, Prompt: ...)`
  (agent.go 1037-1048). The step loop, tool execution and provider conversion belong to fantasy_lib. Crush only
  supplies callbacks.
- **System prompt.** Built per run from `a.systemPrompt` plus the MCP server instructions in
  `<mcp-instructions>` (agent.go 947-967). It is passed with `fantasy.WithSystemPrompt` (971-976).
- **Data model.**
  - `message.Message{ID, Role, SessionID, Parts []ContentPart, Model, ..., IsSummaryMessage}`:
    `crush/internal/message/content.go` 320-337 (F-M9M5).
  - Part types: `TextContent{Text, Hidden, Context}` (81-89), `ReasoningContent` (59-67), `ToolCall` (124-132),
    `ToolResult` (136-146), `Finish`, `ShellCommand`, `SubAgentReport`, images and binaries.
  - Tool results are separate messages with role `tool`.
  - Conversion to fantasy messages happens in `ToAIMessage` (content.go 702-831).

## 2. Existing context management

- **Auto-compaction trigger.** A `StopWhen` condition runs after every step (agent.go 1288-1309, F-NDTK). It
  computes `tokens = CompletionTokens + PromptTokens` against the model's `ContextWindow`.
  - For windows above 200k tokens, the threshold is 20k tokens left. Otherwise it is 20% of the window. The
    constants are at agent.go 60-62.
  - When the threshold is reached, it sets `shouldSummarize` and stops the stream.
  - The condition is skipped when `cw == 0` or when `disableAutoSummarize` is set (agent.go 254, 317).
- **After the stream.** `summarize(..., compactTriggerAuto, ...)` runs (agent.go 1418-1436). If tool calls were
  still pending, the same call is re-queued as a continuation (1428-1434).
- **Manual compaction.** `coordinator.Summarize` (`crush/internal/agent/coordinator.go` 1906-1926, F-NE5X)
  leads to `sessionAgent.Summarize`/`summarize` (agent.go 1579-1749).
- **Summarization itself** (agent.go 1588-1749):
  - It uses the **large** model of the session (`largeModel.Model`, 1621-1625) with the `summary` prompt.
  - The user prompt comes from `buildSummaryPrompt(currentSession.Todos)` (1637, 2717-2729).
  - The whole history since the last summary is sent (1608, 1639-1647).
  - The result is stored as a normal assistant message with `IsSummaryMessage: true` (1626-1632).
  - The session records `SummaryMessageID`, resets `PromptTokens = 0` and sets `CompletionTokens` to the
    summary size (1723-1729).
- **What is kept.** Nothing verbatim. On replay, `getSessionMessages` loads from the summary onward
  (`ListFromSummary`, `crush/internal/message/message.go` 680-704, F-M9RX). It slices at the summary message and
  re-roles that message as `User` (agent.go 2007-2018). Older messages stay in the DB but are no longer sent.
- **Hooks.** A `PreCompact` hook can block compaction (agent.go 1604-1606). `PostCompact` fires after it
  (1733). Event definitions: `crush/internal/hooks/events.go` 33-36 (F-M92A).
- **Tool-output truncation.** Bash keeps the head and tail up to `MaxOutputLength = 30000` characters. It
  spills the full output to a file the model can read with `view`.
  - Evidence: `crush/internal/agent/tools/bash.go` 61 and 567-590 (F-NG6S).
- **Not present.** No pruning or masking of old tool results, and no selective edits of single messages.
  Compaction is all-or-nothing.

## 3. Response post-processing

- **Streaming persistence.** Text is persisted per delta. `OnTextDelta` appends to `currentAssistant` and calls
  `a.messages.Update` (agent.go 1171-1177, F-NDTK). `Update` is debounced and also publishes pubsub events to
  the TUI (message.go 358-417, F-M9RX). So the UI shows an op block while it streams.
- **End of step.** `OnStepFinish` (agent.go 1251-1287) has the whole assistant message before its final
  `messages.Update`. This is the natural place to parse and strip a trailing op block, enqueue the ops, and
  write the cleaned message. The stripped text could be kept in a new part type, or in `Metadata`, for audit.
- **Alternative (replay-side).** Store the raw text and strip the op block in `ToAIMessage`
  (content.go 758-795, F-M9M5) or in `preparePrompt`. This leaves the UI unchanged, but the op block stays
  visible in the TUI.
- **Hiding during streaming.** To hide the op block while streaming, `OnTextDelta` would have to buffer once it
  sees an op-block start marker. That is feasible, because all deltas pass through this one callback.
- **Signed reasoning.** Anthropic, Google and OpenAI reasoning signatures are replayed with the reasoning part
  (content.go 761-779). Only text and tool parts would change, which providers accept. The comment on
  `TextContent.Context` (content.go 85-88) shows that Crush cares about byte-identical replay for signed
  thinking.

## 4. Message identity

- **Message IDs.** Each message has a UUID primary key: `uuid.New().String()` in `service.Create`
  (message.go 316-317, F-M9RX). The DB column is `messages.id TEXT PRIMARY KEY`
  (`crush/internal/db/migrations/20250424200609_initial.sql` 47-57, F-MA7Z).
- **Tool calls.** They carry provider IDs (`ToolCall.ID`, `ToolResult.ToolCallID`, content.go 124-146).
- **Parts.** Parts have no IDs. Parts are stored as one JSON blob in `messages.parts` (`marshalParts`,
  message.go 788-823).
- **Attaching block IDs.** A short checkable ID (e.g. `B-` + Base32(hash(message UUID)) + Luhn) can be derived
  deterministically. It is rendered only in `ToAIMessage` or `preparePrompt`, for example as a prefix line in
  the `TextPart`, or inside the tool result text.
  - The UI renders `message.Parts`, not fantasy messages, so nothing breaks there.
  - No schema change is needed for the ID itself.
- **Pitfall.** `preparePrompt` merges every tool result into one `tool` message per assistant message
  (agent.go 1928-1930). The natural block unit is therefore "assistant message plus its tool results", or one
  ID per `ToolResultPart`.
- **Synthetic messages.** The todo reminder at agent.go 1839-1848 and the summary turned user message
  (2017) need fixed or derived IDs.

## 5. Prompt caching

- **Marker options.** `getCacheControlOptions` returns `cache_control: ephemeral` for anthropic, bedrock and
  vercel (agent.go 1751-1766, F-NDTK). It is disabled by `CRUSH_DISABLE_ANTHROPIC_CACHE`.
- **Breakpoints (4 in total, the Anthropic limit):**
  - the last tool, via `markLastToolForCache` (agent.go 969, 1057, 1772-1792);
  - the last system message (1097-1106);
  - the last 2 messages (1107-1111).
- **Provider conversion.** Turning these into `cache_control` fields in the request is done by fantasy_lib.
- **Related features.**
  - Cache warmer: it re-sends the prefix with `max_tokens=16` while a long tool runs.
    `crush/internal/agent/cache_warmer.go` 15-86 (F-5Y37D), wired in at agent.go 1116-1119.
  - Session affinity headers: `sessionHeaders` (agent.go 1794-1812).
- **Usage numbers.** `fantasy.Usage.CacheReadTokens` and `CacheCreationTokens` are read and used in three
  places:
  - in cost (`usageCost`, agent.go 2330-2335);
  - in context size (`contextTokens`, 2373-2375);
  - in a telemetry event (`eventTokensUsed`, `crush/internal/agent/event.go` 26-38, F-NE9N).
- **Gap.** These numbers are **not persisted per turn**. The session stores only the latest `PromptTokens`,
  `CompletionTokens` and the summed `Cost` (`crush/internal/session/session.go` 51-65, F-ND8R). Per-turn cache
  measurement needs a new column or table, or a log line in `OnStepFinish` (agent.go 1278-1280).
- **Effect of a mid-context edit.** The system and tools prefix still hits the cache, because it has its own
  breakpoint. Everything after the edited block is re-written at the cache-write price. This is why batching
  edits pays off. There are no intermediate breakpoints, so an early edit loses the whole conversation prefix.

## 6. Token counting and triggers

- **Context size.** It is tracked per step. `OnStepFinish` calls `updateSessionUsage` and
  `updateSessionTokenCounters` (agent.go 1278-1285, 2337-2384), which set `PromptTokens` to the last step's
  full context (input + cache read + cache write).
- **Missing usage.** When the provider reports no usage, the fallback is a chars/4 estimate
  (`crush/internal/agent/usage_fallback.go` 18-54, 171-176, F-NK5R).
- **Trigger point.** The `StopWhen` closure (agent.go 1288-1309) already fires on a token threshold. A second,
  lower threshold ("cleanup at X%") can be added beside it. Alternatively, the check can go into `PrepareStep`
  to apply queued ops before the next request, without stopping the turn.
- **External hooks.** TurnStart, TurnEnd, PreCompact and PostCompact are shell commands with a JSON payload on
  stdin (`crush/internal/hooks/runner.go` 190-243, F-M938; events.go 5-37, 89-110). The payload has no token
  counts, and lifecycle hooks cannot return message edits. Only tool hooks can rewrite tool input or output
  (`crush/internal/agent/hooked_tool.go` 54-107, F-NKHZ).
- **In-process events.** Session saves publish pubsub updates (`publishSessionUpdate`, session.go 316-323), so
  an in-process subscriber could watch `PromptTokens`.

## 7. Memory / storage

- **Storage.** SQLite holds the `sessions` and `messages` tables (initial.sql 47-57; sqlc code in
  `crush/internal/db/messages.sql.go`, F-MAVP). Messages beyond the summary are kept forever. Sessions have a
  `ParentSessionID` for sub-sessions (session.go 51-65).
- **Memory feature.** There is none: no file matches `*memor*`. Todos are stored per session (session.go 35-39).
- **Folded blocks.** They could live either in a new `folds(key, session_id, block_id, content)` table, or as a
  new `ContentPart` type (e.g. `Folded{Key, Stub, Original}`) in the existing parts JSON. The second option
  needs `unmarshalPart` support (message.go 853-876).
- **External retrieval.** Crush is a full MCP client (tools, resources, prompts:
  `crush/internal/agent/tools/mcp/tools.go` F-NH8M, `resources.go` F-NHBE). A Lynx MCP server can be configured
  to serve `LOAD F-…/C-…`. A `LOAD` op that runs inside the harness would call the MCP client directly.

## 8. Secondary model / subagents

- **Small model.** Config has a `small` slot (`config.SelectedModelTypeSmall`). `modelSet` gives each agent
  `{Large, Small}` (`crush/internal/agent/shared_models.go` 126-150, F-NF22). `generateTitle` already runs a
  one-shot `fantasy.NewAgent` on the small model (agent.go 2048-2100). `agentic_fetch` uses `smallOnlyModels`
  (`crush/internal/agent/agentic_fetch_tool.go` 161, F-NK10).
- **Subagents.** The `agent` tool goes through `coordinator.runSubAgent` (coordinator.go 2272-2346, F-NE5X).
  Each subagent gets a child session, inherits approvals and rolls its cost up to the parent.
- **Template for cleanup.** `summarize` (agent.go 1621-1673) builds a side-call agent with its own system prompt
  over the replayed history. A cleanup call on `models.Small` that returns an op list is a direct copy of this
  pattern.

## 9. Protected parts

- **System prompt.** It is separate: `WithSystemPrompt`, plus an optional prefix system message
  (agent.go 971-976, 1113-1115).
- **User messages.** They have `Role == message.User`. Generated continuations are marked
  `TextContent.Hidden` (content.go 83-84; `crush/internal/message/hidden.go` 7-16, F-M9SV). Host context and
  notes sit apart in `TextContent.Context` (content.go 85-88).
- **Reports and shell output.** Subagent reports and shell commands are folded into user text at replay
  (content.go 720-739). They are user-role but not typed by the user.
- **Recent turns.** They are identifiable by position in `prepared.Messages`. The cache code already uses
  "last 2 messages" (agent.go 1108).
- **Caveat.** The summary message is re-roled to `User` on replay (agent.go 2017). A protection rule must check
  `IsSummaryMessage`, not the role alone.

## 10. Extension mechanism

- **No Go plugin API.** Extension points are:
  - shell hooks: PreToolUse and PostToolUse can rewrite tool I/O; lifecycle hooks are notify-only, except that
    PreCompact can block (hooks/events.go 5-37);
  - MCP servers;
  - skills;
  - prompt overrides (`a.prompts`, agent.go 255-257).
- **What works without a fork.**
  - A Lynx MCP server for `LOAD`.
  - A PostToolUse hook that shortens tool output before it is stored (hooked_tool.go 86-90).
  - A PreCompact hook that blocks or watches compaction.
- **What needs a fork.** Block-ID rendering, the op parser and stripper, the op queue, batched application in
  `PrepareStep`, the cleanup trigger and per-turn cache logging all need core changes in `internal/agent` and
  `internal/message`.

## 11. Effort estimate

**Integration points:**
1. Render block IDs in `ToAIMessage` or `preparePrompt` (content.go 702-831; agent.go 1837-1953), about 80 LOC
   plus the ID codec (about 60 LOC).
2. Parse and strip the op block in `OnStepFinish`, with optional buffering in `OnTextDelta`
   (agent.go 1171-1177, 1251-1287). About 120 LOC.
3. A per-session op queue on `sessionAgent` (next to `messageQueue`/`notes`, agent.go 265-269), applied in
   `PrepareStep` and by a new `applyFolds` step in `preparePrompt`. About 150 LOC.
4. Fold storage: a new part type or a `folds` table plus a migration and sqlc queries. About 150 LOC.
5. A cleanup trigger beside `StopWhen` (agent.go 1288-1309) and a small-model cleanup pass modelled on
   `summarize` (agent.go 1588-1749). About 200 LOC.
6. Per-turn cache logging or persistence in `OnStepFinish` (agent.go 1278-1280). About 50 LOC.
7. `LOAD` through the MCP client or the Lynx server. About 60 LOC.

**Size:** about 800-900 LOC of Go plus tests.

**Main risks:**
- `agent.go` is a 2771-line file with heavy concurrency logic (queueing, cancel marks, recursive `Run`). Rebasing
  a fork on upstream will be painful.
- Fold state must agree with `SummaryMessageID` slicing and with tool-call/result pairing. Strict-adjacency
  providers lock the session on a mismatch (agent.go 1849-1857).
- The UI shows streamed op blocks unless they are buffered.
- Cache numbers live only in telemetry today.

**Rating: 3/5.** The architecture is favourable:
- one choke point (`PrepareStep`);
- DB-backed messages with UUIDs;
- an existing token trigger, small-model side calls and a summary pass to copy;
- an MCP client for `LOAD`.

The work is still a fork. The hook system cannot touch the message list. The changes are mostly additive and
confined to two packages, but they sit inside the most concurrency-sensitive function of the codebase.

## Key files

| path | lines | UID | role |
|---|---|---|---|
| crush/internal/agent/agent.go | 1049-1142 | F-NDTK | `PrepareStep`: per-step context choke point, cache markers |
| crush/internal/agent/agent.go | 1171-1287 | F-NDTK | stream callbacks (`OnTextDelta`, `OnStepFinish`): strip point, usage |
| crush/internal/agent/agent.go | 1288-1309, 60-62 | F-NDTK | `StopWhen` auto-summarize token trigger and thresholds |
| crush/internal/agent/agent.go | 1588-1749 | F-NDTK | `summarize`: side-call compaction, `SummaryMessageID` |
| crush/internal/agent/agent.go | 1751-1792 | F-NDTK | cache_control options, last-tool marker |
| crush/internal/agent/agent.go | 1837-1953, 1999-2021 | F-NDTK | `preparePrompt`, `getSessionMessages`: DB to fantasy history |
| crush/internal/agent/agent.go | 2330-2384 | F-NDTK | cost, contextTokens, session token counters |
| crush/internal/message/content.go | 320-337, 702-831 | F-M9M5 | Message/Part model, `ToAIMessage` render point |
| crush/internal/message/message.go | 302-337, 680-704 | F-M9RX | message create (UUID), `ListFromSummary` |
| crush/internal/session/session.go | 51-65 | F-ND8R | Session (tokens, cost, SummaryMessageID) |
| crush/internal/agent/cache_warmer.go | 15-86 | F-5Y37D | cache warming |
| crush/internal/agent/event.go | 26-38 | F-NE9N | cache read/write tokens (telemetry only) |
| crush/internal/agent/usage_fallback.go | 18-54 | F-NK5R | token estimate fallback |
| crush/internal/hooks/events.go | 5-110 | F-M92A | hook events incl. PreCompact/PostCompact |
| crush/internal/agent/hooked_tool.go | 54-107 | F-NKHZ | tool hooks that can rewrite output |
| crush/internal/agent/shared_models.go | 126-150 | F-NF22 | large/small model slots |
| crush/internal/agent/coordinator.go | 1906-1926, 2272-2346 | F-NE5X | manual Summarize, subagent runner |
| crush/internal/agent/tools/bash.go | 61, 567-590 | F-NG6S | tool output truncation with spill file |
| crush/internal/db/migrations/20250424200609_initial.sql | 47-57 | F-MA7Z | messages table schema |
