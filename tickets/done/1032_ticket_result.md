# Ticket 1032 Result

[Summary]
An applied LOD now states how much it loaded, both in the tool-result line the model reads and in the `ops` row. The
report lists the size per LOD op. No schema change; `loaded_chars` rides in the existing `parsed` JSON of the op.

Example line (whole-block load): `line 3 LOD applied (new block B-yyy): loaded 25802 characters (~6450 tokens)`
Partial (line range) load: `line 2 LOD applied (new block B-yyy): loaded B-x:3-5 48 characters (~12 tokens)`

## Changes Made

- `tree_ops.py`
  - `OpResult` gained `loaded_chars` (dict: `blocks` per source block in characters, `total` in characters of the
    delivered text, `segments` with `block`/`first`/`last`/`chars`/`whole`) and `loaded_text` (short phrase).
  - `_loaded_info()` builds both from the rendered parts; token estimate reuses the plugin's `chars // chars_per_token`
    (default 4, same as `fill_line`), threaded into `apply_ops(..., chars_per_token=4)` and `_Call`.
  - `load()` sets `last_loaded` on success only; a rejected LOD carries no size (no `loaded_chars` in `ops.parsed`,
    no size in the line).
  - `apply_ops` stores `loaded_chars` into the `parsed` JSON of applied LOD ops and onto the `OpResult`.
  - `format_results` appends `loaded_text` (and reason) after `applied`.
- `context_ops_tool.py` (`run_context_ops`): the per-op line of an applied LOD shows `(new block B-yyy): loaded N
  characters (~M tokens)` (partial LOD: `B-x:f-l N characters (~M tokens)`); passes the configured
  `chars_per_token` through.
- `report.py`: new `loaded_note(op)`; the ops listing appends `  loaded N characters` for applied LOD ops whose
  `parsed` carries the size, with `B-x:f-l N characters` annotations for partial segments. Added `import json`.
- `tests/test_tree_ops.py`: new ticket-1032 section — full LOD (total == len(content), per-block sizes, `ops.parsed`
  round-trip, format_results), partial LOD (range + size in line and parsed), several IDs in one LOD (total and each
  source block), rejected LOD (no size anywhere).
- `tests/test_report.py`: the small session now includes an applied LOD; asserts the report shows
  `loaded N characters` and updated applied count.

## Testing

- Pure suite: `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
  -> 312 passed, 8 skipped.
- Hermes suite: `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
  -> `=== Summary: 23 files, 381 tests passed, 0 failed (100% complete) in 44.9s (12 workers) ===`, exit 0.

## Notes

- `total` is the length of the delivered LOD text (`len(content)`, i.e. including the `\n\n` separators between
  segments); the per-block figures are the lengths of the individual rendered parts.
- Rejected LODs are unchanged: no size in the line, no `loaded_chars` key in `ops.parsed`.
- Not committed, per ticket rules.

