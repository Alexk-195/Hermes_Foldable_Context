# Ticket 1170 result: /blocks statistics and manual cleanup request

## Summary
`/blocks` (no subcommand) reports statistics of the calling session; `/blocks cleanup` injects one one-shot user-role cleanup request.
`dashboard_on` / `dashboard_off` are unchanged. Ticket 1180 not touched; nothing committed.

## Changes
- `hermes_plugin/lynx_blocks/viewer.py`: `session_stats` / `stats_text` (read-only `mode=ro`, counts and metadata only: frontier count,
  blocks by kind, latest block_state counts, cumulative FLD reduction = sum of positive `fill_before - fill_after` of applied `FLD` ops,
  chars / 1024 = KiB, dashboard URL or "stopped", concise "no data" without DB/session); `cleanup_command` / `cleanup_text`
  (notice wording via `notices.build_notice` level 1 on a read-only Store view, forced regardless of threshold; generic text when
  usage/window data is missing; writes nothing); `make_blocks_command(ctx)` binds the plugin ctx; handler takes `session_id` / `session_key`.
- Cleanup fails closed: no `inject_message`, `ctx._gateway_injection_allowed()` not exactly True, or missing session_id/session_key
  => nothing sent. The permission is never changed. Success is reported only if `ctx.inject_message(text, "user", session_key=...)` returns True.
- `__init__.py`: registers `/blocks` with `viewer.make_blocks_command(ctx)`.
- `README.md`: new "`/blocks` command" section (stats, KiB statistic, cleanup, permission, dashboard status).
- Tests: new `tests/test_blocks_command.py` (12 tests); `test_viewer.py` one assertion adjusted (bare `/blocks` now shows statistics, not usage).
- Untouched: `fable_review.md`, `tickets/open/1180_ticket.md`, `~/.hermes`, `/home/mint/hermes_agent`; Hermes not started.

## Testing (order: pure, Hermes env, context.py)
1. Pure: `<hermes_dev test venv>/bin/python -m pytest -q` in /home/mint/lynx_agent -> `374 passed, 24 skipped in 21.58s`
2. Hermes env: `cd /home/mint/hermes_dev && HERMES_HOME=$T LYNX_BLOCKS_DB=$T/db.db LYNX_BLOCKS_CONFIG=$T/c.yaml scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
   -> `=== Summary: 29 files, 454 tests passed, 0 failed, 13 skipped (100% complete) in 46.5s (12 workers) ===`
3. `./context.py` -> exit code 0

Note: PyYAML is absent from both test environments, so YAML-file tests stay skipped. The permission check relies on the host's
`PluginContext._gateway_injection_allowed()` (private API); the host additionally enforces it inside `inject_message`.

STATUS: DONE
