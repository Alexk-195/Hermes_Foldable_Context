# 1001 analysis: cline

## Summary
Cline (this snapshot) is a Bun monorepo. The VS Code extension (`apps/vscode`) no longer has its own task loop:
it hosts `ClineCore` from the SDK (`sdk/packages/core`), which drives `AgentRuntime` (`sdk/packages/agents`).
All model requests pass through one choke point, `AgentRuntime.prepareModelRequest`. Plugins can hook into it
through a typed plugin API (message builders, `beforeModel`/`afterModel` hooks, tools, rules, MCP servers).
Compaction is stored as a separate "projection" sidecar while the canonical transcript stays intact, which is
close to FOLD semantics. Per-turn `cacheReadTokens`/`cacheWriteTokens` are stamped on every assistant message.
**Rating: 2/5. Plugin, no fork needed.** Two limits: discovered plugins run out of process, so they cannot
mutate the stored assistant message, and message IDs are not stable across persistence round-trips.

## 1. Context assembly
- **Single choke point**: `AgentRuntime.prepareModelRequest` builds `{systemPrompt, messages, tools}` from
  `this.state.messages` (`cloneMessages`). It then consumes queued user input, runs `prepareTurnForModelRequest`
  (compaction) and runs every `beforeModel` hook, which may replace `messages`/`tools`/`options`.
  `sdk/packages/agents/src/agent-runtime.ts:1671-1751` (F-4EZB). The `prepareTurn` result only changes the
  request, not `state.messages` (`:2254-2327`, F-4EZB).
- **Core wiring**: `SessionRuntimeOrchestrator` wraps `beforeModel`. It runs the user/plugin hook first and
  then `prepareMessagesForModelRequest`, which converts the result to provider messages, runs every registered
  plugin **message builder** in order, then `MessageBuilder.buildForApi` (the safety pass).
  `sdk/packages/core/src/runtime/orchestration/session-runtime-orchestrator.ts:1225-1240, 1297-1321` (F-40XX).
  The same `prepareProviderMessagesForApi` also produces `apiMessages` for the compaction trigger (`:1260-1282`).
- **Data model**: `AgentMessage {id, role: user|assistant|tool, content: AgentMessagePart[], createdAt, metadata,
  metrics, modelInfo}`. Parts are text, reasoning, media, tool-call and tool-result (`createMessage`
  `agent-runtime.ts:371-383`; assembly `:2042-2097`, F-4EZB). Core persists Anthropic-style
  `MessageWithMetadata` (text/thinking/tool_use/tool_result/file/image blocks). The codec converts between the
  two shapes: `sdk/packages/core/src/runtime/config/agent-message-codec.ts:20-170` (F-3ZZW).
- VS Code builds `CoreSessionConfig` (systemPrompt, compaction, hooks, extensionContext) in
  `apps/vscode/src/sdk/cline-session-factory.ts:1143-1194` (F-2T02) and starts `ClineCore` in
  `apps/vscode/src/sdk/vscode-session-host.ts:137-193` (F-2XF1).

## 2. Existing context management
- **Auto-compaction** (`createContextCompactionPrepareTurn`): it estimates request tokens (chars/3,
  `sdk/packages/shared/src/llms/tokens.ts:1-31`, C-PMC7). When the provider reported a higher real input count
  on the previous request, it scales the budget by that factor. It fires when the request exceeds
  `COMPACTION_TRIGGER_RATIO = 0.9` of max input. Modes: auto, manual, overflow_recovery. Strategies: `agentic`
  (LLM summary, default), `basic` (deterministic), or a user `compact()` callback.
  `sdk/packages/core/src/extensions/context/compaction.ts:268-709` (F-3S8H);
  ratio and `DEFAULT_PRESERVE_RECENT_TOKENS = 20_000` in `compaction-shared.ts:19,29` (F-3SE5).
- **Storage of compaction**: `createCompactionStateAwarePrepareTurn` saves a `SessionCompactionState` sidecar
  (compacted messages, source count, sha256 prefix hash). On later turns it projects that state over the
  canonical transcript: "projection + canonical tail" (`compaction.ts:768-844`, F-3S8H;
  `sdk/packages/core/src/session/models/session-compaction.ts:25-38, 140-198`, F-43JG). It is wired per
  session in `local-runtime-host.ts:845-930` (F-41EV) and persisted via
  `UnifiedSessionPersistenceService.persistSessionCompactionState` (`persistence-service.ts:338-343`, F-42R5).
  **The canonical transcript is never overwritten.** This is the same idea as FOLD's "original stays
  recoverable".
- **Summary message**: a user-role message with `metadata.kind = "compaction_summary"`, `displayRole: "system"`
  (`compaction-shared.ts:799-823`, F-3SE5).
- **Manual `/compact`** in VS Code: `apps/vscode/src/sdk/sdk-compaction.ts:56-127` (F-2TQK). This runs the same
  pipeline in manual mode and stores the sidecar.
- **Tool output truncation and stale-read rewriting** happen in `MessageBuilder.buildForApi` on a copy, never on
  history (`sdk/packages/core/src/session/services/message-builder.ts:114-229`, F-42KF). Limits:
  `DEFAULT_MAX_TOOL_RESULT_CHARS = 8_000` (`:29`), a total text budget, and a media budget. Outdated file reads
  are replaced only once reclaimable bytes reach `DEFAULT_MIN_OUTDATED_REWRITE_BYTES = 65_536`, and that
  decision is then kept ("sticky") (`:44`, `:388-471`, F-42KF). **This is an existing, cache-aware, batched,
  threshold-gated rewrite**, very close to the proposed queue.

## 3. Response post-processing
- The assistant message is assembled after the stream ends (`agent-runtime.ts:2042-2105`, F-4EZB). Then the
  `afterModel` hooks run with `assistantMessage: message` (`:2106-2114`), and `execute` stores the same object
  through `recordAssistantMessage` (`:1613-1630`; call at `:899-933`, C-11BTX). The hook's return value is only
  a stop control. An **in-process** hook could still mutate `message.content` in place before it is stored.
- **Limit**: plugins found on disk are loaded out of process (worker registry or subprocess sandbox,
  `sdk/packages/core/src/extensions/plugin/plugin-config-loader.ts:348-430`, F-3X4N). Hook payloads cross JSON
  IPC (`plugin-sandbox.ts:648-744, 1016-1070`, F-3XB7), so mutating the message in place does not reach the
  host. Only `extensions: [plugin]` in an SDK host config runs in process.
- **Streaming**: every `text-delta` is emitted at once as `assistant-text-delta` (`agent-runtime.ts:1828-1846`,
  F-4EZB). The UI therefore shows the op block while it streams. Hiding it needs a filter in the VS Code
  translator (`apps/vscode/src/sdk/message-translator.ts`, F-2WE4), which is core/app code.
- **Plugin-compatible alternative**: keep the op text in history and strip it in a message builder on every
  request (deterministic, so the cache stays stable). Or emit the ops through a registered tool (`context_ops`)
  instead of free text. Then nothing has to be stripped, and the tool result can be a one-line ack.

## 4. Message identity
- `AgentMessage.id = "msg_" + nanoid(8)` (`agent-runtime.ts:135-142, 371-383`, F-4EZB). The codec keeps
  `message.id`, but adds `_part_N` / `_tool_<id>` suffixes when it splits messages
  (`agent-message-codec.ts:27, 51-111`, F-3ZZW).
- **IDs are not durable**: the compaction hash leaves out `id`/`ts` because "the message codec regenerates
  [them] on every wire/storage round-trip" (`session-compaction.ts:82-104`, F-43JG).
- IDs and metadata are dropped in the provider shape: `agentMessagesToMessages` emits only `{role, content}`
  (`agent-message-codec.ts:146-170`, F-3ZZW). Nothing is rendered into the prompt today.
- The VS Code UI uses its own in-memory IDs (`apps/vscode/src/sdk/message-id-minter.ts:1-40`, F-2WW7), so
  rendering block IDs into the provider copy does not affect the UI.
- **Recommendation**: derive the block UID from a content hash (role plus normalized content, the same input
  as `sourceMessageHashInput`) and render it as a text prefix inside a message builder. It stays stable without
  touching persistence. Folds are stored keyed by that UID.

## 5. Prompt caching
- One message-level breakpoint: `buildAiSdkRequestMessages` puts `cache_control: ephemeral` on the last text
  part of the **last user message** (`sdk/packages/llms/src/providers/ai-sdk.ts:388-434`, F-4C7Y;
  `routing/anthropic-compatible.ts:94-177`, F-4BRW / C-108XW). Bedrock uses `cachePoint` instead
  (`ai-sdk.ts:408-411`). The system prompt is cached as part of the prefix; no separate breakpoint was found
  for it.
- **Usage is measured per turn**: the `usage` stream event updates `state.usage` and `lastRequestInputTokens`
  (`agent-runtime.ts:2002-2014, 2350-2368`, F-4EZB). `usageDelta` stamps per-request `metrics`
  (input/output/cacheRead/cacheWrite/cost) on each assistant message (`:449-494, 2098-2102`). These metrics are
  persisted and shown in VS Code (`message-translator.ts:2287-2288`, F-2WE4).
- A mid-context edit invalidates the cache from the edited block onward (prefix caching). Core already avoids
  this for stale reads through the 64 KiB batching threshold (section 2). Folds must be applied the same way:
  in batches, and sticky once applied.

## 6. Token counting and triggers
- The compaction trigger uses the estimate plus the provider's real previous count (`compaction.ts:304-397`,
  F-3S8H). The runtime passes `previousRequestInputTokens` to `prepareTurn` (`agent-runtime.ts:2277-2280`).
- Plugin-visible signals: the `onEvent` hook receives `usage-updated` and `assistant-message` events (with
  `metrics`), and `beforeModel` receives `snapshot` plus the full `request` (hook list in
  `sdk/.cline/skills/plugin.md:250-260`, F-35ZP; `HookBag` `agent-runtime.ts:326-334`). A message builder runs
  before every request and can compute its own estimate.
  **An external, token-based cleanup trigger is therefore possible inside a plugin.**
- There is no dedicated "context threshold reached" event. The plugin derives it from usage events.

## 7. Memory / storage
- Session store: SQLite/file session store plus compaction sidecars (`persistence-service.ts:43-654`, F-42R5;
  `sdk/packages/core/src/services/storage/sqlite-session-store.ts`, F-3GQV). No general memory/KV feature is
  exposed to plugins.
- The plugin `ctx` provides `cwd`, `workspaceInfo`, `session.sessionId`, `logger`, `telemetry` and `onDispose`,
  but no storage API (`sdk/packages/shared/src/extensions/contribution-registry.ts:159-220`, F-3ACR). Folded
  blocks would live in plugin-owned files, e.g. `<workspace>/.cline/folds/<sessionId>.json`.
- **External retrieval**: plugins can call `api.registerMcpServer` (stdio/SSE/HTTP), and the servers appear as
  tools (`contribution-registry.ts:71-144`, F-3ACR). A Lynx MCP server can be registered for `LOAD F-/C-`.
  VS Code also has its own McpHub (`vscode-session-host.ts:146-152`, F-2XF1).

## 8. Secondary model / subagents
- Compaction already supports a separate summarizer model, `CoreCompactionSummarizerConfig {providerId,
  modelId, ...}` (`sdk/packages/core/src/types/config.ts:139-170`, F-4278). It is resolved by
  `resolveSummarizerConfig` (`compaction-shared.ts:759-797`, F-3SE5) and called through
  `createHandlerAsync(...).createMessage` (`extensions/context/summary-generation.ts:1-45`, F-3SC9).
- A plugin can import `@cline/llms` `createHandlerAsync` itself and call a cheaper model for cleanup.
- Sub-agents and teams exist in core (`extensions/tools/team/*`), but VS Code disables them
  (`enableSpawnAgent: false, enableAgentTeams: false`, `cline-session-factory.ts:1160-1161`, F-2T02).

## 9. Protected parts
- The system prompt is a separate request field (`request.systemPrompt`, `agent-runtime.ts:1686`). It never
  appears in `messages`. A plugin can add op instructions to it with `registerRule`.
- A user turn start is detectable with `isTurnStartMessage`: role user, `metadata.userRunSpan !== 0`, not
  tool-result-only, not a summary (`compaction-shared.ts:289-341`, F-3SE5). Also available:
  `findFirstUserMessageIndex`, `findLastTurnStartIndex` and `isSafeCutBoundary` (`:310-366`). Tool results are
  role `tool` or tool_result-only user messages. Summaries carry `metadata.kind`.
- `basic` compaction already marks kept messages with `metadata.compaction = "preserved"`
  (`basic-compaction.ts:419`, F-3SAD). **System prompt, user messages and recent turns can be told apart
  reliably.**

## 10. Extension mechanism
- The plugin API is designed for this. The guide says builders are for "custom compaction policies ...
  reshaping context" (`sdk/.cline/skills/plugin.md:302-324`, F-35ZP). Capabilities: `tools`, `hooks`,
  `messageBuilders`, `rules`, `commands`, `mcp`, etc. (`contribution-registry.ts:125-144, 222-230`, F-3ACR).
- There is a working example: `sdk/examples/plugins/custom-compaction.ts:1-80` (F-384A).
- VS Code loads plugins: `configExtensions` defaults to `RUNTIME_CONFIG_EXTENSION_KINDS`, which includes
  `"plugins"`; only `hooks` is filtered out (`sdk/packages/shared/src/session/runtime-config.ts:4-19`, F-3D0D;
  `vscode-session-host.ts:161-171`, F-2XF1 / C-KYC3). Plugins are discovered in `.cline/plugins/` and
  `~/.cline/plugins/` (`plugin.md:357-375`).
- **What would need a core change (optional)**: (a) hiding the op block in the streaming UI; (b) changing the
  stored assistant message from an out-of-process plugin; (c) having core compaction respect fold state
  (core compaction runs on canonical messages before builders, `session-runtime-orchestrator.ts:1260-1282`).

## 11. Effort estimate
**Integration points (all in one plugin)**
1. `registerMessageBuilder("block-ids-and-folds")`: render content-hash UIDs, apply committed folds/REPL stubs,
   strip op blocks, protect the first user message and the last 1-2 turns.
2. `registerTool("context_ops")` (FOLD/REPL/LOAD/DROP) as the main op channel. Ops are queued.
3. `hooks.onEvent`: track `usage-updated`/`assistant-message` metrics. Commit the queue when tokens pass a
   threshold, preferring early blocks so the cache miss happens once. Log cache read/write per turn.
4. Optional cleanup agent: `@cline/llms` `createHandlerAsync` with a small model, triggered by the threshold.
5. `registerMcpServer` (Lynx) plus a fold store JSON per session for LOAD.
6. `registerRule` for the system-prompt instructions.

**Size**: about 700-1000 LOC TypeScript for the plugin plus tests. Optional core patch for the UI filter or
fold-aware compaction: about 100-200 LOC.

**Main risks**
- The builder runs at least twice per request (trigger estimate and real request), so it must be pure and
  deterministic. A non-deterministic render breaks the cache on every turn.
- Out-of-process plugins serialize the whole message list over IPC on every request. On long sessions this
  costs latency (`plugin-sandbox.ts:960-1001`, F-3XB7).
- Built-in auto-compaction (agentic summary) can summarize away the block structure. Recommendation: disable
  auto-condense, or keep folds below its 0.9 trigger.
- `MessageBuilder.buildForApi` runs after plugin builders and can still truncate or rewrite blocks, including
  rendered IDs inside tool results (`message-builder.ts:189-229`, F-42KF).
- Message IDs are not durable (section 4), so block identity must be content-derived.

**Rating: 2/5.** Context management in Cline is SDK-based with clear seams. One choke point, a
projection-based compaction store, a typed plugin API with message builders, tools, hooks and MCP
registration, per-turn cache metrics, and an existing precedent for batched, sticky rewrites are all in place.
The whole idea can ship as a plugin without forking. The point is not 1 because of the out-of-process plugin
boundary (no in-place response edit, IPC cost), the streaming UI showing op text, and possible conflict with
built-in compaction. A tool-based op channel avoids most of this.

## Key files
| path | lines | UID | role |
|---|---|---|---|
| sdk/packages/agents/src/agent-runtime.ts | 1671-1751, 2254-2327 | F-4EZB | request choke point, prepareTurn |
| sdk/packages/agents/src/agent-runtime.ts | 1772-2117, 1613-1630 | F-4EZB | streaming, message assembly, afterModel, record |
| sdk/packages/agents/src/agent-runtime.ts | 449-494, 2002-2014, 2350-2368 | F-4EZB | per-turn usage/cache metrics |
| sdk/packages/core/src/runtime/orchestration/session-runtime-orchestrator.ts | 1225-1321 | F-40XX | beforeModel wrapper, plugin message builders |
| sdk/packages/core/src/runtime/host/local-runtime-host.ts | 845-930 | F-41EV | compaction wiring + sidecar persistence |
| sdk/packages/core/src/extensions/context/compaction.ts | 268-709, 768-844 | F-3S8H | auto/manual compaction, projection state |
| sdk/packages/core/src/extensions/context/compaction-shared.ts | 19-29, 289-366, 759-823 | F-3SE5 | trigger ratio, turn detection, summarizer |
| sdk/packages/core/src/session/models/session-compaction.ts | 25-198 | F-43JG | compaction sidecar, prefix hash, id volatility |
| sdk/packages/core/src/session/services/message-builder.ts | 29-44, 114-229, 388-471 | F-42KF | API-safe copy, truncation, sticky rewrites |
| sdk/packages/core/src/runtime/config/agent-message-codec.ts | 20-170 | F-3ZZW | message shapes, id handling |
| sdk/packages/llms/src/providers/ai-sdk.ts | 388-434 | F-4C7Y | cache breakpoint on last user msg |
| sdk/packages/llms/src/providers/routing/anthropic-compatible.ts | 94-177 | F-4BRW | cache_control construction |
| sdk/packages/core/src/types/config.ts | 139-170 | F-4278 | compaction + summarizer config |
| sdk/packages/core/src/extensions/context/summary-generation.ts | 1-45 | F-3SC9 | side-model call pattern |
| sdk/packages/shared/src/extensions/contribution-registry.ts | 125-230 | F-3ACR | plugin API (builders, tools, MCP) |
| sdk/packages/core/src/extensions/plugin/plugin-config-loader.ts | 348-430 | F-3X4N | out-of-process plugin loading |
| sdk/packages/core/src/extensions/plugin/plugin-sandbox.ts | 648-1070 | F-3XB7 | JSON IPC for hooks/builders |
| sdk/.cline/skills/plugin.md | 250-324 | F-35ZP | hook table, message builder docs |
| sdk/examples/plugins/custom-compaction.ts | 1-80 | F-384A | example compaction plugin |
| apps/vscode/src/sdk/cline-session-factory.ts | 1143-1194 | F-2T02 | VS Code session config |
| apps/vscode/src/sdk/vscode-session-host.ts | 137-193 | F-2XF1 | ClineCore host, plugins enabled |
| apps/vscode/src/sdk/sdk-compaction.ts | 56-127 | F-2TQK | manual /compact in VS Code |
