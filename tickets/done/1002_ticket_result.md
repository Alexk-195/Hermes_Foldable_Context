# Ticket 1002 Result

Analysis of every automatic compaction / pruning layer in Hermes Agent (Lynx source `hermes_agent`), its
switches, and what a plugin `ContextEngine` owns. All paths are relative to `hermes_agent/`; every claim
names a path, a line range and a Lynx UID. No code was changed.

**Short answer.** Every Hermes compaction path ends in one funnel, `agent._compress_context` ->
`conversation_compression.compress_context` -> `agent.context_compressor.compress(...)`
(`agent/conversation_compression.py` L2839-2857, L2860-2916, F-2A1SP). With `context.engine: <ours>`,
`agent.context_compressor` is our engine (`agent/agent_init.py` L1782-1808, F-2A232). So no layer can
summarise our block structure away behind our back. But the **triggers** stay in the host: gateway
hygiene, the overflow recovery and the cache-edge/idle jobs call `compress()` without asking
`should_compress()`. The real risk is not "Hermes summarises us" but "our `compress()` does not shrink
the stored transcript, Hermes reads that as no progress, gives up with `compression_exhausted`, and the
gateway auto-resets the session" (see section 6).

## 1. Layers

Abbreviations: *stored* = persisted transcript `messages`. *request* = assembled `api_messages` after
`select_context`. *anchor* = real `prompt_tokens` of the last provider response plus a rough delta of
rows appended since (`agent/usage_anchor.py` L111-125, F-29XDN). Because the provider counted the
request we actually sent, an anchor already reflects our request-only folds. The delta and the rough
fallback measure stored rows.

| # | Layer | Trigger | Measures | Switch to disable | Owned by engine? | Evidence |
|---|---|---|---|---|---|---|
| 1 | Gateway session hygiene (before the agent runs) | `tokens >= 0.85*window` (hard-coded) OR `len(history) >= hygiene_hard_message_limit` (5000), history >= 4 | `session_entry.last_prompt_tokens` (actual) -> persisted anchor -> `estimate_messages_tokens_rough(history)` on stored | `compression.enabled: false` only; 0.85 has no key; raise `hygiene_hard_message_limit` | **Trigger no** (never calls `should_compress`). **Work yes**: a detached `AIAgent` builds our engine from config and calls `_compress_context(trigger="gateway_hygiene")` -> our `compress(force=False)` | `gateway/run_turn_hygiene.py` L52-100, L169-238, L675-782, L784-833 (F-27ZEN) |
| 1b | Hygiene fail-closed payload bound | hygiene did not land and `len(history) > hard_msg_limit` | message count | raise `hygiene_hard_message_limit`; runs **even with `enabled: false`** (L796-797) | no; request-only cut of oldest rows, stored transcript untouched | `gateway/run_turn.py` L94-117 (F-2868R); F-27ZEN L835-847 |
| 2 | Turn-start threshold preflight | `engine.should_compress(tokens)` | `_preflight_request_tokens`: anchor, else rough on **stored** + system + tools | `compression.enabled: false`; engine returns False | **yes** (engine decides) | `agent/turn_context_compaction.py` L280-399, L402-483 (F-29TR1); `agent/turn_context.py` L51-99 (F-29RVX) |
| 2b | Engine preflight maintenance | turn start, below threshold, no cooldown: `engine.should_compress_preflight(messages)` | engine's choice | default False; needs `enabled: true` | **yes**; exactly ONE `compress()` pass, `trigger="engine_preflight"` | F-29TR1 L486-526; ABC `agent/context_engine.py` L172-174 (F-29PXV); test `tests/agent/test_engine_preflight_wire.py` L1-25 (F-1WKMA) |
| 3 | Pre-API pressure check (every loop iteration) | `engine.should_compress(request_pressure)` | estimate on **request** after `select_context`, overridden by anchor, floored at last real prompt | `enabled: false`; engine returns False | **yes** | `agent/turn_request_assembly.py` L168-175, L255-295 (F-29PQ7); `agent/turn_preflight_gate.py` L60-102 (F-29PWX); `agent/turn_preflight.py` L86-152 (F-2A0PX) |
| 4 | Post-tool compression | `engine.should_compress(real)` after each tool round, skipped while `awaiting_real_usage_after_compression` | anchor -> `last_prompt_tokens` -> rough | `enabled: false`; engine returns False | **yes** | F-2A0PX L246-362 |
| 5 | Proactive tool-result prune: post-tool, turn-start cold cache, route change, cache-edge offload | post-tool: only in the `elif enabled` branch (no compression this round); others: `prompt_cache_is_cold` | engine's choice (gets `current_tokens`, `cold_cache`, `turn_start`) | `enabled: false`; `checkpoint_required: true` suppresses it; engine keeps the ABC no-op | **yes** (engine method). Host only swaps the **in-memory** list (new list and n>0). The built-in writes the DB itself | F-2A0PX L363-435; `agent/turn_proactive_prune.py` L18-102 (F-65GQH); built-in `agent/context_compressor_prune.py` L156-308 (F-2A2AM) |
| 6 | Overflow recovery (413, context-length, long-context tier, output-cap clamp) | provider error classified as context pressure | progress scored with `estimate_messages_tokens_rough` on **stored** (needs >5% drop or fewer rows) or payload bytes (413) | `enabled: false` -> turn fails with `compaction_disabled`, no compress | **work yes** (`compress(force=False)`, `bypass_cooldown=True`, `trigger="overflow"`), **trigger no** | `agent/turn_overflow.py` L88-218, L360-453 (F-2A16X); `agent/turn_recovery.py` L1822-1880 (F-29XZG) |
| 7 | Manual `/compress` | user | n/a | none (deliberately ungated, `acp_adapter/commands.py` L260, F-29PCY) | **yes**, `compress(force=True, focus_topic)` | `agent/conversation_compression_manual.py` L80-169 (F-29W64); docs `website/docs/developer-guide/context-engine-plugin.md` L327-332 (F-2711D) |
| 8 | Idle compaction (turn start and gateway background) | idle gap >= `idle_compact_after_seconds` and tokens > `threshold*summary_target_ratio` | `_preflight_request_tokens` on stored | `idle_compact_after_seconds: 0` (default) or `enabled: false`; per-channel override | work yes (`compress(force=False)`) | F-29TR1 L179-264; `gateway/run_watchers.py` L217-230 (F-285G8); default `hermes_cli/config_defaults.py` L678-681 (F-28FSC) |
| 9 | Cache-edge compaction / offload (prompt-cache lifecycle) | warm budget spent, human-paced chat, proven cache window, `last_prompt_tokens >= 0.5*threshold_tokens`, grew since last compaction | engine `last_prompt_tokens` / `threshold_tokens`, rough on stored | `enabled: false` (`_session_gate` "disabled") or `threshold_tokens` high enough | work yes: `compress_now(trigger="cache_expiry")` -> `compress(force=False)`; offload -> engine prune | `agent/prompt_cache_lifecycle/edge.py` L56-171 (F-65F01); `agent/prompt_cache_lifecycle/__init__.py` L8-33 (F-65F5Q); F-285G8 L193-215 |
| 10 | Micro-compaction (post-turn rolling summary) | each N turns | built-in only | `micro_compact: false` (default); only set if the engine **has** `_micro_compact_enabled` | n/a for a plugin | F-2A232 L1834-1849; `agent/turn_finalizer.py` L316 (F-29Z61) |
| 11 | Prepared compaction (`prepare_ahead`) | near trigger | built-in only | `prepare_ahead: false`; only attached when `isinstance(_cc, ContextCompressor)` | n/a | F-2A232 L1850-1852 |
| 12 | Codex native / app-server compaction | provider-side | wire | `codex_responses_native: false` (default), `codex_app_server_auto` | no | F-28FSC L658-667; `agent/native_compaction.py` L121 (F-29RYQ) |
| 13 | Tool output caps / spillover | each tool result | chars | `tool_output.max_bytes/max_lines`, `tool_budget.mcp_result_size_chars` | no (runs before the row exists; harmless to blocks) | `website/docs/user-guide/configuration.md` L1033-1073 (F-26PGV) |
| 14 | Exhaustion auto-reset (gateway) | turn result `compression_exhausted` | n/a | none; avoid producing `compression_exhausted` | no; **rotates the session to a fresh one** and replays the request | `gateway/run_turn_persistence.py` L412-437, L502-537 (F-27WTZ); `agent/conversation_loop.py` L1231-1237 (F-29T74) |
| 15 | Session rotation (legacy) | on commit | n/a | `in_place: true` (default) | n/a | F-28FSC L668-672; F-2A232 L1389-1391 |

Models used: the built-in summary uses the auxiliary `compression` route (`agent/AGENTS.md` L83-91,
L99-101, F-29V1F). With a plugin engine, every layer uses whatever our `compress()` does (no LLM, or
`ctx.llm`). Write-back: `compress()` output goes through `_commit_compaction` (in place, same session id,
pre-compaction rows soft-archived `active=0, compacted=1`) (F-2A1SP L4063-4168, L3504-3694; F-28FSC
L668-672). Before that commit the host rejects a candidate that is equal to the input (`no_progress`),
empty, or aborted (F-2A1SP L3388-3463). Prune output is only adopted in memory unless the engine
persists it itself (F-2A0PX L422-426; the built-in's own DB commit is F-2A2AM L252-304).

## 2. Switches

All switches are read in `agent/agent_init.py::_parse_compression_config` L1332-1407 (F-2A232). Defaults
are in `hermes_cli/config_defaults.py` L564-684 (F-28FSC).

| Key | Default | Effect |
|---|---|---|
| `context.engine` | `compressor` | selects the plugin engine (F-2A232 L1712-1761). Falls back to the built-in when the plugin is not found or `clone_for_agent()` raises, and in safe-worker mode (`--safe-mode`) (L1717-1718, F-29R84 L72-74) |
| `compression.enabled` | true | sets `agent.compression_enabled` (L1831). False: no automatic trigger at all (2, 2b, 3, 4, 5, 6, 8, 9; hygiene L796; overflow F-29XZG L1822-1849). Manual `/compress` still works |
| `compression.threshold`, `threshold_tokens`, `protect_*`, `target_ratio`, `tail_mode`, `proactive_prune_*`, `abort_on_summary_failure` | 0.50, … | **built-in only**, never passed to a plugin engine (F-2A232 L1787-1792, L1810-1824; docs F-2711D L343) |
| `compression.model_thresholds` | {} | **does** reach a plugin: assigned before `update_model()`. The ABC `update_model` applies it (F-2A232 L1801-1806; F-29PXV L249-266) |
| `compression.max_attempts` | 3 | per-turn compression/overflow attempts (F-2A232 L1341-1343, L1864) |
| `compression.checkpoint_required` | false | memory-provider checkpoint before every lossy compaction. Also suppresses the prune hook (F-2A0PX L394-401) and micro-compaction (F-2A232 L1836-1842). Codex app-server refused (F-29TN7 L97-109) |
| `compression.hygiene_hard_message_limit` | 5000 | hygiene message-count valve and payload bound (F-27ZEN L84). Values <= 0 are ignored (L74-82) |
| `compression.hygiene_timeout_seconds` / `_total_ceiling_seconds` / `_max_turn_hold_seconds` / `_failure_cooldown_seconds` | 30/600/10/300 | hygiene wait and cooldown (F-27ZEN L85-92) |
| `compression.context_timeout_seconds` / `context_total_ceiling_seconds` | 120/600 | wraps our `compress()` in a pooled thread with timeout. 0 = direct call (F-28FSC L633-643; F-2A0G9 L295-309; docs F-2711D L365-380) |
| `compression.idle_compact_after_seconds` | 0 | layer 8. Per-channel override in `gateway/config.py` L479-493 (F-284FC) |
| `compression.micro_compact`, `prepare_ahead`, `codex_responses_native` | false | layers 10-12 |
| `compression.in_place` | true | keep true (no session rotation) |
| engine attrs `emit_automatic_compaction_status = False`, `get_automatic_compaction_status_message()` | True | silence automatic status lines (F-29PXV L42-57, L83-85, L181-190) |

No environment variables or dedicated CLI flags exist for compaction (regex `HERMES_*COMPRESS*|COMPACT*|
HYGIENE*` and `add_argument("--*compress*")` found nothing in core). The only CLI-level effect is
`--safe-mode`, which drops plugin engines (F-29R84).

## 3. With `context.engine: <plugin>`

The engine owns:
- the decision of layers 2/3/4 (`should_compress`) and 2b (`should_compress_preflight`);
- **all compaction work** on every path (`compress`) and the prune hook (`prune_tool_results_only`);
- `threshold_tokens`, `context_length`, `last_prompt_tokens`, which the host reads directly
  (F-29PXV L68-85). The ABC default `threshold_percent` is 0.75, not 0.50;
- automatic-gate hooks, if defined: `get_active_compression_failure_cooldown`,
  `_automatic_compression_blocked`, `_compression_block_reason`, all looked up by `getattr` on the
  engine type (F-2A1SP L1416-1439; F-2A0PX L95-104). These are private, undocumented seams.

Still run regardless of the engine, with only `compression.enabled` as the off switch:
- gateway hygiene trigger (85% / 5000 messages; F-27ZEN L169-238). The work goes to our `compress()`.
- hygiene payload bound (1b): runs even with compression off.
- overflow recovery trigger (F-2A16X L141-179). The work goes to our `compress()`.
- idle and cache-edge triggers (8, 9). The work goes to our `compress()`/prune.
- exhaustion auto-reset (14), whenever a turn ends with `compression_exhausted`.
- built-in pieces that check `isinstance`/attributes stay inactive (10, 11).

Subagents and the hygiene agent each build their own engine via `clone_for_agent()` (F-2A232 L1739-1745).
The hygiene agent gets `bind_session_state(...)` (F-27ZEN L727-734) but has `enabled_toolsets=["memory"]`,
so no engine tools there (L700-704). Engine tools need `context_engine` in `enabled_toolsets` when a
platform pins toolsets (F-2A232 L1940-1966).

## 4. Wrapping the built-in `ContextCompressor`

- Technically possible: the host treats any object as the engine. A plugin engine that subclasses the
  built-in compressor is a tested case
  (`tests/agent/test_context_engine_plugin_session_db.py` L225, F-5TVN0). Catalog plugins import it
  (`hermes-vcc`, `model-picker`, `scripts/ci/catalog_core_imports/h.json` L326, `m.json` L98; F-65642,
  F-655SR).
- Policy: `agent.context_engine` is on the published API (`hermes_cli/data/plugin_api.json` L18,
  F-5B7AA). `agent.context_compressor` is **not** on it (no match in plugin_api.json).
  - Root rule: "plugins use only the published plugin API ... `scripts/boundary_lint.py` fails the test
    suite ... on new ones" (`AGENTS.md` L138-140, F-1WVSR).
  - The lint scans only bundled modules under `plugins/` with a `plugin.yaml` and counts against a
    baseline (`scripts/boundary_lint.py` L2-20, L58-75, F-5B6Z0).
  - For a user plugin in `$HERMES_HOME/plugins/`, the same rule only produces a `hermes plugins validate`
    warning (plugin_api.json L3-4).
- Verdict: our out-of-tree plugin *may* delegate to `ContextCompressor`, but that is a private import
  with no stability guarantee (5,000-line class F-29TM9 L2047-5099; constructor args F-2A232
  L1810-1824). If the plugin is ever bundled upstream, the boundary lint fails.
- Preferred: use our own deterministic emergency fold. If an LLM summary is wanted, call `ctx.llm`. Do
  not subclass the compressor.

## 5. Request-only folds vs. durable folds

- Request-only (`select_context`) folds shrink what the provider counts. Layers that use the anchor or
  `last_prompt_tokens` (3, 4, hygiene "actual"/"anchored", cache edge) therefore see the folded size.
- Layers that fall back to the rough estimate measure the **unfolded stored** transcript:
  - turn-start preflight without an anchor (F-29RVX L96-99);
  - hygiene after a restart without an anchor (F-27ZEN L197-198);
  - idle (F-29TR1 L194);
  - overflow progress scoring (F-2A16X L190-210).

  The anchor delta also counts new stored rows unfolded.
- Layers 2-4 still only fire if **our** `should_compress` says so. If the engine computes its own
  fold-aware size and ignores the host figure, they stay quiet. Hygiene, overflow, idle and cache-edge
  do not ask.
- Durable commit routes:
  - (a) `compress()` return value. The host commits it in place: originals archived as compacted rows,
    `message_uid` preserved, engine-stamped uids kept (F-2A1SP L4128-4168; docs F-2711D L159-195).
    Driven at turn start by `should_compress_preflight() -> True` (layer 2b, once per turn). This is
    **the batched-apply hook**, and Hermes counts it as a compaction, the sanctioned cache break
    (F-29V1F L57-59, L90-91).
  - (b) `prune_tool_results_only`: the host only adopts the list in memory. The built-in persists by
    itself, through core `commit_compaction` (F-2A2AM L252-304). For a plugin this is not durable.
    Treat it as volatile and do not use it for folds.
- `compression.checkpoint_required: true`:
  - every `compress()` (ours included) needs a memory provider with checkpoint API v2 first (`on_pre_compress`),
    otherwise it fails closed (F-29TN7 L19-60; docs `memory-provider-plugin.md` L290-308, F-2703A);
  - it also suppresses the prune hook (F-2A0PX L394-401) and micro-compaction.

  Keep it false.

## 6. Overflow safety

- `enabled: false`: a context overflow ends the turn with `compaction_disabled: True`. The session is
  persisted unchanged, there is no `compression_exhausted` and no auto-reset. The user must run
  `/compress` or `/new` (F-29XZG L1822-1849; test `tests/agent/test_413_compression.py` L1556-1576,
  F-1WSCN). Blocks are safe, but the user is stuck.
- `enabled: true`: overflow calls our `compress(force=False)`. If the returned stored list is not >5%
  smaller (or fewer rows), it is "cannot be shrunk further" -> `fail_turn(compression_exhausted=True)`
  (F-2A16X L433-453, L112-116). The gateway then **auto-resets** the session and replays the request
  (F-27WTZ L432-437, L502-537). The same happens after preflight exhaustion (F-29T74 L1231-1237). An
  unchanged return is additionally recorded as `no_progress` (F-2A1SP L3419-3431).
  - Soft exits that do not reset: a lock skip, or a transient block (`cooldown:*`/`structural_backoff:*`
    reason) (F-2A16X L160-171; F-2A1SP L1459-1472).
- Last resort for our engine: `compress()` must always be able to shrink the stored list durably while
  keeping block identity.
  1. Commit all queued folds.
  2. Then fold oldest unfolded blocks to stubs `[B-xxxx folded: <one line>]` with `message_uid` kept and
     originals in the engine store, so LOAD can restore them.
  3. Never drop the system row, the last real user row or tool-call/result pairs.
  4. Only if still too big, merge the oldest stubs into one index stub that lists their IDs.

  This always beats the 5% bar without losing the block map. Optional extra (private seam, test it):
  return a `cooldown:` reason from `_compression_block_reason` so the overflow becomes a soft defer.

## 7. Tests

Existing tests pinning these switches:
- `tests/agent/test_413_compression.py` L921 (no preflight when disabled), L1556 (413 not compressed
  when disabled), L659/L761/L806 (engine status opt-out) (F-1WSCN);
- `tests/agent/test_engine_preflight_wire.py` (layer 2b contract) (F-1WKMA);
- `tests/agent/test_plugin_context_engine_init.py` L40-122 (engine init, tools survive pinned toolsets,
  autoraise suppressed) (F-1WP0G);
- `tests/agent/test_per_model_threshold_init_ordering.py` L42 (F-1WGYS);
- `tests/agent/test_proactive_prune_archive.py` L196 (plugin prune adopted) (F-63BBK);
- `tests/agent/test_proactive_prune_checkpoint_gate.py` (F-5B5E4);
- `tests/agent/test_idle_compaction.py` L28-33 (F-1VZ9Q);
- `tests/agent/test_native_compaction.py` L106-114 (F-1VSQ0);
- `tests/agent/test_context_engine_plugin_session_db.py` (F-5TVN0);
- `tests/agent/test_context_engine_message_uid.py` (F-1WE0R);
- `tests/gateway/test_session_hygiene.py`: hard message limit L628, cooldown L845, bound payload
  L1162-1258 (F-1R94X).

E2E plan "compaction off, our engine in control" (in our plugin repo; run Hermes tests via
`scripts/run_tests.sh`, never bare pytest, `AGENTS.md` L144-146, F-1WVSR):
1. Temp `HERMES_HOME`, `config.yaml` with the snippet below. Real `AIAgent` built like F-1WP0G L45-63
   (patch `load_context_engine` or install the plugin dir). Mock provider via
   `agent.client.chat.completions.create.side_effect` (F-1WSCN L1561).
2. Assert `agent.context_compressor.name == "lynx_blocks"`. Spy `_compress_context`: over N turns with
   big tool outputs, only `trigger="engine_preflight"` occurs, and the stored rows after commit keep
   `message_uid` and carry stubs.
3. Overflow: make the first call raise a context-length error. Assert our `compress()` ran,
   `compression_exhausted` is absent and the retry succeeds.
4. Gateway: reuse the `_make_bound_runner(cfg_text=...)` pattern (F-1R94X L1123-1132) with a 5,001-row
   transcript. Assert hygiene calls our engine (not `ContextCompressor`) and the block map survives.
5. Negative: `enabled: false` + overflow -> `compaction_disabled`, transcript unchanged.

## Recommended configuration

```yaml
context:
  engine: lynx_blocks            # our plugin; must equal engine.name
compression:
  enabled: true                  # keeps 2b (durable batch commit) and overflow routed to OUR compress()
  checkpoint_required: false     # else every compress() needs a checkpoint-v2 memory provider
  in_place: true                 # no session rotation
  micro_compact: false           # built-in only, keep off
  prepare_ahead: false
  idle_compact_after_seconds: 0  # no idle/background compaction jobs
  codex_responses_native: false
  hygiene_hard_message_limit: 1000000   # neutralise the message-count valve and payload bound
  max_attempts: 3
  model_thresholds: {}           # do not let the host override our threshold via update_model
```

Hard-off variant (research and A/B only): `compression.enabled: false`. Nothing automatic runs and
overflow fails the turn without reset, but the durable commit path is then only manual `/compress`.

Engine methods to implement (`ContextEngine`, F-29PXV):
- `name`, `update_from_response` (track real `prompt_tokens`, cache read/write), `update_model`
  (set `context_length` and a high `threshold_tokens`, e.g. 0.90 x window).
- `should_compress(tokens)`: compute our own fold-aware size, ignore the host figure when unanchored.
  True only above the emergency line. `should_compress_info`.
- `should_compress_preflight(messages)`: True when the fold queue is non-empty and our own cache-cold
  clock says so (`agent.prompt_cache_clock` is not public API) or pressure is high.
- `compress(messages, current_tokens, focus_topic, force, memory_context)`: apply committed folds
  durably and return a new valid list (uids kept, tool pairs intact). Emergency ladder as in section 6.
  Never return an equal list when called from overflow.
- `select_context(...)`: request-only `[B-xxxx]` rendering and pending folds. Stable output when nothing
  changed.
- `prune_tool_results_only`: leave the ABC no-op (not durable for plugins).
- `get_tool_schemas` / `handle_tool_call` (`context_ops`).
- `has_content_to_compress`, `emit_automatic_compaction_status = False`.
- `clone_for_agent` (DB handles), `bind_session_state(session_db, session_id, persistence=None)`,
  `on_session_start(..., boundary_reason="compression")`, `on_session_reset`, `on_turn_complete`.

## Open risks

1. **Auto-reset on no progress.** If `compress()` is called (hygiene, overflow, cache edge) and returns
   the transcript unchanged or less than 5% smaller, overflow ends in `compression_exhausted` and the
   gateway wipes the session to a fresh one (F-2A16X L433-453; F-27WTZ L432-437). Our `compress()` must
   always have a durable, block-preserving shrink.
2. Hygiene 0.85 is hard-coded and runs on the rough stored estimate when no real usage is known (after a
   gateway restart without an anchor). It fires our `compress()` in a fresh agent, so the fold state
   must load from the durable store in `bind_session_state`/`on_session_start`, not from memory.
3. The host's rough estimates count unfolded stored rows. Request-only folds alone do not keep hygiene,
   idle or overflow scoring quiet. Commit folds durably via 2b in batches.
4. Durable commits rewrite the stored history in place. Any unexpected behaviour of the host-side
   post-processing (`_ensure_compressed_keeps_last_assistant_reply`, todo-snapshot fold, user-anchor
   insert, F-2A1SP L4107-4127) must be tested against our stub format.
5. Prune-hook output is in-memory only for plugins. Relying on it would diverge live and stored
   transcripts (inferred from F-2A0PX L422-426 and F-2A2AM L252-304; not traced through the flush code).
6. Private seams (`_automatic_compression_blocked`, `_compression_block_reason`, delegating to
   `ContextCompressor`) are not on the plugin API and can change without notice.
7. `compress()` may run on a pooled thread under a host timeout. A timed-out pass is discarded, so do
   not publish fold state outside the commit (docs F-2711D L365-380).

## Corrections to 1001

- The proactive prune is not "host-committed" for a plugin: the host only adopts the list in memory. The
  built-in persists by itself (F-2A2AM L252-304). The post-tool prune runs only when no compression
  fired this round (F-2A0PX L363-377). Turn-start, route-change and offload calls also exist (F-65GQH).
- Hygiene prefers real `last_prompt_tokens`, then the anchor, and uses the rough estimate last
  (F-27ZEN L181-198; docs F-27048 L89-94). It ignores `should_compress` but routes the work to the
  active engine.
- Plugin engines do not get `compression.threshold`. The ABC default is 0.75 (F-29PXV L80;
  F-2A232 L1787-1792).
- Additional layers 1001 did not list: idle compaction, cache-edge compaction/offload, hygiene payload
  bound, exhaustion auto-reset, engine preflight maintenance.
- `commit_compaction` exists in `agent/conversation_compression_archive.py` (imported at F-2A2AM L267).
  1001's L82-106 range (F-29S4B) was not re-checked.
