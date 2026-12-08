# Ticket 1034 Result

[Summary]
New script scripts/watch_ops.py: a live, read-only view of the context ops of one lynx_blocks session,
replacing the hand-rolled `watch -n 2 "sqlite3 ..."` command. Shows the newest non-REG ops (newest first)
with op_id, local time, author, code, result, raw (cut to 80 chars), reason (cut to 60 chars) and
fill_before -> fill_after. Clears the screen between refreshes, exits cleanly on Ctrl-C.

## Changes Made
- scripts/watch_ops.py (new, stdlib only):
  - `--db` (default: LYNX_BLOCKS_DB or the plugin default, reused via `from settings import DEFAULT_DB`
    with the plugin dir on sys.path; falls back to the documented literal if the import fails),
  - `--session` (default: latest session = most recent activity in ops/blocks/usage),
    `-n` rows (default 20), `--interval` seconds (default 2), `--once` (print once and exit, used by tests),
  - columns: op_id, local time, author, code, result, raw (80), reason (60), fill_before -> fill_after;
    REG rows skipped; newest first;
    DB opened read-only with `file:...?mode=ro` URI; screen cleared between refreshes; Ctrl-C exits 0.
  - `@file_purpose`/`@keywords` header.
- hermes_plugin/lynx_blocks/tests/test_watch_ops.py (new): seeds a temp store (FLD, LOD, one rejected op),
  runs the script with `--once` via subprocess; asserts REG rows are skipped, newest-first order, `-n` limit,
  `--session no-such-session` prints `(no ops)`.
- CONTRIBUTING.md: the script is mentioned right after the echo_rate.py line, where the plugin test setup is described.

## Testing
- Pure-logic suite: `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
  -> 318 passed, 8 skipped in 17.86s
- Hermes-env suite: `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent -q`
  -> Summary: 24 files, 387 tests passed, 0 failed (100% complete) in 51.1s (12 workers);
     test_watch_ops.py: 2 passed

## Notes
- Not committed (main agent reviews, commits, closes).
- A manual `--once` demo against a scratch DB via `python -c` was blocked by the approval guard (no consent within the timeout); it was not retried or rerouted — the `--once` path is covered by test_watch_ops.py instead.
- The LSP/ty diagnostic "Cannot resolve imported module `settings`" in scripts/watch_ops.py is expected:
  the import resolves through a sys.path insert at runtime (same pattern as report.py in the plugin).

