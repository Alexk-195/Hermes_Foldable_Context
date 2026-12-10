# Ticket 1140: Remove SUM from the model DSL; emergency summaries become FLD nodes

The `context_ops` DSL offers the model `SUM [c=<ids>] r=<ids> [focus]`. In the tree, SUM does what FLD
does (new inner node, edges to the replaced blocks, those blocks leave the frontier, LOD restores them).
The only difference is that a second LLM call writes the text instead of the model writing its own stub.
That costs an extra call, a timeout and token budget, and the "send SUM in a separate call" special case.
It also had a high rejection rate: 6 applied / 10 rejected in run 1018 (`fable_review.md:162`). The
review recommends freezing or removing SUM by the model (`fable_review.md:332`).

The emergency ladder still needs "a fold whose text another model wrote", but it does not need a node
kind of its own for that. It should write its summaries as FLD nodes.

## Findings (analysis before the ticket)

- `fold()` (`tree_ops.py:396`) and `summarize()` (`tree_ops.py:441`) write the same structure: new node,
  one edge per replaced block (`fold` resp. `summary`, with `position`), `block_state` row
  (`folded` resp. `summarized`, `node` = new node), `replace_in_frontier`.
- What `summary` adds:
  - its own rendering `[B-n] text [sources: ...]` (`tree_store.py:729`);
  - the check "shorter than its sources" (`tree_ops.py:460`);
  - `context` edges for `c=`. These are never read outside `tests/test_tree_ops.py:346`. The ladder
    passes the task text to the summariser directly as `background`.
- Report, search, FTS, headlines, LOD and `STRUCTURAL_EDGES` already treat `fold` and `summary` the same.
  `report.py` does not filter by op code `SUM`.
- The 500/1500-character stub limit is enforced only in `ops_parser.py:367`. The ladder builds
  `FoldOp` directly (`compaction.py:265`), so a longer summary text is fine as an FLD.
- FLD sources are real relations (`edges` + `block_state`), not only text. The header
  `[B-n = FLD B-a..B-d]` is rendered from the edges. (There are no SQL `FOREIGN KEY` constraints;
  integrity is kept by `tree_ops`.)

## Tasks

1. **Emergency ladder:** `compaction._apply_summary` is replaced by `_apply_fold` with the summary text
   (the tools line stays appended). Before that, check "shorter than the sources" in `compaction.py`, as
   is already done for the headline stub. Keep the fallback to the headline stub, the
   `summaries.stats["summaries"]` / `["headline_stubs"]` counters and the usage rows `source='sum'`.
2. **Parser (`ops_parser.py`):** remove `SUM`, alias `SUMMARIZE`, `SumOp` and the fields `c=` / `r=`
   (`context`, `replace`). `SUM`/`SUMMARIZE` gets a clear rejection, e.g. `SUM was removed; use FLD
   <ids> <stub> (write the summary yourself)`.
3. **`tree_ops.py`:** remove `summarize`, `sum_inputs`, the pre-transaction call (`presums`) and the
   `summariser` parameter of `apply_ops`, plus the SUM entry in `kinds`/handler. Update the module
   docstring.
4. **Model-facing texts:** `TOOL_SCHEMA` (`context_ops_tool.py:60`), the system hint
   (`engine.py:87`), notices/suggestions, and the result texts (hints with "summarized") where they
   offer SUM.
5. **Engine:** remove the summariser used for model SUM (`engine.py`, around lines 315-345). Keep the
   `ctx.llm` path for emergency summaries (`_emergency_summaries`) and abstracts. Keep the `sum.*`
   settings since the ladder uses them; renaming them is out of scope (note it in the result if
   worthwhile).
6. **Stays for existing databases:** kind `summary`, state `summarized`, edges `summary`/`context` in the
   schema, the rendering of `summary` nodes, and the handling in report/search/headlines/LOD. Mark them
   as "legacy, no longer written" in a comment.
7. **Tests:** delete or rewrite the SUM tests (13 files under `hermes_plugin/lynx_blocks/tests`).
   New tests: the parser rejects SUM with a hint; an emergency summary is a `fold` node with `fold`
   edges and `folded` state and full text (longer than 1500 characters is allowed); "not shorter" falls
   back to the headline stub; an old `summary` node in the DB still renders and can be LOD'ed.
8. **Docs:** `README.md`, `CONTRIBUTING.md` (settings table: `sum.*` now means only emergency
   summaries), `hermes_plugin/lynx_blocks/README.md`, the paper `docs/paper/lynx_blocks.tex` (op list,
   figure with FLD and SUM), `docs/figures/` (`fig1_block_tree`, `fig2_four_ops`, README), and the
   `@keywords` headers of the touched files.

## Acceptance Criteria
- [ ] The model can no longer send SUM (not in the parser, the tool schema, the system hint or the notices); an attempt is rejected with a hint to FLD
- [ ] The emergency ladder writes summaries as `fold` nodes (edges `fold`, state `folded`), with the headline-stub fallback unchanged
- [ ] `tree_ops` no longer contains SUM logic (no `presums`, no `summariser` parameter)
- [ ] Old databases with `summary` nodes still render, search and LOD correctly
- [ ] All tests are green (`pytest`), and the new tests above exist
- [ ] README, CONTRIBUTING, plugin README, paper and figures name only FLD, LOD, DRP, SRC as model ops
- [ ] `./context.py` returns exit code 0

## Notes
- Expected effort: about half a day to one day (code is small; tests and paper are the bulk). No split
  unless the paper/figure part grows.
- Out of scope: removing `u=`, the ID styles, listing-mode SRC (also proposed in `fable_review.md:332`);
  renaming `sum.*` settings.
- Lost on purpose: the `context` edge from an emergency summary to the task block (never read).

## Related Tickets
- Related: #1013 (DSL), #1014 (op semantics), #1017 (SUM via ctx.llm), #1024 (emergency summaries), #1035 (SUM budget), #1090
