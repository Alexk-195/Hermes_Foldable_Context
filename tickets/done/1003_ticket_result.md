# Ticket 1003 Result: OpenCode auto-compaction, switches and plugin control

Source: Lynx `opencode` (V2 monorepo). All paths are relative to `opencode/`. Every claim was checked against the
source; corrections to the 1001 survey are listed at the end.

## Summary

OpenCode V2 has **one** compaction engine (`SessionCompaction`, `packages/core/src/session/compaction.ts`, F-3F4HR)
with four entry points: auto (before each step), overflow recovery, manual `/compact`, and background precompute. All
four are controlled by the `compaction` block in `opencode.json(c)`. **`compaction.auto: false` switches off auto,
overflow recovery and background precompute together**. Only manual compaction stays. There is no env var and no CLI
flag in V2. Besides this engine there are three request-shaping layers with no plugin veto: tool output truncation
(durable, configurable), media bounding, and output-limit fitting. V2 has no pruning of old tool results.

A plugin cannot veto a compaction that is due. Through the `compaction` hook it can **replace** the summary (and skip
the model call). The `context` hook does **not** run for compaction requests. Correction to 1001: the auto check is
not purely "unfolded". Its `measured` part is the provider-reported size of the previous request, which already
contained our folds. Only the messages since that response are estimated unfolded.

## 1. Layers

| # | Layer | Trigger | Measures | Switch to disable / tune | Plugin control | Evidence (path, lines, UID) |
|---|---|---|---|---|---|---|
| L1 | Auto compaction before each step | `runStep` calls `compact({reason:"auto"})` before building the request; fires when `estimate >= ceiling` (`due`) | `estimatePrompt`: `measured` = last same-provider assistant `tokens` (input+cache+output+reasoning) + `estimated` = ~4 chars/token over messages since that anchor (stored history, before the `context` hook) | `compaction.auto: false`; raise threshold with `compaction.buffer` (e.g. `0` → ceiling = full window); unknown window → never fires | No veto. `compaction` hook may set `result` (own summary, skips model call) and `metadata.keepID` | `packages/core/src/session/runner/llm.ts` 291-298 (F-3F51R); `compaction.ts` 310-320, 471-480, 1186-1215, 1222-1230 (F-3F4HR) |
| L2 | Overflow recovery | provider error `context-overflow` before any output; once per step (`recoverOverflow` set false after `Compacted`) | `estimatePrompt`, then aims at 85 % of it (`SHRINK_STEPS[0]`) | `compaction.auto: false` (same flag: "Only the user compacts when automatic compaction is off, overflow included") | Same as L1 (hook `result`). `retry` hook is skipped for `context-overflow` | `runner/step.ts` 239-252, 311-320 (F-3F55G); `llm.ts` 279, 367-373, 439-442 (F-3F51R); `compaction.ts` 314-315, 326-329 (F-3F4HR) |
| L3 | Manual `/compact` / `session.compact` API | user command or `POST /api/session/<id>/compact`; queued as inbox item, runs at next safe point | Not size-gated; works even when `auto:false` | none (always available) | Plugin can **call** it (`ctx.session.compact`) and supply the result via the `compaction` hook | `compaction.ts` 61-65, 315 (F-3F4HR); `packages/core/src/session.ts` 255-257 (F-3EN52); `packages/plugin/src/promise/session.ts` 227-248 (F-3MJSF); docs `services/site/src/docs/content/compaction.mdx` 43-60 (F-5BGXT) |
| L4 | Provider-native compaction | same triggers as L1-L3 when `model.compaction.type === "native"` | same estimate | Provider/model setting `settings.compaction.type: "summary"` (default when unset is summary) | Hook `result.native` may supply a window; hook runs before `deliver` | `compaction.ts` 323, 600-638, 670 (F-3F4HR); docs 179-216 (F-5BGXT) |
| L4b | Provider in-band context management (`contextManagement`, OpenAI `context_management`, Anthropic `compact_*` edits) | only if set in provider request options; core never sets it | provider side | do not configure it; `context` hook can delete the option from `options` | yes, via `options` in the `context` hook | `packages/ai/src/protocols/openai-responses.ts` 121, 277-302 (F-3N9PW); `anthropic-messages.ts` 290, 942-998 (F-3N95Z); no hit in `packages/core/src` |
| L5 | Background precompute | after a step (pre-request and when turn ends) when `estimate >= ceiling - min(60k, (ceiling-cycleStart)/2)` and the cache is still warm (age < TTL - 30 s) | same estimate; summarizes history up to the latest measured response | `compaction.background: false`, or `auto: false` (`if (!settings.background \|\| !settings.auto) return`) | Runs the `compaction` hook too (via `summarize`→`prepare`); held in memory, swapped in at L1 | `compaction.ts` 158-176, 362-431, 439-469 (F-3F4HR); `llm.ts` 298, 384-389 (F-3F51R); docs 146-177 (F-5BGXT) |
| L6 | Compaction request's own shrinking | only inside a compaction: if summary request too large → flatten to text, cut tool output at 2000 chars, drop oldest exchanges | `estimateRequest` of the hooked compaction request | not switchable (part of L1-L4) | skipped when hook supplies `result` | `compaction.ts` 127, 141-150, 653-742, 756-824 (F-3F4HR) |
| L7 | History load from latest compaction | every `SessionContext.load` | DB: rows with `seq >= latest completed compaction`; kept tail rebuilt as **text** from `metadata.keepID` | none (no compaction row → full history) | indirect: controls whether a compaction row exists and its `keepID` | `packages/core/src/session/history.ts` 83-116, 221-267, 274-308 (F-3F5PD) |
| L8 | Tool output truncation | every tool result, before it is published/stored | joined text lines/bytes, default 2000 lines / 50 KiB; overflow to `<data>/tool-output/tool_*` kept 7 days | `tool_output.max_lines`, `tool_output.max_bytes` (PositiveInt, raise only; cannot be off) | A tool can opt out by returning `metadata.truncated` set (truncate returns early); our `context_ops` tool should set `truncated:false` | `packages/core/src/tool-output.ts` 13-16, 72-99 (F-3EQ9R); `runner/step.ts` 162-168 (F-3F55G); schema `packages/schema/src/config/tool-output.ts` 6-9 (F-3FWKW); observer `config/plugin/observers.ts` 79-91 (F-6ESH2) |
| L9 | Media bounding / unsupported media | every request, **after** the `context` hook on the hook output | images > 25 MiB → keep 15 MiB newest; audio/video > 60 MiB or > 4 items → 30 MiB / 2 | none (constants) | plugin output is bounded after it; request-only | `packages/core/src/session/model-request.ts` 52-59, 283-354, 446-457 (F-3F4NG) |
| L10 | Output-limit fitting | every primary request | `limit.context*(0.99) - measured - estimated*1.15`, min 1024 | none in config; the `context` hook sees `options.maxTokens` and may change it | yes (`options.maxTokens`) | `model-request.ts` 61-71, 102-110, 395-409 (F-3F4NG) |
| L11 | Pruning of old tool results | not present in V2 (V1 `prune`, `tail_turns` are reported "unsupported") | n/a | n/a | n/a | `packages/core/test/config/normalization.test.ts` 554-572 (F-3E996); docs 255-268 (F-5BGXT) |

Which model: summary compaction uses the `compaction` agent's model (`agents.compaction.model`) if it resolves, else
the session model. Native compaction always uses the session model (`selectModel`, `compaction.ts` 287-308; docs
130-144, 243). What it writes: `SessionEvent.Compaction.Started` / `Ended` / `Failed` events. `Ended` projects to a
`compaction` message row with `summary` or `native`, `metadata.keepID` and usage (`compaction.ts` 334-335, 942-985).
Older rows stay in the DB (docs 247).

## 2. Switches (V2)

| Key | Default | Effect | Read at |
|---|---|---|---|
| `compaction.auto` | `true` | off: no L1, no L2, no L5; manual still works | `compaction.ts` 276-284 (initial `{auto:true, keep:15_000, background:true}`), 315, 367; observer `observers.ts` 62-77 (F-6ESH2) |
| `compaction.buffer` | unset = max(15 %, 16k) free | room kept free; `"1%"`..`"99%"` or tokens (NonNegativeInt). A token count `>= window` is ignored (default applies). `0` → compact only at 100 % of window | `compaction.ts` 1222-1230; schema `packages/schema/src/config/compaction.ts` 10-26 (F-3FWG2) |
| `compaction.background` | `true` | off: no precompute (L5) | `compaction.ts` 367; schema 18-21 |
| `compaction.keep.tokens` | `15000` | verbatim tail beside summary (`0` = none) | `compaction.ts` 340-341; observer 73 |
| `agents.compaction.model` | session model | summary model | `compaction.ts` 292-301; docs 130-144 |
| `providers.<p>[.models.<m>].settings.compaction.type` | summary | `native` / `summary` | docs 179-199; `packages/core/test/config/provider.test.ts` 49-53 (F-3E90R) |
| `limit.input` / `limit.context` overrides | catalog | define the window (`inputWindow`); no window → no auto, overflow only | `compaction.ts` 1244-1245; docs 107-128 |
| `tool_output.max_lines` / `max_bytes` | 2000 / 51200 | L8 thresholds | `tool-output.ts` 13-14, 72-81; `observers.ts` 79-91 |
| Env / CLI | none in V2 | `OPENCODE_DISABLE_AUTOCOMPACT` appears only in V1 docs (`services/site/src/docs/v1/content/cli.mdx` 765, F-5KPSB), not in V2 code | regex search over source |

Programmatic: `SessionCompaction.Service.transform(editor => editor.configure({...}))` (`State.Transformable<Editor>`,
`compaction.ts` 54-56, 73, 987-989). It is used by the built-in config observer and by tests. It is a **core service**:
public plugins (`define({id, setup})` / Effect `Plugin<R = Scope>`) do not get it in their `Context`
(`packages/plugin/src/promise/plugin.ts` 28-65, F-3MJY5; `packages/plugin/src/effect/plugin.ts` 28-74, F-3MHVC).
For our plugin the switch is the config file, or a built-in plugin in a core fork. Config changes are re-applied live
on `Event.Updated` (`packages/core/test/config/compaction.test.ts` 59-147, F-3E9DY).

## 3. Plugin control

- **`context` hook**: only for `kind === "primary"` (`model-request.ts` 394, 567-576). It runs **after** L1 in the same
  step (`llm.ts` 291-298 before 307-321). It mutates `system`, `messages`, `tools` and `options` (incl. `maxTokens`).
- **`compaction` hook**: `SessionCompaction extends SessionContext { result? }`. The hook gets the full compaction
  request (system, unfolded messages since the last checkpoint, tools, options). Setting `result = {summary, native?,
  metadata?, tokens?}` skips every model call (`deliver` → `fromHook`, `compaction.ts` 670, 907-919). A hook-supplied
  `metadata.keepID` overrides the computed one (`compaction.ts` 583-585). Test: "compaction hooks can supply the summary
  instead of the model" shows that the `context` hook is **not** called (`contexts === 0`) and that no request is sent
  (`packages/core/test/session-compaction.test.ts` 993-1042, F-3E6PE). Hook types: `packages/plugin/src/effect/session.ts`
  46-57, 209-225 (F-3MHPP).
- **Cannot**: veto a due compaction, see the trigger reason in the hook (the event has no `reason`; listen to
  `session.compaction.started` for `auto`/`manual`, which background precompute does not publish, `compaction.ts`
  334-335), or change the L1 estimate.
- **Still runs with the plugin regardless**: L7 (history cut at the last checkpoint), L8 (truncation, unless the tool
  opts out), L9, L10, and L1/L2/L5 unless `auto:false`.

## 4. Wrapping the built-in compaction

- Emergency fallback is possible without a fork. Call `ctx.session.compact({sessionID})`
  (`promise/session.ts` 238). This queues a manual compaction that runs at the next safe point even with `auto:false`
  (docs 56-60). Either let the built-in summary run (do nothing in the hook), or supply our own `result` there.
- Experimental surfaces: `experimental.idle`, `experimental.ws.*`, `experimental.model.resolve`,
  `system[].metadata.experimental.instructions`, and `ctx.experimental.generate` (`effect/session.ts` 33-35, 72-77,
  112-148, 192-207; `promise/plugin.ts` 37-46). The `context`, `compaction` and `retry` hooks and `session.compact` are
  not marked experimental. The hook message shape is still V2 and changes fast.

## 5. Request-only folds vs. durable folds

- L1, L2 and L5 measure the stored history, **but** `measured` comes from the previous provider response, so it
  already reflects our folds and block-ID prefixes. Only messages after that response (new tool results, the new user
  message) are estimated unfolded. With no anchor (first step after a model/provider switch, or right after a
  checkpoint) the whole unfolded history is estimated (`compaction.ts` 1186-1215, 1251-1256). So auto fires early only
  in those edge cases or after very large tool outputs.
- The plugin cannot feed its own estimate into `due`. `inputTokens: estimate` is passed into the primary request only
  for the output limit (`llm.ts` 320).
- Durable write without a fork: only a `compaction` row, through L3 + hook `result`. The originals stay in the DB, but
  later loads start at that row (L7). The messages from `keepID` onwards come back only as **flattened text** in
  `metadata.recent`, not as message objects with `msg_` IDs (`history.ts` 274-308). Our block structure would survive
  only if the summary itself is our rendered block list (stubs + IDs) and LOAD reads originals from `ctx.storage` / DB.

## 6. Overflow safety

- With `auto:false` a provider `context-overflow` is **not** recovered. The step fails, the assistant row gets
  `finish:"error"` and no compaction row is written. Test "does not recover provider context overflow when automatic
  compaction is disabled" (`packages/core/test/session-runner.test.ts` 4203-4227, F-3EJAV). The `retry` hook is not
  consulted for overflow (`step.ts` 311-320).
- With `auto:true`, recovery runs **once**. A second overflow fails (`session-runner.test.ts` 4262-4275). The overflow
  compaction sends history as text (`compaction.ts` 579), up to 4 shrink steps (test 3499).
- Last-resort path that keeps our structure: keep `auto:true` and implement the `compaction` hook. On any non-manual
  compaction, set `result.summary` to our deterministic emergency render: all foldable blocks folded to stubs with
  their block IDs, the protected parts verbatim, and a `metadata` marker. Then `keepID` = first message of the
  protected recent turns. Nothing is lost: the originals are in the DB and in plugin storage. Alternatively, with
  `auto:false`, subscribe to step-failed events (`ctx.event.subscribe`) and react with aggressive folds plus a
  re-prompt. This costs one failed request and depends on event shapes.

## 7. Tests

Existing coverage of the switches:
- Config observer, `auto`, `buffer`, `keep.tokens`, live reload: `packages/core/test/config/compaction.test.ts` 59-147
  (F-3E9DY).
- Legacy keys and buffer validation: `packages/core/test/config/normalization.test.ts` 554-580 (F-3E996).
- `editor.configure({buffer})`, `{keep}`, `{background:false}`: `session-compaction.test.ts` 453, 462, 857, 1384
  (F-3E6PE).
- Hooks: summary from hook 993-1042; hooks shaping every request 1302-1324; native hook
  `session-native-compaction.test.ts` 374 (F-3ED5A).
- Runner: `auto:false` overflow 4203; forced overflow compaction 4050; failed auto compaction 4025; native windows with
  `auto:false` 1833-1870, 3964-3970 (`session-runner.test.ts`, F-3EJAV). Tool output: `test/config/tool-output.test.ts`
  (F-3E988).

E2E plan for "compaction off, plugin in control" (runner `scenario` harness with `TestLLM`):
1. Register our `context` and `compaction` hooks via `hooks.register("session", ...)` as in session-compaction.test.ts 1010-1011.
2. Push `TestLLM.textWithUsage(..., tokens)` with usage just above the default ceiling. Assert that our folds were
   applied in `s.requests.at(-1)`, that there is no `compaction` row with `auto:true, buffer:0`, and that a compaction
   row with our summary appears once usage reaches the window.
3. Push `providerRejected({classification:"context-overflow"})`. Assert our hook result is the checkpoint and the retry
   request carries our block IDs.
4. With `auto:false`: assert no compaction under any usage, and the documented failure on overflow (regression guard).

## Recommended configuration

```jsonc
// opencode.jsonc
{
  "compaction": {
    "auto": true,          // keep overflow recovery as the safety net (auto:false also kills it)
    "background": false,   // no speculative summaries; they would call our compaction hook and cost tokens
    "buffer": 16000,       // compact only ~16k below the window; our plugin folds earlier (e.g. at 60-70 %)
    "keep": { "tokens": 0 } // our hook sets keepID itself
  },
  "tool_output": { "max_lines": 2000, "max_bytes": 51200 } // defaults; raise only if LOAD needs larger blocks
}
```

Strict variant (no built-in compaction ever, overflow = error): `"compaction": { "auto": false }`.

Hooks to implement:
- `context`: render block IDs, apply folds, strip ops, delete any `contextManagement` option, and recompute
  `options.maxTokens` from our own size estimate (L10 uses the unfolded estimate of new messages).
- `compaction`: always set `result` (deterministic emergency render, `metadata: {keepID, lynx: true}`), never let the
  built-in summary model run.
- `context_ops` tool: return `metadata.truncated: false` so L8 never cuts it.
- Event subscriber on `session.compaction.started/ended` and step end usage, to log when the safety net fired.

## Open risks

1. **Biggest risk: no veto.** Once L1 or L2 decides to compact, a checkpoint row is written. From then on the history
   loads from it and the kept tail is plain text (L7). Our hook can only make that checkpoint structure-preserving
   (block list as summary). It cannot stop it.
2. `auto:false` also disables overflow recovery. A wrong plugin estimate then ends the turn with an error.
3. The estimate is unfolded after a model/provider switch or right after a checkpoint (no anchor), so the safety net
   can fire early there. Keep `buffer` small.
4. A compaction hook result carries no trigger reason. Background precompute (if left on) would call it silently.
5. The public plugin API has no `SessionCompaction.transform`. Changing settings at runtime needs a config edit or a
   core fork.
6. The hook-message shape and the experimental APIs (`experimental.generate`, `idle`) may change. Pin the opencode
   version.

## Corrections to 1001

- The settings defaults are at `compaction.ts` 276-284, not in the `Settings` type. `buffer` is unset by default.
- `auto:false` also disables overflow recovery and background precompute (1001 implied overflow is separate).
- The auto check is mostly measured from the provider usage of the previous (folded) request, not a fully unfolded
  estimate.
- The `context` hook does not run for compaction requests. Only the `compaction` hook runs there (`model-request.ts`
  394, 573).
- `State.Transformable.configure` is not reachable from public plugins. Only built-in core plugins (observers) use it.
- There is no tool-result pruning in V2. V1 `prune`/`tail_turns` are rejected as unsupported.
