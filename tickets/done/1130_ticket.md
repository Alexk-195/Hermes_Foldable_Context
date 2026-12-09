# Ticket 1130: Status bar context % from the engine's rendered request

With lynx_blocks active, the Hermes status bar context % drifts upward during long
turns and sticks at 100 %, although the real request is far smaller (e.g. ~48 % after a
FLD).

Cause (`/home/mint/hermes_dev/agent/context_breakdown.py`, ~line 193-210): the value is
the provider usage of the turn's *first* response (`_turn_base_usage_anchor`) plus an
estimate of everything appended to the *raw* message list since (`anchored_reading`),
capped at the window. With a context engine the raw list keeps folded/dropped content
that is never sent, and a mid-turn FLD/DRP is invisible until the next turn.

The compression trigger and the lynx_blocks notices already use real usage; this is a
display-only fix.

## Design

1. Hermes (`/home/mint/hermes_dev`, branch `lynx-blocks`): add an optional
   `ContextEngine.display_usage(messages) -> tuple[int, str] | None` in
   `agent/context_engine.py`, default `None`. In `context_breakdown.py` ask the active
   engine first. If it returns a value, use it as `(context_used, source)`. Otherwise
   keep the current logic unchanged. Engine errors must never break the status bar:
   catch them and fall back.
2. Plugin (`hermes_plugin/lynx_blocks/engine.py`): implement `display_usage`. Return
   the provider prompt tokens of the *last* response, plus an estimate of only the
   messages added since then, as they would be rendered. Right after a FLD/DRP/SUM the
   value reflects the smaller rendered request. Use the engine's existing rendering and
   token estimate. Return `None` when nothing is known yet (no response so far).
   Pick a source label that the existing code treats sensibly as an estimate (see
   `context_estimated`).

## Acceptance Criteria
- [ ] Hook in `ContextEngine` with default `None`; no behaviour change without an engine
      or when it returns `None` (existing Hermes tests stay green).
- [ ] `context_breakdown` uses the engine value; exceptions fall back to the old path.
- [ ] lynx_blocks: the value drops right after a fold or drop within the same turn, and it
      counts new raw messages only as rendered.
- [ ] Tests in both repos: a Hermes unit test for the hook/fallback, and plugin tests for
      `display_usage`. All plugin tests pass.
- [ ] Hermes change committed locally on `lynx-blocks` (never pushed: origin is
      upstream). Plugin change is not committed; the reviewer commits.

## Notes
- Never touch `/home/mint/hermes_agent` or `~/.hermes`; only `/home/mint/hermes_dev`
  with `HERMES_HOME` set to a temp dir for tests.
- Plugin tests: `cd /home/mint/lynx_agent && PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
- Hermes tests: `cd /home/mint/hermes_dev && HERMES_HOME=<tmp> scripts/run_tests.sh <paths>`
  (see CONTRIBUTING.md).

## Related Tickets
- Related: #1080 (engine tools / system prompt hooks in hermes_dev)
