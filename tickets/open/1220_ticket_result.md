# Ticket 1220 Result

DRP now has the same line shape as FLD: `DRP <ids> [<text>]`. `u=` is removed. The unfinished bare-text work in the tree (DRP/LOD/PRT text, ID-in-text guard, `test_uniform_syntax.py`) was reviewed and kept.

## Changes Made
- `ops_parser.py`: DRP grammar and `_USAGE` without `u=`; `_OWN_FIELDS` no longer lists DRP; any `u=`/`user=` field on a DRP line (before or after the IDs, any case or spacing) is rejected with the single message `DRP no longer takes u=; write DRP <ids> <text>`. `DropOp.u` stays as an always-None attribute so old code and rows keep working. `reason=<text>` stays an alias of the bare text.
- `tree_ops.py`: dropped all `u=` validation (real-user, itself-dropped, unknown ID) and the `authorised_by` edge written by drops; rejection suggestion is `DRP <ids> <text>` (bare text). `not_in_context` still mentions "on request of B-x" for legacy blocks; `readable()` unchanged (every existing block is readable; this applies to all dropped blocks and does not change what SRC returns).
- `context_ops_tool.py`, `engine.py` (system prompt), `notices.py` (`SYNTAX_REMINDER`): new syntax, no `u=`.
- `search.py` (docstring only), `message_blocks.py` (docstring only): legacy marker `(dropped on user request; ...)` in SRC is kept for old `authorised_by` blocks.
- `README.md` (intro and DSL section), `docs/paper/lynx_blocks.tex` (DRP table row, SRC marker sentence, rejection example, two limitation sentences).
- `viewer.py`: not touched (never offered `u`; it still shows legacy `user_reason`).
- Tests: updated `test_ops_parser.py`, `test_drp_reason.py`, `test_context_ops_tool.py`, `test_tree_ops.py`, `test_search.py`, `test_emergency_summaries.py`, `test_uniform_syntax.py`; new `test_legacy_drp_u.py` (u= rejection, no new `authorised_by` edge, legacy block still marked in SRC/loadable/explained, legacy rows in `report.py` and `viewer.load_data`, regression on the raw lines of ops 1523-1528 and 1725-1727 hard-coded, ID-in-text for LOD/PRT).

## Testing
Hermes test env: `461 passed, 14 skipped`, also with `LYNX_BLOCKS_VIEWER_HOST=0.0.0.0 LYNX_BLOCKS_VIEWER_PORT=8790` exported (461/14) and with PYTHONPATH unset (461/14). `./context.py` exits 0. The tool description stays under its 1800 character test.

## Notes
- Open questions decided as proposed: DRP text is optional; `u=` is rejected with the single message (not silently accepted).
- Not done: the now-unused `is_real_user` plumbing (`real_user_blocks`, `apply_ops(is_real_user=...)`) is left in place as harmless; removing it would touch many call sites and tests. Nothing committed.
- The regression test uses the eight DRP raw lines from the live DB (copied read-only); the FLD op 1527 is not a DRP and was left out.
