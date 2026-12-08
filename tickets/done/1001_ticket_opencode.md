# 1001 analysis: opencode

Source: Lynx source `opencode` (OpenCode V2 monorepo, TypeScript, Effect-based; `packages/core`, `packages/ai`,
`packages/plugin`, `packages/schema`). All evidence below comes from the `Lynx_Search_Agents` index.

## Summary

OpenCode is a very good fit. Every primary model request goes through one function,
`SessionModelRequest.prepare`, and that function runs a public, mutable plugin hook (`session.hook("context")`) on
the complete `system` and `messages` list just before dispatch. Each message keeps its stable `msg_...` ID and its stored
metadata (read-only) during the hook. Cache read and write tokens are already normalized for every provider and stored on
every assistant message. History is an append-only, event-sourced SQLite store that cannot be edited in place. So FOLD,
REPL, LOAD and DROP have to be render-time transforms that a plugin keeps in its own storage, and that model works well
for recoverability. The one weak spot is stripping the op block from the stored assistant message: no hook rewrites a
finished response, so the block has to be stripped at render time, or the ops have to come in as a tool call.
**Rating: 2/5. Plugin, no fork needed** (one optional small core patch for a cleaner trigger).

## 1. Context assembly

- **Choke point**: `SessionModelRequest.prepare` in `packages/core/src/session/model-request.ts` lines 374-565
  (F-3F4NG). It is used for `primary`, `compaction`, `generate` and `title` (lines 571-576). It runs the plugin hook
  (lines 393-411), strips the metadata (lines 446-452), applies media bounding (`boundMedia`, `unsupportedParts`), and
  builds the `ai.request` (lines 427-462).
- **Transcript build**: `baseTranscript` (lines 112-141, F-3F4NG) turns the stored `SessionMessage.Info[]` into AI
  `Message`s with `toLLMMessages` and adds each stored message's `metadata` to the matching request message
  (lines 133-139). The system prompt is two `SystemPart`s: the agent or default system prompt, then the joined
  instructions (lines 122-132).
- **Caller**: `runStep` in `packages/core/src/session/runner/llm.ts` lines 269-332 (F-3F51R). It loads the context,
  calls auto-compaction (line 292), builds the transcript (lines 300-306) and calls `context.request.primary` (lines
  307-321).
- **History load**: `SessionContext.load` (`packages/core/src/session/context.ts` lines 252-268, F-3F4T6) calls
  `SessionHistory.entriesForRunner`. That function starts history at the latest completed compaction
  (`latestCompaction`, `packages/core/src/session/history.ts` lines 83-116, F-3F5PD).
- **Data model** (`packages/schema/src/session-message.ts`, F-3FYHY):
  - `Info` is a tagged union of `user`, `synthetic`, `system`, `skill`, `shell`, `assistant`, `compaction`, `idle`,
    `agent-switched`, `model-switched` and `location-switched` (lines 313-338).
  - `Assistant.content` is an array of `text`, `reasoning` and `tool` parts (lines 207-231). A tool part holds the call
    and its result state (lines 173-186).
  - Rendering to the provider format happens in `toLLMMessage` (`packages/core/src/session/runner/to-llm-message.ts`
    lines 274-361, F-3F56E).
  - A completed compaction is rendered as a `<conversation-checkpoint>` user message (lines 321-358).

## 2. Existing context management

- **Compaction** lives in `packages/core/src/session/compaction.ts` (F-3F4HR).
  - Settings: `auto`, `buffer`, `keep` (verbatim tail tokens) and `background` (lines 44-52).
  - Triggers: `auto`, `overflow` and `manual` (`/compact`) (lines 61-65).
  - The auto trigger fires when the estimate passes `calculateCeiling`, which is window minus max(15 %, 16k) (lines
    1222-1230). The check is in `compact` (lines 310-320). Before each step it is called from `runStep` (llm.ts line
    292). On a provider overflow it is called through `recoverOverflow` (llm.ts lines 367-373, step.ts lines 240-252).
- **Background precompute**: a summary starts 60k tokens before the ceiling and only while the cache is still warm
  (`PRECOMPUTE_LEAD`, `CACHE_MARGIN`, lines 158-167; called at llm.ts lines 298 and 386).
- **Model**: the `compaction` agent's model if one is configured, otherwise the session model (`selectModel`, lines
  287-308). A "native" provider compaction is also supported (line 323).
- **What is kept**:
  - A structured summary from a fixed template (lines 178-217).
  - A verbatim tail of `keep` tokens (`splitConversation`, `recentStart`, lines 1067-1105).
  - Recent user messages (`recentUserMessages`, lines 1162-1179).
- **Storage**: a `compaction` message row (`CompactionCompleted`, session-message.ts lines 272-283). Older rows stay in
  the DB and are only cut off at load time.
- **Tool output truncation**: `ToolOutput.truncate`, 2000 lines / 50 KiB. Overflow goes to retained files for 7 days
  (`packages/core/src/tool-output.ts` lines 13-36, F-3EQ9R). It is applied per tool result in step.ts line 164
  (F-3F55G).
- **Media pruning**: images and audio/video over their budgets are replaced by a placeholder
  (`IMAGE_REMOVED`, `boundMedia`, model-request.ts lines 52-59 and 283-321).
- **Plugin override**: the `compaction` hook can set `result` and skip the model request
  (`packages/plugin/src/effect/session.ts` lines 54-57, F-3MHPP).
- **Not present**: no per-block pruning or folding, and no hint-based editing.

## 3. Response post-processing

- Streaming goes through `createStreamEventPublisher` (`packages/core/src/session/runner/publish-stream-event.ts`
  lines 107-330, F-6EWTD). Text is batched into `Text.Delta` events every 100 ms (lines 108, 190-224). When the text
  ends, the full text goes out as `SessionEvent.Text.Ended` (lines 252-281). The projector writes it to SQLite
  (`packages/core/src/session/projector.ts` lines 1195-1215, F-3F4C3).
- **No plugin hook rewrites a finished assistant message.** The old `MessageContentUpdated` event is marked
  "Replay-only: older releases allowed replacing completed assistant content"
  (`packages/schema/src/session-event.ts` lines 147-157, F-3FWY6). Stored history is append-only.
- Options:
  - (a) **Strip at render time.** In the `context` hook, remove the op block from earlier assistant text before every
    request. This is cache-safe: the stripped message is first sent as input on the next request, so its bytes are
    stable from then on.
  - (b) **Emit ops as a tool call** (`context_ops` tool registered through `ctx.tool.transform`,
    `packages/plugin/src/promise/tool.ts` lines 34-49 and 83-89, F-3MJW9). Nothing to strip, and the call can be
    hidden later by the same hook. This is the cleanest option.
  - (c) `http.response` or `experimental.ws.receive` hooks (session.ts lines 103-148, F-3MHPP) could rewrite the
    raw stream. This is fragile and not recommended.
- Streaming impact: the UI already streams the op text live, before any strip can happen (deltas go to `LiveText`,
  line 281). Option (b) avoids that.

## 4. Message identity

- Every stored message has a branded, ascending ID `msg_<ascending>` (session-message.ts lines 21-35). Tool parts
  have the provider call `id` (line 176). Text and reasoning parts have only an `ordinal`, stored as the
  `(message_id, ordinal)` primary key in `session_part` (`packages/core/src/session/sql.ts` lines 86-125, F-3F5JN).
- AI request messages keep `id: message.id` (to-llm-message.ts lines 297-304). The hook sees that `id` and the stored
  `metadata` (model-request.ts lines 133-139; type `SessionRequestMessage`, session.ts line 27).
- A short checkable block ID such as `B-7K3Q` can be derived deterministically from `msg_...` or the tool call id. It
  can be rendered as a text prefix inside the hook only. The UI, persistence and provider format are not touched,
  because the DB is never changed and the hook output goes only to the provider. Metadata is stripped before dispatch
  (lines 448-452).
- Caveat: `Message.system(...)` items for `system`-type messages carry no id (to-llm-message.ts line 308). Blocks there
  need a positional fallback.

## 5. Prompt caching

- **Breakpoints**: caching is on by default as `cache: "auto"`. Up to 4 breakpoints are placed: the last tool, the
  first system part, the last system part, and the final message boundary, which rolls forward every request
  (`packages/ai/README.md` lines 1779-1813, F-3MMSD). The Anthropic lowering enforces the cap
  (`packages/ai/src/protocols/anthropic-messages.ts` lines 461-471, F-3N95Z). Manual `CacheHint`s on parts are kept and
  count against the cap (README lines 1833-1845). The TTL comes from `model.cache.ttl` (model-request.ts line 444).
- **Usage**: normalized `cacheReadInputTokens` and `cacheWriteInputTokens` for all providers (README line 1857). These
  are mapped to `TokenUsage.cache.{read,write}` (`packages/core/src/session/usage.ts` lines 11-19, F-3F42Q) and stored
  on every assistant message (`tokens`, session-message.ts line 242). They are published in `Step.Ended` (step.ts
  lines 368-381) and summed per session (projector.ts lines 956-966).
- **Cache awareness already exists**: background compaction runs only while the cache is warm (compaction.ts lines
  164-167). A `warming` plugin sends keep-alive pings (`packages/core/src/plugin/warming.ts` lines 1-60, F-3F0GY). The
  instruction order is chosen to keep the cache prefix stable (context.ts lines 227-246).
- **Mid-context edit**: one FOLD at position k invalidates the cached prefix from k on. The next request pays a
  cache write for everything after k. Batching ops (one rewrite at the threshold) is therefore the right policy. The
  render must be byte-identical between batches, so fold state must be persisted, not recomputed differently.
- Risk: OpenAI/WebSocket "session" transport is stateful (`webSocket: "session"`, llm.ts line 319;
  `transport.bind`, model-request.ts lines 513-537). Whether a changed prefix forces a full resend there was not
  checked.

## 6. Token counting and triggers

- `estimatePrompt` returns `{measured, estimated}`. `measured` is the last assistant's provider-reported input, output
  and cache tokens; `estimated` is about 4 characters per token for the messages since then (compaction.ts lines
  1186-1215). `estimateContext` (line 1183) and the model window (`inputWindow`, lines 1244-1245) are exported.
- **Hook points for an external trigger**:
  - The `context` hook runs on every primary request. A plugin can compute the size there (from `msg.metadata` or
    its own estimate) and apply the queued ops once a threshold is passed. This is the simplest option.
  - `ctx.event.subscribe` (`packages/plugin/src/promise/event.ts` lines 7-11, F-3MJX7) streams server events, such as
    step end with tokens. A plugin can fire the cleanup model asynchronously there.
  - `experimental.idle` runs when the session goes idle (session.ts lines 192-207). That is a good time for a
    background cleanup pass with a small model (README lines 126-147, F-3MJF4).
- Not available: a dedicated "context threshold reached" event. The auto-compaction check is internal (llm.ts line 292).

## 7. Memory / storage

- Session store: SQLite tables `session_message` and `session_part` (sql.ts lines 86-125, F-3F5JN), accessed through
  `SessionStore` and `SessionHistory`.
- **Plugin storage**: `ctx.storage.get/set/remove/scan` with JSON values (`packages/plugin/src/promise/storage.ts`
  lines 4-9, F-3MK7K). This is the natural place for the FOLD memory (`key -> {blockId, msgId, original text}`) and for
  the op queue.
- Originals stay recoverable without any copy, because stored history is never changed (section 3). A FOLD only needs
  `{msgId, partOrdinal, key, stub}`.
- External retrieval: plugins have `ctx.mcp` (plugin.ts line 48, F-3MJY5), and MCP tools are part of the tool
  snapshot (context.ts lines 109, 170). LOAD can call a Lynx MCP server or insert storage content as a new block in the
  hook.

## 8. Secondary model / subagents

- `ctx.experimental.generate` runs stateless generation with any model, with no session or tools (plugin.ts lines
  39-40, F-3MJY5). This fits a cleanup model that reads the block list and returns ops.
- A small model already exists: `model.small(providerID)` and a minimal reasoning variant are used for titles
  (context.ts lines 127-162, 274-287).
- Dedicated agents: `compaction` and `title`. Each can have its own model (compaction.ts lines 292-301;
  `packages/core/src/plugin/agent.ts` line 96, F-3EZF4).
- A subagent tool exists (`packages/core/src/tool/plugin/subagent.ts`, F-3ENPZ). It also uses the `context` hook (line
  236).

## 9. Protected parts

- System prompt: a separate `system: SystemPart[]` array, outside `messages` (session.ts line 36). Instructions carry
  `metadata.experimental.instructions` (lines 32-35).
- User messages: the stored type `user` maps to role `user` with `id` (to-llm-message.ts lines 289-302).
  `synthetic`, `skill`, `shell` and `location-switched` messages also render as role `user`. To tell them apart, read
  the stored type from the hook's `metadata` or look the `id` up in history.
  - Open point: the stored `type` is not in the hook message directly. One lookup through `ctx.session` / storage is
    needed, or a cache filled from events.
- Recent turns: messages are in order, and `idle` markers end turns (session-message.ts lines 300-311). "Last N
  turns" means the last N user messages and everything after them.

## 10. Extension mechanism

- **Plugin API**: a Promise or Effect plugin with `define({id, setup})` (plugin.ts lines 69-76, F-3MJY5). Hooks:
  `context`, `compaction`, `generate`, `title`, `model.request`, `http.*`, `ws.*`, `retry` and `experimental.idle`
  (`packages/plugin/src/promise/session.ts` lines 209-225, F-3MJSF).
- The `context` hook is documented as "mutable immediately before provider dispatch" (README lines 113-119).
- Built-in plugins already use the `context` hook to rewrite the system prompt and tools: `optimize.ts` lines 77-91
  (F-3EZVB), `subagent.ts`, `warming.ts`, `goal.ts`.
- Tools: through `ctx.tool.transform` (tool.ts lines 34-49).
- **No fork needed.** Optional core patch: a public "context size" or "pre-compaction" hook, so cleanup can run before
  built-in auto-compaction, and a way to raise or disable auto-compaction (`State.Transformable<Editor>.configure`,
  compaction.ts lines 54-56 and 73; plugins can already reach it through observers,
  `packages/core/src/config/plugin/observers.ts` line 64, F-6ESH2).

## 11. Effort estimate

Integration points:
1. `context` hook (model-request.ts lines 393-411): render block IDs, apply folds, stubs, LOADs and DROPs, strip op
   blocks, and keep system, user requirement and last 1-2 turn messages unchanged.
2. A `context_ops` tool (or text op parser) that only adds ops to a queue in `ctx.storage`.
3. A trigger: a threshold check inside the hook plus a cleanup pass on `experimental.idle` or event subscribe, using
   `ctx.experimental.generate` with a small model.
4. Cache measurement: read `tokens.cache.read/write` from step-end events and log them per turn.
5. Config: set `compaction.buffer` larger, or turn auto off, so built-in compaction does not interfere.

Size: about 600-900 LOC TypeScript for the plugin (ID codec with Luhn mod 32 about 80, render and fold engine about
250, op parser and queue about 150, trigger and cleanup prompt about 150, metrics about 80, tests). An optional core
patch would be under 100 LOC.

Main risks:
- The hook API is partly "experimental". The V2 codebase moves fast.
- The hook runs on every request, so rendering must be deterministic and fast. Messages are converted to hook shape
  on every call (model-request.ts lines 393-402).
- Auto-compaction can collapse the history under the plugin. It is checked before the hook runs (llm.ts lines
  291-298).
- Op text streams to the UI before it is stripped (unless ops come in as a tool call).
- The size estimate inside the hook does not see the plugin's own folds: built-in `estimatePrompt` runs on unfolded
  history (llm.ts line 291). Auto-compaction may therefore trigger too early, unless the buffer is tuned or a core
  patch is applied.
- Stateful WebSocket transport behaviour after a prefix change was not verified.

**Rating: 2/5.** All required primitives exist as public plugin surfaces: one choke point with mutable messages and
stable IDs, plugin storage, MCP access, a stateless small-model call, cache-usage numbers on every turn, and an
idle/event trigger. Append-only history makes FOLD naturally lossless. The work is mostly writing a deterministic
render-time transform plus a trigger. The two things left are making sure the built-in auto-compaction does not
interfere and choosing tool-call ops over text ops. Neither needs a fork.

## Key files

| path | lines | UID | role |
|---|---|---|---|
| opencode/packages/core/src/session/model-request.ts | 112-141, 374-576 | F-3F4NG | transcript build and single request choke point with `context` hook |
| opencode/packages/core/src/session/runner/llm.ts | 269-390 | F-3F51R | step loop: load, auto-compact, build request, precompute |
| opencode/packages/core/src/session/runner/to-llm-message.ts | 274-368 | F-3F56E | stored message to provider message (ids kept) |
| opencode/packages/schema/src/session-message.ts | 21-35, 173-338 | F-3FYHY | message and part data model, `msg_` IDs, tokens |
| opencode/packages/core/src/session/compaction.ts | 44-176, 287-340, 1186-1245 | F-3F4HR | compaction settings, triggers, estimate, ceiling |
| opencode/packages/core/src/session/history.ts | 83-152 | F-3F5PD | history load from latest compaction |
| opencode/packages/core/src/session/context.ts | 122-268 | F-3F4T6 | selection, instruction order, small-model choice |
| opencode/packages/core/src/session/runner/step.ts | 148-178, 356-381 | F-3F55G | provider stream, tool truncation, Step.Ended with usage |
| opencode/packages/core/src/session/runner/publish-stream-event.ts | 107-330 | F-6EWTD | text delta batching, Text.Ended |
| opencode/packages/core/src/session/usage.ts | 11-67 | F-3F42Q | cache read/write token normalization |
| opencode/packages/core/src/session/sql.ts | 86-125 | F-3F5JN | SQLite message/part tables |
| opencode/packages/schema/src/session-event.ts | 147-157 | F-3FWY6 | content replacement is replay-only |
| opencode/packages/ai/README.md | 1779-1857 | F-3MMSD | cache policy and breakpoints |
| opencode/packages/ai/src/protocols/anthropic-messages.ts | 461-471 | F-3N95Z | Anthropic 4-breakpoint cap |
| opencode/packages/plugin/src/effect/session.ts | 26-57, 192-225 | F-3MHPP | session hook types (context, compaction, idle) |
| opencode/packages/plugin/src/promise/plugin.ts | 28-76 | F-3MJY5 | plugin context (storage, mcp, generate, event) |
| opencode/packages/plugin/src/promise/tool.ts | 34-89 | F-3MJW9 | plugin tool registration and hooks |
| opencode/packages/plugin/src/promise/storage.ts | 4-9 | F-3MK7K | plugin KV storage |
| opencode/packages/plugin/src/README.md | 96-147 | F-3MJF4 | documented `context` and `experimental.idle` hooks |
| opencode/packages/core/src/plugin/optimize.ts | 69-94 | F-3EZVB | built-in example of `context` hook rewriting |
| opencode/packages/core/src/tool-output.ts | 13-36 | F-3EQ9R | tool output truncation limits |
