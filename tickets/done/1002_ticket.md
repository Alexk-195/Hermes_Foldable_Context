# Ticket 1002: Hermes Agent: how auto-compaction works and how to switch it off or wrap it

Sub-ticket of 1000. The prototype will be a Hermes Agent plugin (decision from ticket 1001). Our plugin manages the
context itself (block UIDs, `context_ops` tool, FOLD/REPL/LOAD/DROP, batched apply). Hermes' own automatic
compaction must not fight it: it measures the unfolded history and would summarise our block structure away.

Find out exactly how auto-compaction is built in Hermes and every way to switch it off, raise its thresholds or
wrap it, so that our plugin is in control. Starting point: `tickets/open/1001_ticket_hermes_agent.md` (sections 2,
6, 10, 11); verify its claims, do not just copy them.

## What to analyse

1. **All compaction / pruning layers** and their triggers, with file, line range and Lynx UID:
   - gateway session hygiene (85% of the window, rough estimate, before the agent runs),
   - `ContextCompressor` (default 50%), preflight `should_compress` / `should_compress_preflight`,
   - compaction after a context-overflow API error, manual `/compress`,
   - proactive tool-result prune `prune_tool_results_only`,
   - any other truncation (tool output caps, history limits, session rotation).
   For each: what it measures (stored transcript or the request after `select_context`), which model it uses,
   what it writes back (in place, archive), and whether a context engine can veto or replace it.
2. **Switches**: every config key (`config.yaml`, e.g. `compression.*`, `context.engine`), CLI flag, environment
   variable or engine method that disables or tunes each layer. Defaults and where they are read.
3. **Context engine replacement**: what happens when a plugin engine is selected via `context.engine: <name>`.
   Which layers does the engine then own (`should_compress`, `compress`, `prune_tool_results_only`, ...), and
   which still run regardless of the engine (gateway hygiene, overflow recovery)?
4. **Wrapping the built-in `ContextCompressor`**: can a plugin engine subclass or delegate to it (e.g. as an
   emergency fallback when our folds are not enough)? Does the project's plugin-boundary lint forbid importing core
   classes from a plugin? Cite the lint rule.
5. **Request-only folds vs. durable folds**: if our engine folds only in `select_context`, do the layers that
   measure the stored transcript still fire? Can folds be committed durably (prune hook, `commit_compaction`) and
   what does `compression.checkpoint_required` change?
6. **Overflow safety**: if all automatic compaction is off and the context still overflows, what does Hermes do?
   We need a last-resort path that does not destroy the block structure.
7. **Tests**: which existing tests cover these switches; how could we test "compaction off, our engine in
   control" end to end?

## Output

`tickets/open/1002_ticket_result.md`:
- table of layers: layer | trigger | measures | switch to disable | owned by engine? | evidence (path, lines, UID)
- recommended configuration for our plugin (concrete `config.yaml` snippet and engine methods to implement)
- open risks
Keep it factual and compact (about 150-250 lines). No code changes in this project.

## Acceptance Criteria
- [x] Every compaction/pruning layer listed with trigger, switch and evidence
- [x] Clear answer which layers a plugin context engine replaces and which still run
- [x] Recommended configuration and last-resort overflow strategy for the plugin

## Notes
Use the `Lynx_Search_Agents` MCP tools with `source="hermes_agent"` (read the lynx-search skill first).

## Related Tickets
- Blocks: prototype tickets of 1000
- Blocked by: none
- Related: 1000 (parent), 1001 (harness survey)
