# Ticket 1190 result: DRP reasons and richer operation details in the dashboard

## Implemented
- `ops_parser.py`: `DRP <ids> [u=<id>] [reason=<text>]`. `reason=` is DRP-only, case-insensitive, takes the rest of the line after optional `u=`, and is limited to `OpsLimits.max_text` (1500). Empty, malformed, duplicate-author and over-limit reasons give line errors. A later `u=...` string is preserved as reason text, not parsed as an author field. FLD/LOD free-text handling is unchanged.
- `tree_ops.py`: `DropOp.reason` is stored as `user_reason` in the parsed JSON (the raw command keeps it too). `ops.reason` stays the machine result or rejection text. Rejection suggestions keep `u=` and `reason=`, including typo suggestions.
- `context_ops_tool.py`, `engine.py`: model-facing syntax and field order (system prompt block kept within its 600-character limit).
- `viewer.py`: `time_text` (server-local timezone with abbreviation; raw epoch kept in `time`), `user_reason`, and `outputs` (fold blocks resolved by `block_files.op_id` and `blocks.kind='fold'`, only for applied FLD, read from the block files, rendered as text). Fixed role/op class whitelists with a neutral fallback; rejected rows get a red border, hatch and a "✗ REJECTED" label; the selected row gets a strong outline. Read-only `mode=ro` access and load/Refresh-only fetching are unchanged.
- `README.md` documents the syntax, the detail pane and the colors.
- Tests: `tests/test_drp_reason.py` (new). The opt-in `tests/test_prt_probly.py` probe is separately gated by `LYNX_BLOCKS_PROBES=1` and does not run during ordinary suite runs.

## Test output
Pure tests, generation `gen-0dca9a7b45014c768cf3ed9e08638bf5` (from `test-environment/active.json`):
```
424 passed, 14 skipped in 23.37s
```
Hermes-env runner (`scripts/run_tests.sh .../tests -q`, temp HERMES_HOME/DB/config):
```
=== Summary: 32 files, 493 tests passed, 0 failed, 15 skipped (100% complete) in 50.1s (12 workers) ===
```
`./context.py`: exit code 0.

## Notes
- The shell had `LYNX_BLOCKS_VIEWER_HOST=0.0.0.0` and `LYNX_BLOCKS_VIEWER_PORT=8790` exported. That made 7 pre-existing `test_viewer.py` default tests fail, so both runs unset them (`env -u`).
- The schema-description and system-prompt length tests forced shorter wording. The system prompt PRT phrase was shortened to "(no undo)".
- Pre-commit hardening fixes the viewer to bind only to loopback, rejects untrusted Host headers, and removes the `viewer.host`/`LYNX_BLOCKS_VIEWER_HOST` override. Foldable checks now ignore protected inner nodes.
- Nothing was committed. Tickets 1150-1180, `fable_review.md`, `~/.hermes` and `/home/mint/hermes_agent` were not touched.

STATUS: DONE
