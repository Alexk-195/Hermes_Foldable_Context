# Ticket 1003: OpenCode: how auto-compaction works and how to switch it off or wrap it

Sub-ticket of 1000. Same investigation as ticket 1002 (Hermes Agent), for **opencode**, the fallback base for the
prototype (decision from ticket 1001). Our plugin manages the context itself (block UIDs, `context_ops` tool,
FOLD/REPL/LOAD/DROP, batched apply). OpenCode's own automatic compaction must not fight it: according to the
survey it is checked before the plugin `context` hook runs and measures the unfolded history, so it may collapse
our block structure.

Find out exactly how auto-compaction is built in opencode and every way to switch it off, raise its thresholds or
wrap it, so that our plugin is in control. Starting point: `tickets/open/1001_ticket_opencode.md` (sections 2, 5,
6, 10, 11); verify its claims, do not just copy them. The results must be comparable with ticket 1002.

## What to analyse

1. **All compaction / pruning / truncation layers** and their triggers, with file, line range and Lynx UID:
   - auto-compaction before each step (`runStep`, `compact`, settings `auto`, `buffer`, `keep`, `background`),
   - overflow recovery after a provider context error (`recoverOverflow`),
   - manual `/compact`, provider-native compaction,
   - background compaction while the cache is warm,
   - tool output truncation (`ToolOutput.truncate`) and any pruning of old tool results,
   - history loading from the latest compaction (`latestCompaction`), any other limit.
   For each: what it measures (stored history, the request after the `context` hook, provider usage), which model
   it uses, what it writes (compaction message row, files), and whether a plugin can veto or replace it.
2. **Switches**: every config key (`opencode.json` / `opencode.jsonc`, e.g. `compaction.*`), CLI flag, environment
   variable or plugin API (`compaction` hook, `State.Transformable<Editor>.configure`, observers) that disables or
   tunes each layer. Defaults and where they are read.
3. **Plugin control**: what the `compaction` hook can do (set `result`, skip the model request, ...), in which
   order it runs relative to the `context` hook, and which layers still run regardless of the plugin.
4. **Wrapping the built-in compaction**: can our plugin call or delegate to the built-in compaction as an
   emergency fallback? Which parts of the hook API are experimental?
5. **Request-only folds vs. durable folds**: our folds live only in the request (the history is append-only). Do
   the layers that measure the stored history still fire? Can the plugin feed its own size estimate into the
   check, or write something durable (e.g. a compaction row) without losing the originals?
6. **Overflow safety**: if all automatic compaction is off and the context still overflows, what does opencode
   do? We need a last-resort path that does not destroy the block structure.
7. **Tests**: which existing tests cover these switches; how could we test "compaction off, our plugin in
   control" end to end?

## Output

`tickets/open/1003_ticket_result.md`, same structure as 1002:
- table of layers: layer | trigger | measures | switch to disable | controllable by plugin? | evidence (path, lines, UID)
- recommended configuration for our plugin (concrete config snippet and hooks to implement)
- open risks
Keep it factual and compact (about 150-250 lines). No code changes in this project.

## Acceptance Criteria
- [x] Every compaction/pruning/truncation layer listed with trigger, switch and evidence
- [x] Clear answer which layers a plugin can control and which still run
- [x] Recommended configuration and last-resort overflow strategy for the plugin

## Notes
Use the `Lynx_Search_Agents` MCP tools with `source="opencode"` (read the lynx-search skill first).

## Related Tickets
- Blocks: none
- Blocked by: none
- Related: 1000 (parent), 1001 (harness survey), 1002 (same analysis for Hermes)
