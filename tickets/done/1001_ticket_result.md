# Ticket 1001 Result

Six sources from the Lynx index were analysed, one subagent each: codex, cline, crush, hermes_agent, opencode,
fantasy_lib. Each report is in `1001_ticket_<harness>.md` with file, line and UID evidence.

## Comparison

| Harness | Rating (1-5) | Plugin / fork | Best integration point | Size estimate |
|---|---|---|---|---|
| opencode | 2 | plugin | `session.hook("context")` in `SessionModelRequest.prepare` (`packages/core/src/session/model-request.ts` 374-576, F-3F4NG) | 600-900 LOC TS |
| hermes_agent | 2 | plugin | `ContextEngine.select_context()` called from `assemble_api_request` (`agent/turn_request_assembly.py` 168-175, F-29PQ7) | not estimated |
| cline | 2 | plugin (optional core patch 100-200 LOC) | plugin message builder (`session-runtime-orchestrator.ts` 1297-1321, F-40XX) | 700-1000 LOC TS |
| fantasy_lib | 2 | library, no change | `PrepareStep` (`agent.go` 460-493, F-5371C) + model wrapper (`model.go` 268-277, F-536ZG) | 1100-1400 LOC in the harness |
| crush | 3 | fork | `PrepareStep` in `sessionAgent.Run` (`internal/agent/agent.go` 1049-1142, F-NDTK) | 800-900 LOC Go |
| codex | 4 | fork | new `ContextManager::apply_block_ops` next to `replace_compacted` (`core/src/context_manager/history.rs` 1120-1163, F-AW2C) | 1600-2000 LOC Rust |

## Cross-cutting findings

1. **Ops as a tool call, not as a text block.** Four reports (opencode, hermes_agent, cline, fantasy_lib) found
   that no harness offers a clean place to strip text from a finished assistant message before it is stored, and
   that the op text streams to the UI. A registered `context_ops` tool avoids both. This changes the encoding
   decision of ticket 1000: the short DSL can still be the tool's argument string, so token cost stays low.
2. **The built-in auto-compaction gets in the way everywhere.** It measures the unfolded history and may summarise
   the block structure away. It must be switched off, its threshold raised, or the plugin must wrap it.
3. **Rendering must be deterministic.** In every plugin variant the transform runs per request (in some harnesses
   several times), not once. Any non-determinism breaks the prompt cache on every turn.
4. **Stable message IDs** exist in opencode (`msg_...`), hermes_agent (`message_uid`), codex (`history_sequence`)
   and crush (UUID in SQLite). Cline regenerates them on save, so its block IDs must be derived from a content hash.
5. **Cache metrics** are stored per turn in opencode, cline and codex; hermes_agent reports them per call and has a
   cold-cache clock (`prompt_cache_is_cold`); crush only uses them for cost; fantasy_lib returns them per step.
6. **Applying batches when the cache is cold anyway** (hermes_agent) costs no extra cache miss: a useful
   addition to the threshold rule.
7. **Tool call / tool result pairs** must be folded together, otherwise strict providers reject the request (crush).

## Recommendation

Base the prototype on **hermes_agent**, with **opencode** as the second candidate.

- hermes_agent has a dedicated, swappable `ContextEngine` slot for exactly this job, a FOLD-like mechanism already
  (`prune_tool_results_only` saves the original and leaves a stub), a cheaper-model call for plugins (`ctx.llm`),
  and cold-cache detection. It is Python, like this project's scripts. Risk: only one engine can be active, so the
  plugin replaces or must wrap the built-in compressor.
- opencode is equally easy (pure plugin, stable IDs, per-turn cache numbers in storage, append-only history), but
  its auto-compaction runs before the plugin's folds and part of the hook API is experimental.
- codex and crush need forks of large, fast-moving core files and are not recommended for the prototype.

## Notes
- Reports were written by subagents from the Lynx index only; the claims were not checked against a running harness.
- Open question for ticket 1000: confirm the switch from an inline text DSL to a `context_ops` tool call carrying
  the short DSL as its argument.
