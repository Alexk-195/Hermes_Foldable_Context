# Ticket 1130 Result

The Hermes status bar context % now comes from the lynx_blocks engine's rendered request instead of the raw message list.
Hermes got an optional `ContextEngine.display_usage(messages)` hook; the plugin implements it.

## Changes Made
- Hermes (`/home/mint/hermes_dev`, branch `lynx-blocks`, local commit `6eaefca728`, not pushed):
  - `agent/context_engine.py`: `ContextEngine.display_usage(messages) -> tuple[int, str] | None`, default `None`.
  - `agent/context_breakdown.py`: `compute_session_context_breakdown` asks the engine first (`_engine_display_usage`);
    `None`, a malformed value or any exception falls back to the old anchor / measured / estimate logic. The window cap is kept.
  - `tests/agent/test_context_breakdown.py`: 4 new tests (default None, engine value replaces anchor, window cap, None/error/garbage fallback).
- Plugin (`/home/mint/lynx_agent`, uncommitted):
  - `hermes_plugin/lynx_blocks/engine.py`: `LynxBlocksEngine.display_usage`.
    value = `prompt_tokens` of the last main usage row, minus its request-only notice, plus
    (frontier chars now - frontier chars as of that row's op_id) / chars_per_token, plus an estimate
    (`leaf_text` + 9 chars for the `[B-x] ` tag, / chars_per_token) of the rows in `messages` that are not registered yet.
    Source label `provider_usage_plus_estimate` (shown as an estimate by `context_estimated`). Returns None without a
    session or a usage row; never raises.
  - `hermes_plugin/lynx_blocks/tests/test_display_usage.py`: 6 new tests.

## Testing
- Hermes: `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) scripts/run_tests.sh tests/agent/test_context_breakdown.py tests/agent/test_context_engine.py tests/agent/test_context_engine_select_context.py tests/agent/test_context_engine_host_contract.py tests/gateway/test_tui_session_reads.py -q`: 33 passed, 0 failed.
- Plugin: `cd /home/mint/lynx_agent && PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`: 453 passed, 11 skipped.

## Notes
- The Hermes pre-commit hook needs ruff 0.15.22 on PATH; it was supplied from the dev test venv
  (`PATH=<venv>/bin:$PATH git commit`), the hook ran and passed (no `--no-verify`).
- Temp HERMES_HOME dirs under /tmp/tmp.* were created by the test runs (each provisions its own environment).
