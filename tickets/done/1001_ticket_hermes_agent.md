# 1001 analysis: hermes_agent

## Summary

Hermes Agent (Nous Research, Python) is one of the best-prepared harnesses for the idea. It has a pluggable
`ContextEngine` ABC (`agent/context_engine.py`, F-29PXV) with a per-request hook `select_context()` that may
replace the request message list (request-only, fail-open, run *before* cache breakpoints are planned), a
post-response token hook `update_from_response()` that already receives `cache_read_tokens` /
`cache_write_tokens`, an `on_turn_complete()` observer, engine-owned tools (`get_tool_schemas` /
`handle_tool_call` with the live message list), and a host-committed rewrite hook (`prune_tool_results_only`).
Every message carries a durable 32-hex `message_uid` that survives restarts and compaction and is stripped
from the wire. A general plugin can register the engine, a `transform_llm_output` hook and use `ctx.llm` for a
cheaper side model. **Rating: 2 (easy-moderate). Plugin, no fork.** The main work is in the plugin; the main
friction is Hermes' own "compression is the only cache break" policy, provider-native replay carriers
(`_anthropic_content_blocks`, Codex items) that bypass `content`, and the fact that only one context engine can
be active, so the plugin replaces (or has to wrap) the built-in `ContextCompressor`.

## 1. Context assembly

- Turn loop: `agent/conversation_loop.py::run_conversation` (F-29T74), phases in `agent/turn_*.py`
  (documented in `agent/AGENTS.md` L21-46, F-29V1F). The loop is synchronous: request -> tool calls -> append
  results -> repeat.
- **Single choke point:** `agent/turn_request_assembly.py::assemble_api_request` L133-260 (F-29PQ7). Order:
  `build_api_messages()` (L151) -> MoA/prefill (L157-166) -> **`_apply_context_engine_selection()` (L168-175)**
  -> sanitizers, thinking-only drop, whitespace strip, tool-call canonicalisation (L179-226) -> **cache plan
  last** (`plan_request_cache`, L233-240). Docstring L138-140: "ORDER IS LOAD-BEARING: cache breakpoints are
  injected only after ...".
- `build_api_messages` (`agent/turn_context.py` L1445-1500, F-29RVX) clones each persisted row, pops
  `api_content` (exact bytes sent live, replayed for byte stability) and all `PERSISTENCE_ONLY_MESSAGE_FIELDS`
  (L1484-1491); ephemeral context (memory prefetch, `pre_llm_call`) is added to the current user turn only.
- Data model: OpenAI chat format `{"role": "system|user|assistant|tool", ...}`; reasoning in
  `assistant_msg["reasoning"]` (`agent/AGENTS.md` L48-49). Assistant rows are built in
  `agent/chat_completion_helpers.py::build_assistant_message` L1610-1680 (F-29Q77) and carry provider-native
  replay sidecars (`anthropic_content_blocks`, `bedrock_content_blocks`, `codex_reasoning_items`,
  `codex_message_items`, L1670-1678) that are replayed verbatim.
- Engine hook call site: `_apply_context_engine_selection` (`conversation_loop.py` L1368-1415, F-29T74): only
  runs when the engine overrides `select_context`; inputs are structural clones; the result must be a
  non-empty list of dicts, persistence fields are stripped again (L1405-1410); any exception -> unchanged
  request.

## 2. Existing context management

- **Two layers** (`agent/AGENTS.md` L77-92, F-29V1F; long form
  `website/docs/developer-guide/context-compression-and-caching.md` L39-90, F-27048):
  1. Gateway session hygiene at 85% of the window, rough estimate, before the agent runs
     (`gateway/run_turn_hygiene.py`, F-27ZEN).
  2. Agent `ContextCompressor` (`agent/context_compressor.py`, class L2047-5099, F-29TM9) at 50% default
     (`threshold_percent`, per-model overrides, failure cooldown, anti-thrash guards L2867-2987).
- Algorithm: prune old tool results first (no LLM), then choose head/tail boundaries
  (`_find_tail_cut_by_tokens` L4503-4625), then a structured summary from the **auxiliary compression model**
  (`_call_summary_llm` L3444-3531, `_generate_summary` L3533-3606), deterministic fallback summary on failure
  (`_build_static_fallback_summary` L3317-3383). Entry `compress()` L4953-5067.
- Triggers: pre-API preflight (`agent/turn_preflight.py` L86-130, F-2A0PX, `should_compress(request_pressure)`),
  post-tool with real provider tokens (`turn_preflight.py` L280-362, trigger `"post_tool"`), provider overflow
  error, manual `/compress` (`agent/conversation_compression_manual.py::compress_now`, F-29W64).
- **Proactive tool-result prune** (closest existing relative of FOLD): `context_compressor_prune.py::
  prune_tool_results_only` L156-262 (F-2A2AM). Deterministic dedup / summarise / truncate passes; "every
  result that is shortened has its full original written to `cache/pruned/` first and its stub names the
  file" (L166-168, L235-241). It already has **cache-aware batching**: a warm-cache commit needs
  `proactive_prune_min_reclaim_tokens` and a regrowth runway; a `cold_cache` commit has no trigger (L170-178,
  L227-251). Host wrapper `turn_preflight.py::_proactive_tool_result_prune` L381-435 passes `cold_cache` from
  `prompt_cache_is_cold(agent)` and commits only if the engine returns a new list with `n > 0` (L422-429).
- Compaction commits in place with a stable session id (`conversation_compression_archive.py::
  commit_compaction` L82-106, F-29S4B; facade `compression_facade.py` L224-334, F-2A0G9).

## 3. Response post-processing

- `transform_llm_output` plugin hook (`hermes_cli/plugins.py` L114-117, F-289AH): "return a replacement string
  (first non-None wins)". Implemented in `agent/turn_finalizer.py::apply_llm_output_transform` L523-561
  (F-29Z61): fires **before the final assistant row is first persisted**, so stored text = shown text =
  replayed text (docstring L529-537). This is the right place to strip an op block from the *final* answer.
- Limit: it fires once per turn on the final response only. Intermediate assistant rows with `tool_calls`
  are built by `build_assistant_message` (F-29Q77 L1610ff) and appended without a transform hook; an op block
  in such a row would stay in history. Also the native carriers (`anthropic_content_blocks`, Codex items)
  would still contain the op text even if `content` were rewritten.
- Streaming: `on_stream_delta` etc. are observers only, "cannot transform the stream" (F-289AH L118-120).
  Hermes has a `hold_stream` mode: when a holding transform is loaded the user sees only the rewritten final
  (`conversation_loop.py` L1702-1706, F-29T74; `_run_held_transforms` / `settle_held_final` F-29Z61 L567-596).
  Without hold the op block is visible in the live stream.
- `post_llm_call` (F-29Z61 L503-519) gets `conversation_history` after the turn: observer for queue updates.
- **Recommendation:** emit ops as an engine **tool call** (`ctx_ops`) instead of a text block. Engine tools
  are registered from `get_tool_schemas()` (`agent/agent_init.py` L1940-1965, F-2A232) and dispatched with
  the live list (`agent/tool_executor.py` L1732, F-29V9Z: `handle_tool_call(..., messages=messages)`). Then no
  stripping is needed; the tool result ("queued 3 ops") rides a tool row, which Hermes treats as a legal
  mid-conversation injection.

## 4. Message identity

- Durable id exists: `MESSAGE_UID = "message_uid"` (`agent/message_metadata.py` L33-37, F-29SP6), "minted
  once at the row's first insert and kept by every host copy of that logical message (in-place compaction
  generation, rotation child, ... rewrite in place) ... so context engines can key on it across restarts".
  Minting: `stamp_message_uid` L194-204; `session_rules/turns.py::mint_uid` L998-1000 (F-5T33X) =
  `uuid4().hex`. DB column + backfill `lower(hex(randomblob(16)))` (`persistence/sqlite/_schema_ddl.py` L612,
  F-5V210).
- Per-tool-call occurrence ids `_tool_call_uids` / `_tool_call_uid` (F-29SP6 L42-47).
- The uid is in `PERSISTENCE_ONLY_MESSAGE_FIELDS` (F-29SP6 L48-56) and never reaches the provider; a test pins
  that engines see it on `compress()`, `post_llm_call` and `on_turn_complete`
  (`tests/agent/test_context_engine_message_uid.py` L1-8, F-1WE0R).
- Edge case: a consecutive-user merge keeps the first uid and records absorbed ones in
  `_absorbed_message_uids` (F-29SP6 L38-41).
- **Short block ID:** derive `B-xxxx` deterministically from `message_uid` (hash -> Crockford Base32 + Luhn
  mod 32) and render it into the request copy in `select_context()`. Because it is a pure function of a
  durable uid and is applied on every request from the first one, the prefix bytes stay stable. UI and
  persistence are untouched (request-only, `context_engine.py` L141-156, F-29PXV). Collision handling: keep a
  uid->short-id map in the engine store.

## 5. Prompt caching

- Breakpoints: `agent/prompt_caching.py` (F-29ZYG). `apply_anthropic_cache_control` L505-540: system prefix
  marker(s) plus the latest cacheable non-system messages, max 4 markers, idempotent. `build_prompt_cache_plan`
  L471-502 (tool-cache layout: tools + last two completed transaction endpoints). TTL tiers 5m/1h with
  route-aware clamping (`effective_cache_ttl` L208-230). Applied last in `assemble_api_request` (F-29PQ7
  L233-240), so a `select_context` replacement gets correct breakpoints ("breakpoints are re-derived on the
  selected list", F-29PXV L151-152).
- Usage numbers: `agent/turn_usage.py` L171-235 (F-2A208) normalises provider usage into
  `cache_read_tokens` / `cache_write_tokens` and calls `compressor.update_from_response(usage_dict)` (L203)
  after **every** API call; stashed as `agent._last_turn_usage` for `on_turn_complete` (L234-235). Session
  totals via `add_session_usage` (L251-255); `agent/insights.py` (F-29XYJ L18, L233) aggregates cache totals.
- Cache clock: `agent/prompt_cache_clock.py` (F-5HQVA) tracks warm/cold per route: `prompt_cache_is_cold`
  L824-846, `cache_certainly_warm` L753-756, `prompt_cache_warm_until` L853-861. Ideal for "apply the queue
  when the cache is cold anyway".
- Mid-context edit: breaks the cached prefix from the edited block on; Hermes calls compression "the
  sanctioned cache break — keep it the only one" (`agent/AGENTS.md` L57-63, L90-91; root `AGENTS.md` L18-21,
  F-1WVSR). Upstream acceptance would need the edit framed as compaction; a private plugin is unaffected.

## 6. Token counting and triggers

- Engine token state: `last_prompt_tokens`, `threshold_tokens`, `context_length`, `threshold_percent`,
  `protect_first_n`, `protect_last_n` read directly by the host (F-29PXV L68-85).
- Hook points for an external trigger:
  - `update_from_response(usage)` after every call (F-2A208 L203) -> per-call cache hit/miss logging.
  - `should_compress()` / `should_compress_preflight()` (F-29PXV L96-107, L172-179) -> host calls
    `compress()` at the threshold (F-2A0PX L98-130, L299-319).
  - `prune_tool_results_only(..., cold_cache, turn_start)` on its own cost trigger, per tool iteration
    (F-29PXV L122-135; F-2A0PX L375-377, L381-435) -> the natural "apply queued FOLDs" hook with host commit.
  - `on_turn_complete(messages, usage, turn_id, ...)` (F-29PXV L159-170; host `conversation_loop.py`
    L1418-1434, called from `turn_finalizer.py` L803-804, F-29Z61) -> schedule a background cleanup run.
  - Plugin hooks `post_api_request`, `post_llm_call` (F-289AH L114-129).

## 7. Memory / storage

- SQLite session store (`persistence/`, `hermes_state.py` F-27GY3) with `message_uid`, display metadata,
  archive of compacted rows; `tools/session_search_tool.py` (F-1X7NJ) searches past sessions.
- Pruned originals on disk under `cache/pruned/` via `tools.results.archive_pruned_originals`
  (F-2A2AM L166, L237-241) — a working FOLD store pattern (stub names the file).
- `MemoryProvider` ABC for memory plugins (`agent/memory_provider.py` L84-267, F-2A1J4): `prefetch`,
  `sync_turn`, `on_pre_compress`, own tools. Engines may persist state in `on_session_start` /
  `on_session_end` (F-29PXV L197-201) and must override `clone_for_agent` for DB handles (L242-247).
- External retrieval: MCP client built in (`tools/connectors/mcp.py` F-1X60Y, `tools/mcp_tool_discovery.py`
  F-1X7X2), so the Lynx MCP server can be attached as tools. `@`-references are pluggable
  (`register_context_reference`, `hermes_cli/plugins_context.py` L574-580, F-5B7D4;
  `agent/context_references.py` L55-100, F-2A2DE) -> `@lynx:F-...` could expand a file into the user turn.
  LOAD via an engine tool result is the cache-safe path (tool rows are an allowed injection point).

## 8. Secondary model / subagents

- Auxiliary model routing for side tasks (compression, titles, vision, session_search):
  `agent/auxiliary_client.py::_resolve_auto_route`, per-task `auxiliary:` config (`agent/AGENTS.md` L99-105).
- Plugins get `ctx.llm` (`hermes_cli/plugins_context.py` L185-193, F-5B7D4) = `agent/plugin_llm.py::PluginLlm`
  L467-620 (F-2A2MZ): `complete`, `complete_structured` (JSON schema), async variants, usage incl. cache
  tokens, model/provider override gated by `plugins.entries.<id>.llm.*` trust config. Ideal for a cheap
  cleanup model emitting structured ops.
- Subagents: `ctx.subagent_lifecycle` (F-5B7D4 L195-200), `agent/subagents/spawn.py`.
- Background work must use `spawn_context_thread` (profile scope) (`agent/AGENTS.md` L134-135;
  F-2A1J4 L29-33).

## 9. Protected parts

- System prompt: always `messages[0]`, byte-stable for the session (`agent/AGENTS.md` L57-59), always
  protected by compaction (F-29PXV L75-77).
- Human vs. synthetic user rows: `session_rules/turns.py::_is_real_user_turn` L715-722 (F-5T33X) and the
  stronger `conversation_compression.py::_is_real_user_message` L2106-2115 (F-2A1SP) reject compaction
  summaries, `/steer` wrappers and other user-role scaffolding. Note: skill slash commands inject as user
  messages (`agent/AGENTS.md` L60-61), so `role == "user"` alone is not reliable — use these helpers.
- Recent turns: `protect_last_n` (default 6) and the host passes `turn_start` (index of the running turn's
  user row, "whose results must stay whole") to the prune hook (F-29PXV L129-133; F-2A0PX L415-416).
- Tool pairs: boundaries never split an assistant step from its tool results (F-2A2AM L208-213;
  `_sanitize_tool_pairs` F-29TM9 L4101-4139). DROP of a tool-call row needs the same care (strict role
  alternation, `agent/AGENTS.md` L64-68).

## 10. Extension mechanism

- **Context engine plugin** (`plugins/context_engine/__init__.py`, F-29HQC): bundled dir or user
  `$HERMES_HOME/plugins/<name>/`, selected by `context.engine: <name>` in config.yaml, never auto-activated.
  Also via the general plugin API `ctx.register_context_engine(engine)` (F-5B7D4 L552-572); selection in
  `agent/agent_init.py::_select_context_engine` L1712-1761 (F-2A232).
- The same general plugin can register hooks (`transform_llm_output`, `post_api_request`, ...), slash
  commands (`/ctx-ops`, F-29HQC L114-139), context references, and use `ctx.llm`.
- Policy constraints: plugins must use only the published API (`hermes_cli/data/plugin_api.json`); a new
  core import from a plugin fails `scripts/boundary_lint.py` (root `AGENTS.md` L138-140, F-1WVSR). This
  matters if the engine wants to subclass/wrap the built-in `ContextCompressor` (a core class).
- Verdict: **plugin**, no fork. Optional small core patch only if text op blocks must be stripped from
  intermediate tool-call assistant rows (not needed with the tool-call design).

## 11. Effort estimate

Integration points:
1. `BlockEditEngine(ContextEngine)` registered by a plugin `register(ctx)`.
2. `select_context()`: render `[B-xxxx]` from `message_uid` on every row; apply the committed fold map
   (uid -> stub) to the request copy; on assistant rows whose content is folded, drop native replay carriers.
3. `get_tool_schemas()` / `handle_tool_call()`: `ctx_ops` tool (FOLD/REPL/LOAD/DROP) -> validate IDs (Luhn),
   enqueue; `ctx_load` tool returns memory/Lynx content as a tool result.
4. Batch apply: on `prompt_cache_is_cold()` or when `last_prompt_tokens` crosses a threshold; either
   request-only (fold map in the engine's SQLite under `HERMES_HOME`) or durable via
   `prune_tool_results_only` returning a new list (host commits and archives).
5. External trigger: `on_turn_complete` / `update_from_response` -> background cleanup with `ctx.llm`
   `complete_structured` on a cheap model.
6. Measurement: log `cache_read_tokens` / `cache_write_tokens` per call from `update_from_response`.
7. `compress()` fallback: own summary or delegate to a wrapped `ContextCompressor`.

Size: plugin about 700-1,000 LOC (engine 300-400, ID codec 60, op parser/queue 150, store 150, cleanup
prompt + aux call 150) plus 300-500 LOC tests. Zero core lines for the tool-call design.

Risks:
- Only one context engine is active: replacing the built-in compressor loses its mature compaction,
  cooldowns and anti-thrash logic unless the plugin wraps it (boundary-lint question for third-party
  plugins).
- Request-only folding leaves the transcript full: the gateway hygiene layer (85%, rough estimate on the
  transcript) and preflight estimates may still fire compaction; durable folds via the prune hook avoid
  this but are gated by `compression.checkpoint_required` (F-2A0PX L394-401; F-29TN7 L152-176).
- Provider replay carriers (`anthropic_content_blocks`, Codex items, F-29Q77 L1670-1678) replay verbatim;
  a folded assistant row must drop them consistently, or signed thinking blocks 400.
- `_drop_thinking_only_and_merge_users` and the whitespace strip run after `select_context` (F-29PQ7
  L206-222): rendered IDs must be stable under these passes.
- Large, fast-moving codebase (5,000-line compressor, many invariants), so the plugin needs E2E tests against
  real imports.

Rating **2 / 5**. Justification: the host already provides every seam the idea needs: a request-replacing
hook placed before cache planning, durable per-message uids, per-call cache usage, a cache cold/warm clock,
a host-committed rewrite hook with on-disk archiving of originals, engine-owned tools, a gated side-model API
for plugins, and an MCP client. Nothing needs a fork. It is not a 1 because the single-engine slot forces a
decision about the built-in compressor, and folding has to handle provider-native replay carriers and
Hermes' own compaction/hygiene layers so they do not fight the fold map.

## Key files

| path | lines | UID | role |
|---|---|---|---|
| agent/context_engine.py | 60-266 | F-29PXV | ContextEngine ABC: select_context, prune, tools, usage |
| plugins/context_engine/__init__.py | 1-139 | F-29HQC | engine plugin discovery/loading |
| agent/agent_init.py | 1712-1761, 1940-1965 | F-2A232 | engine selection, engine tool registration |
| agent/turn_request_assembly.py | 133-260 | F-29PQ7 | request choke point, order of hooks and cache plan |
| agent/conversation_loop.py | 1368-1434, 1702-1706 | F-29T74 | select_context / on_turn_complete call sites, hold_stream |
| agent/turn_context.py | 1445-1500 | F-29RVX | build_api_messages, persistence-field stripping |
| agent/message_metadata.py | 33-56, 194-204 | F-29SP6 | message_uid, persistence-only fields |
| session_rules/turns.py | 715-722, 998-1000 | F-5T33X | real-user test, mint_uid |
| agent/prompt_caching.py | 471-540 | F-29ZYG | cache_control breakpoints |
| agent/prompt_cache_clock.py | 753-846 | F-5HQVA | cache warm/cold clock |
| agent/turn_usage.py | 171-235 | F-2A208 | usage normalisation incl. cache tokens -> engine |
| agent/turn_preflight.py | 86-130, 280-435 | F-2A0PX | compression triggers, proactive prune host commit |
| agent/context_compressor_prune.py | 156-262 | F-2A2AM | deterministic prune with archived originals |
| agent/context_compressor.py | 2047-5099 | F-29TM9 | built-in compressor |
| agent/turn_finalizer.py | 490-596 | F-29Z61 | transform_llm_output, post_llm_call |
| agent/chat_completion_helpers.py | 1610-1680 | F-29Q77 | assistant row build, native carriers |
| hermes_cli/plugins.py | 114-135 | F-289AH | VALID_HOOKS |
| hermes_cli/plugins_context.py | 185-200, 552-580 | F-5B7D4 | ctx.llm, register_context_engine, context refs |
| agent/plugin_llm.py | 467-620 | F-2A2MZ | side-model API for plugins |
| agent/memory_provider.py | 84-267 | F-2A1J4 | memory plugin ABC |
| agent/AGENTS.md | 21-105 | F-29V1F | loop, cache invariant, compression overview |
