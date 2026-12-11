# Ticket 1160 result: Optional context dashboard and dashboard_on/off commands

## Summary
Added an optional read-only, loopback-only (127.0.0.1) browser dashboard for lynx_blocks, standard library only.
Two scrollable lists (current frontier blocks, 20 newest non-REG ops), session selector, Refresh button, full-width detail pane.
`/blocks dashboard_on` / `dashboard_off` start/stop it (idempotent, bind failures reported, config file never rewritten).
`viewer.enabled` starts it at `register(ctx)`; the controller is a process-wide singleton, so the two register paths yield one listener.

## Changes
- New `hermes_plugin/lynx_blocks/viewer.py`: read-only data access (SQLite `mode=ro`, `PRAGMA query_only`, never `Store`), HTTP server, controller, `/blocks` handler.
- `__init__.py`: registers `/blocks` via `ctx.register_command` and calls `start_if_enabled()` (failures are logged, never break the engine).
- `settings.py`: `viewer.enabled` (default false, env `LYNX_BLOCKS_VIEWER_ENABLED`), `viewer.port` (default 8765, 1-65535, env `LYNX_BLOCKS_VIEWER_PORT`).
- Docs: `CONTRIBUTING.md`, `config.example.yaml`, `hermes_plugin/lynx_blocks/README.md` (Dashboard section).
- New `tests/test_viewer.py` (settings, lifecycle, singleton over two register calls, port conflict, routes, ordering/limit, session selection, full detail data, read-only snapshot comparison, no polling/push).
- Tickets 1150 and 1170 and `fable_review.md` untouched; nothing committed.

## Testing
1. Hermes runner (documented order, fresh HERMES_HOME/LYNX_BLOCKS_DB/LYNX_BLOCKS_CONFIG temp paths):
   `cd /home/mint/hermes_dev && HERMES_HOME=$T LYNX_BLOCKS_DB=$T/db.db LYNX_BLOCKS_CONFIG=$T/c.yaml scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
   `=== Summary: 28 files, 442 tests passed, 0 failed, 13 skipped (100% complete) in 48.3s (12 workers) ===`
   (test_viewer.py: 15 passed under this runner.)
2. Repo pure-logic suite: `cd /home/mint/lynx_agent && <hermes_dev test venv>/bin/python -m pytest -q`
   `363 passed, 23 skipped in 20.78s`
3. `./context.py` exit code 0.

Notes: PyYAML is absent from both test environments, so YAML-file tests (including the new file-based viewer settings tests and the
example-file load test) are skipped there; env-based settings tests run. The register-path tests need Hermes' `agent` package and run
only under `scripts/run_tests.sh` (skipped in the plain venv). The YAML example file could not be machine-checked because no PyYAML is available in this environment; the viewer block was added by hand in the file's existing style.

STATUS: DONE
