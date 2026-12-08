# 1001 analysis: fantasy_lib

Source: `fantasy_lib` (Go library `charm.land/fantasy`, used by Crush). This is a library, not a harness:
every point is judged by the hooks, interfaces and callbacks the library gives a harness built on it. Points
that belong to the application are marked **not in scope of the library**. All evidence was gathered with the
`Lynx_Search_Agents` tools, `source=fantasy_lib`.

## Summary

fantasy_lib is a stateless agent loop (`agent.Generate` / `agent.Stream`) over a small `LanguageModel`
interface, plus provider adapters. It has no compaction, no session store, no message IDs and no token
counting of its own. It does have two good extension points. `PrepareStep` lets the harness replace the
complete message list, the model and the system prompt before every model call. Because `LanguageModel` has
only six methods, a decorator around it can rewrite `Call.Prompt` and filter the stream before the agent sees
it. Anthropic `cache_control` is set per part or per message through `ProviderOptions`, and cache read and
creation tokens come back in `Usage` for every step. The whole idea can be built on top of the library with
**no fork** (plugin / wrapper style). The block store, IDs, op queue and trigger logic all belong to the
harness. **Rating: 2/5 from the library's side.**

## 1. Context assembly

- One choke point per step. `Generate` and `Stream` both rebuild the input on every loop iteration as
  `stepInputMessages := append(initialPrompt, responseMessages...)`:
  `fantasy_lib/agent.go:450` (Generate) and `:916` (Stream), F-5371C.
- `initialPrompt` comes from `createPrompt(system, prompt, messages, files)`. It puts the system message first,
  then the `AgentCall.Messages` the caller passed in (the harness's history), then the new user prompt:
  `agent.go:1219-1259`, F-5371C.
- The final `Call{Prompt: stepInputMessages, ...}` goes to `LanguageModel.Generate` / `Stream`:
  `agent.go:529-542` and `:984-997`, F-5371C. Each provider translates it, e.g. Anthropic `toPrompt`:
  `providers/anthropic/anthropic.go:896ff`, F-53837.
- Data model (`content.go`, F-537CP):
  - `Message{Role, Content []MessagePart, ProviderOptions}`: `content.go:143-147`. Roles are
    system/user/assistant/tool: `:131-140`.
  - Parts: `TextPart` `:188-191`, `ReasoningPart` `:204-207`, `FilePart` `:220-225`, `ToolCallPart`
    `:238-244`, `ToolResultPart` (with `ClientMetadata`) `:257-263`.
  - Output side: `Content` interface `:359-361`, with `TextContent`, `ToolCallContent` and `ToolResultContent`
    at `:364-471`. They are turned into messages by `toResponseMessages`, which emits one assistant message plus
    one tool message per step: `agent.go:685-772`, F-5371C.
- The harness owns the history. The library only keeps `responseMessages` for the duration of one
  `Generate`/`Stream` call (`agent.go:446`, `:906`) and returns them as `AgentResult.Steps[].Messages`
  (`agent.go:22-25`, `:328-335`).

## 2. Existing context management

- **None in the library.** A regex search for compact|summariz|truncat|prune|context window finds only
  truncated-stream / truncated-tool-argument handling (`agent.go:1574`, `:1703`, F-5371C) and Anthropic
  "summarized thinking" display options (`providers/anthropic/provider_options.go:32-33`, F-53829).
- The library detects context overflow but does not handle it. `ProviderError` has `ContextUsedTokens`,
  `ContextMaxTokens` and `ContextTooLargeErr`, plus `IsContextTooLarge()`: `errors.go:45-47`, `:130-133`,
  F-53TA7. The Anthropic provider fills them by parsing the error text (`providers/anthropic/error.go:141-149`,
  F-5381B), and so does kronk (`providers/kronk/error.go:15`, `:41-43`, F-53AVM). A harness can use this as
  a last-resort "must clean up now" signal.
- Compaction and summarization are therefore **not in scope of the library**. In this stack they live in Crush.

## 3. Response post-processing

There are three options, in increasing order of cleanliness:

1. **Stream-time callbacks are observers only.** `OnTextDelta(id, delta)` returns only an error. The agent
   has already appended the raw delta to `activeTextContent` before it calls the callback:
   `agent.go:1456-1465`, F-5371C. `TextContent` is built from that accumulated text at `TextEnd`:
   `:1467-1474`. A callback cannot strip text there.
2. **`OnStepFinish(StepResult)`** runs before `toResponseMessages(result.StepResult.Content)` is appended to
   `responseMessages`: `agent.go:1039-1046`, F-5371C. `StepResult` is passed by value, but `Content` is a slice
   that shares its backing array. Overwriting `step.Content[i]` with a stripped `TextContent` would therefore
   change the history that later steps of the same run see. This is undocumented aliasing and fragile. Also,
   `StepResult.Messages` was already built at `:1759`. `Generate` has no step callback at all (`:622-635`).
3. **Recommended: a `LanguageModel` decorator.** The interface is only six methods (`model.go:268-277`,
   F-536ZG), and `StreamResponse` is `iter.Seq[StreamPart]` (`model.go:196-197`). A wrapper can buffer
   `StreamPartTypeTextDelta` parts (`model.go:142`, `:175-194`), cut out an op block such as
   `<ops>...</ops>`, and pass on only the cleaned deltas. The agent, the UI callbacks and the stored history
   then never see the ops. For `Generate`, the wrapper edits `Response.Content` (`model.go:123-131`).
   Streaming impact: text that could start an op block has to be held back until it is clear whether it is one,
   which adds a small latency to the visible stream.
- Op-block parsing and the op queue themselves are **not in scope of the library**.

## 4. Message identity

- `Message` and `MessagePart` have **no ID field**: `content.go:143-147`, `:182-191`, F-537CP. Stream parts
  have an `ID` (`model.go:178`, F-536ZG), but it is a per-stream block index and is not kept in `TextContent`.
- The only stable IDs are `ToolCallPart.ToolCallID` and `ToolResultPart.ToolCallID` (`content.go:239`,
  `:258`), and these are generated by the provider.
- `ToolResultPart.ClientMetadata` (`content.go:262`) is filled from `ToolResponse.Metadata` (`agent.go:835`,
  F-5371C). It is serialised (`content_json.go:330-337`, F-53TD1), but no provider sends it (regex search:
  no match under `providers/`). It is a hidden slot for a block ID on tool results only.
- `ProviderOptions` is a `map[string]ProviderOptionsData` (`content.go:94`). Providers read only their own key
  (e.g. `providerOptions[Name]`, `providers/anthropic/anthropic.go:502-509`, F-53837), so a custom `"lynx"` key
  is ignored on the wire. For JSON round-trips, however, its type must be registered with
  `RegisterProviderType`, otherwise unmarshal fails with "unknown provider data type":
  `provider_registry.go:25-43`, F-53770.
- Rendering a block ID into the prompt therefore means putting a `[B-7K3Q]` prefix into the `TextPart.Text`
  / tool result text. The library does not care. Whether the UI and persistence keep it is **not in scope of
  the library**. The cleanest design keeps the ID in the harness's own store and renders it in the
  `PrepareStep` / decorator transform. The stored text stays clean, and the rendering is deterministic, so
  the prompt cache stays valid.

## 5. Prompt caching

- Breakpoints are explicit and set by the caller. `anthropic.ProviderCacheControlOptions{CacheControl}` is
  attached via `NewProviderCacheControlOptions`: `providers/anthropic/provider_options.go:139-161`, `:238-243`,
  F-53829. Lookup checks the part first and falls back to the message's `ProviderOptions` for the last part:
  `providers/anthropic/anthropic.go:913-928` (system), `:939-953`, `:1005-1007`, `:1062`, `:1083-1097`,
  `:1161` (text, tool result, tool use), F-53837. Tools get it at `:732-743`. The helper `ToolResultCacheType`
  is at `provider_options.go:218-229`, F-53829.
- The library sets **no automatic breakpoints**. Where the (max 4) Anthropic breakpoints go is up to the
  harness, which fits the idea well: put one after the system prompt, one before the "foldable" zone and one
  at the tail.
- Usage is read and returned per step. `Usage{InputTokens, OutputTokens, TotalTokens, ReasoningTokens,
  CacheCreationTokens, CacheReadTokens}`: `model.go:12-19`, F-536ZG.
  - Anthropic maps `CacheCreationInputTokens` / `CacheReadInputTokens`: `anthropic.go:1449-1451`
    (Generate) and `:1740-1746` (stream finish), F-53837.
  - OpenAI, OpenRouter and Vercel map only `CachedTokens` to `CacheReadTokens`:
    `providers/openai/language_model_hooks.go:269`, `:302` (F-538WM), `providers/openrouter/language_model_hooks.go:494`, `:538` (F-53A8V),
    `providers/vercel/language_model_hooks.go:534`, `:580` (F-53ART). Google maps `CachedContentTokenCount`
    (`providers/google/google.go:1578`, F-537XK).
  - Per-step usage reaches the harness via `OnStreamFinish(usage, reason, meta)` (`agent.go:1618-1627`),
    `OnStepFinish` (`:1040-1042`) and `StepResult.Usage`. Run totals are summed in `addUsage`
    (`agent.go:1771-1780`) and in `Generate` (`:643-653`).
- The library does **not log or store** usage. That is **not in scope of the library**.
- A mid-context edit simply changes `Call.Prompt`, and the provider sends a different prefix, so the cache is
  invalid from the first changed byte onward. Nothing in the library prevents this or warns about it. Batching
  edits is the harness's job.

## 6. Token counting and triggers

- There is no tokenizer or count-tokens API (regex `counttokens|count_tokens|tokenizer`: no match). The
  context size is only known after the fact from `Usage.InputTokens + CacheReadTokens + CacheCreationTokens`
  of the previous step.
- Trigger hooks the harness can use:
  - `PrepareStep(ctx, {Steps, StepNumber, Model, Messages})`, which returns `PrepareStepResult{Model,
    Messages, System, ToolChoice, ActiveTools, DisableAllTools, Tools}`: `agent.go:98-115`, `:126-128`. It
    runs before every step: `:460-493` (Generate), `:927-959` (Stream). `Steps[last].Usage` gives the current
    size, so this is the natural place for "if tokens > threshold, apply queued ops".
  - `StopWhen` conditions, including the built-in `MaxTokensUsed(int64)` (`agent.go:88-96`). With it a harness
    can end a run at a threshold and do cleanup between runs.
  - Stream lifecycle callbacks `OnAgentStart`, `OnStepStart`, `OnStepFinish`, `OnStreamFinish`, `OnFinish`:
    `agent.go:302-324`.
- Firing the trigger, choosing the threshold and running the background cleanup are **not in scope of the
  library**.

## 7. Memory / storage

- **None.** There is no session store, database or memory feature. A regex for mcp|session finds only auth and
  test comments.
- The library does provide JSON (de)serialisation for every message, part and content type
  (`content_json.go`, F-53TD1), so a harness can persist folded blocks losslessly. A custom
  `ProviderOptions` payload needs `RegisterProviderType` (`provider_registry.go:25-27`, F-53770).
- There is no MCP client in the library. `LOAD key` against Lynx can be built as an `AgentTool`
  (`NewAgentTool` / `NewParallelAgentTool`, `tool.go:101-140`, F-53VPD) that calls the Lynx MCP server, or the
  harness can resolve it itself and insert the block in `PrepareStep`.
- The memory store is **not in scope of the library**.

## 8. Secondary model / subagents

- A cheaper model is easy to use:
  - `NewAgent(model, opts...)` (`agent.go:382-392`) can create a separate cleanup agent with any
    `LanguageModel` from any provider.
  - `PrepareStepResult.Model` can switch the model for a single step (`agent.go:108`, `:477-479`).
  - `AgentCall.ModelProvider` swaps the model on every retry (`agent.go:186`, `:524-527`).
- A subagent can be exposed as a tool: an `AgentTool` whose `Run` calls `otherAgent.Generate(...)`
  (`tool.go:101-106`). `ToolResponse.StopTurn` (`tool.go:48`, read by `hasStopTurn` at `agent.go:676-683`)
  lets a cleanup tool end the turn.
- `RepairToolCall` shows the library itself making an extra model call for a side task (`agent.go:1129-1164`),
  so the pattern is idiomatic.
- How the cleanup subagent is orchestrated is **not in scope of the library**.

## 9. Protected parts

- Roles are reliable: `MessageRoleSystem/User/Assistant/Tool` (`content.go:131-140`, F-537CP). The system
  prompt is always `stepInputMessages[0]` when it is set (`agent.go:1251-1253`).
- Caveats:
  - If `PrepareStep` returns a different `System`, the agent overwrites `stepInputMessages[0]` with the new
    system message (`agent.go:496-505`, `:962-970`). If the harness's prepared `Messages` do not start with a
    system message, the first real message is silently replaced. The transform must keep index 0 as the system
    message.
  - The Anthropic provider drops any system message that appears after a user or assistant message
    (`anthropic.go:905-910`, F-53837), so stubs and loaded blocks must never use the system role.
  - Tool call/result pairs must stay consistent (same `ToolCallID`), so FOLD on a tool result must keep the
    `ToolResultPart` and replace only its `Output`.
- "User requirement" blocks and "last 1-2 turns" are policy and **not in scope of the library**, but the
  `Steps` list and `StepNumber` in `PrepareStepFunctionOptions` (`agent.go:99-104`) make the recent turns easy
  to find.

## 10. Extension mechanism

- **No fork is needed.** The idea can be built from these public mechanisms:
  1. `WithPrepareStep` / `AgentCall.PrepareStep` (`agent.go:1355-1359`, `:189`, `:298`): a pure transform
     history → (render block IDs, apply the FOLD/REPL/DROP map, insert LOAD blocks, place `cache_control`).
  2. A `LanguageModel` decorator (`model.go:268-277`): strips the op block from the stream/response, records
     per-call `Usage` with cache numbers, and can enforce batching (only send a changed prefix when the queue
     is flushed).
  3. `AgentTool` (`tool.go:101-125`) for `LOAD` (Lynx MCP) and optionally an explicit `context_ops` tool, as a
     cleaner alternative to an inline op block.
  4. `StopWhen` + `MaxTokensUsed` (`agent.go:88-96`) and the step callbacks for the external trigger.
- Important semantics: a `PrepareStep` edit lasts **one step only**. The next iteration rebuilds the input
  from `initialPrompt + responseMessages` (`agent.go:450`, `:916`), so the transform must be re-applied on
  every step. That fits a deterministic "render from block store" design, but makes in-place mutation unwise.
- Optional upstream improvements (not required): an `ID` field on `Message`, and a mutable post-step hook for
  `Generate` and `Stream`.

## 11. Effort estimate

Integration points, all on the harness side and none inside the library:
- PrepareStep transform with block-ID renderer and op application: ~250-400 LOC.
- LanguageModel decorator for op-block stripping in stream and generate, plus usage/cache logging: ~200-300
  LOC.
- Op parser, queue and batch policy (threshold, early-block weighting): ~200-300 LOC.
- UID generator/validator (Crockford Base32 + Luhn mod 32): ~80 LOC.
- Fold store (JSON via `content_json.go`) and `LOAD` AgentTool against Lynx MCP: ~200 LOC.
- Cleanup sub-agent on a cheaper model, triggered by tokens from `Steps[].Usage`: ~150 LOC.
- In total ~1,100-1,400 LOC in the harness, plus tests. Library changes: 0 LOC (optionally ~30 LOC upstream for
  a message ID / post-step hook).

Main risks:
- Edits made in `PrepareStep` do not persist within a run. They are easy to get wrong, e.g. a non-deterministic
  render breaks the cache on every step.
- The system-message overwrite at `agent.go:503/968`.
- Buffering for op-block stripping slows the visible stream.
- Cache-token mapping differs between providers: only Anthropic reports creation tokens.
- No pre-call token count, so the trigger is always one step late.

**Rating 2/5.** The library exposes exactly the two interfaces the idea needs: full message-list replacement
per step (`PrepareStep`) and a thin, decoratable `LanguageModel` with a stream iterator. Explicit
`cache_control` per part and per-step cache usage are already there. What it lacks (IDs, storage, trigger,
compaction) is the application's job by design, and none of it requires touching library code. The rating is
not 1 because of the one-step lifetime of edits, the system-index quirk and the stream-buffering work.

## Key files

| path | lines | UID | role |
|---|---|---|---|
| fantasy_lib/agent.go | 98-135 | F-5371C | PrepareStep options/result types |
| fantasy_lib/agent.go | 440-661 | F-5371C | Generate loop (choke point at 450, 529) |
| fantasy_lib/agent.go | 874-1071 | F-5371C | Stream loop (choke point at 916, 984; OnStepFinish 1040) |
| fantasy_lib/agent.go | 1383-1769 | F-5371C | processStepStream: text accumulation, usage, step result |
| fantasy_lib/agent.go | 685-772 | F-5371C | toResponseMessages: content to history messages |
| fantasy_lib/agent.go | 1219-1259 | F-5371C | createPrompt: system + history + user prompt |
| fantasy_lib/agent.go | 88-96 | F-5371C | MaxTokensUsed stop condition |
| fantasy_lib/model.go | 12-19, 175-197, 268-277 | F-536ZG | Usage (cache tokens), StreamPart, LanguageModel interface |
| fantasy_lib/content.go | 94, 131-263 | F-537CP | Message/part data model, ProviderOptions |
| fantasy_lib/tool.go | 37-140 | F-53VPD | ToolResponse (StopTurn, Metadata), AgentTool |
| fantasy_lib/provider_registry.go | 25-43 | F-53770 | custom ProviderOptions registration |
| fantasy_lib/content_json.go | 1-40, 330-373 | F-53TD1 | JSON persistence of messages |
| fantasy_lib/errors.go | 45-47, 130-133 | F-53TA7 | context-too-large detection |
| fantasy_lib/providers/anthropic/anthropic.go | 502-509, 896-1161, 1449-1451, 1740-1746 | F-53837 | cache_control mapping, cache usage |
| fantasy_lib/providers/anthropic/provider_options.go | 139-161, 204-243 | F-53829 | CacheControl options |
| fantasy_lib/providers/openai/language_model_hooks.go | 269, 302 | F-538WM | OpenAI cached-token mapping |
