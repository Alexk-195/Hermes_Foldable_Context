# Ticket 1180 result: Persistently protect context blocks with PRT

## Summary
`PRT <ids>` (alias `PROTECT`) permanently protects frontier blocks of the calling session. Non-destructive (no content or frontier change, no new frontier snapshot); writes a protection record and an `ops` row. No unprotect.

## Changes
- `tree_store.py`: append-only table `protections` (session, block_id, op_id, created_at; unique per session+block), added to `TABLES` (UPDATE/DELETE triggers); `Store.protected_ids(session)`, `_Tx.add_protection`.
- `ops_parser.py`: `PRT`/`PROTECT` grammar, `ProtectOp`, usage text.
- `tree_ops.py`: `_Call.protect`; permanent protections merged into `protected_reasons`/`protected` for FLD, DRP, LOD `replace=` (all-or-nothing, ranges and tool-pair expansion). Unknown/non-frontier IDs reject the whole PRT line; repeat reports "already protected" and inserts nothing.
- `compaction.py`: `_protected()` merges permanent protections (all three callers: ladder, in-loop fold, `foldable`), so units containing them are skipped; no-progress behaviour unchanged.
- `notices.py`: candidates exclude permanently protected units; syntax reminder mentions PRT.
- `context_ops_tool.py` (tool description), `engine.py` (system prompt), README (new section): describe PRT as permanent.
- `viewer.py`: data response has `protected` per block (tolerates DBs without the table); row shows `[protected]`, detail shows `protection:` status.
- Tests: new `tests/test_protect.py` (21 incl. parametrized); `test_tree_store.py` trigger test now has a protections row; `test_context_ops_tool.py` description-length bound 1700 -> 1800.
- Not touched: tickets 1150/1160/1170 and results, `fable_review.md`, `~/.hermes`, `/home/mint/hermes_agent`. Hermes not started. Nothing committed.

## Testing (order: pure, Hermes env, context.py)
1. Pure: `<hermes_dev test venv>/bin/python -m pytest -q` -> `407 passed, 13 skipped in 22.99s`
   Skips: all 13 are `could not import 'agent.context_engine'` (Hermes `agent` package absent in the plain venv).
2. Hermes env: `cd /home/mint/hermes_dev && HERMES_HOME=$T LYNX_BLOCKS_DB=$T/db.db LYNX_BLOCKS_CONFIG=$T/c.yaml scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
   -> `=== Summary: 30 files, 476 tests passed, 0 failed, 13 skipped (100% complete) in 60.2s (12 workers) ===`
   The runner does not print skip reasons; I did not identify the 13 skips there (same count as the pure run, so possibly the same cause, unverified).
3. `./context.py` -> exit code 0

STATUS: DONE
