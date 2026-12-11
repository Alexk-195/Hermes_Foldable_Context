# Ticket 1220: DRP takes `<ids> <text>` like FLD; remove `u=`

## Goal

Make `DRP` look exactly like `FLD`: `DRP <ids> <text>`, a list or range of block IDs followed by free text. Remove the `u=<id>` field. All ops then share one line shape, `CODE <ids> [fields] [<text>]`.

## Findings

The live database shows the cause. The model writes `DRP <ids> <explanation>` because `FLD <ids> <stub>` takes free text. The parser rejected that text, producing `ERR` rows such as op 1523-1528 and 1725-1727: `unexpected text 'Old Hermes hook research.' after the IDs (usage: DRP <ids> [u=<id>] [reason=<text>])`. Each is a wasted round trip. `u=` (who asked, recorded as an `authorised_by` edge) has no other effect on the drop and adds a second field the model must get right (rejections: "u= is not a real user message", "u= is itself dropped by this op").

## Interface

- New DRP syntax: `DRP <ids> [<text>]`. `<ids>` are IDs, lists and ranges as for FLD. `<text>` is the rest of the line and is stored as the reason (metadata only, like today's `reason=`). Text is optional (see open questions); when present it follows the same length rule as other free text (`target_text` 500 aimed, `max_text` 1500 hard limit).
- Remove `u=` from DRP: grammar, `DropOp.u`, validation (`u= is not a real user message` etc.), the `authorised_by` edge written by new drops, the model-facing descriptions and the `u=` suggestion text. A line that still carries `u=` (a habit from the old prompt) is rejected with one actionable message: `DRP no longer takes u=; write DRP <ids> <text>`. The legacy form `reason=<text>` stays accepted as an alias of the bare text.
- Same shape for the other ops: `LOD <ids> [r=<ids>] [<text>]` and `PRT <ids> [<text>]` accept an optional trailing note (kept in `ops.raw` only). `FLD <ids> <text>` is unchanged (text required). `SRC` keeps `[fields] <query>`.
- A block ID in the text position (a missing comma, `DRP B-a B-b`) is rejected instead of being swallowed as text; this includes mistyped IDs (anything shaped `B-XXXX`). Ordinary words such as `B-tree` stay text.
- `ops_parser._USAGE`, `context_ops_tool.py` (tool description, must stay under its length test), `engine.py` (system prompt block), `notices.py` (`SYNTAX_REMINDER`) and `tree_ops.py` (rejection suggestions: `DRP <ids> <text>`) all show the new syntax and nothing mentions `u=` for DRP any more.

## Rules

- Old data stays valid. Old `ops.raw`/`parsed` rows with `u` or `authorised_by` edges still render in the dashboard and `report.py`; do not migrate or delete rows (the ops/edges tables are append-only).
- Dropped blocks stay loadable by ID and findable with SRC exactly as today. The special readability rule for blocks dropped with `u=` (`tree_ops.py` "A block dropped with `u=` is readable too") must keep working for legacy blocks; decide in the ticket whether it now applies to every dropped block (it should not widen what SRC returns without a test).
- The viewer keeps showing the user reason separately from the machine result (ticket 1190). Legacy rows with `u` still show it.
- Reason text never changes whether a DRP is accepted; rejections keep the machine reason and a suggestion line that preserves the text.

## Also update

- `ops_parser.py`, `tree_ops.py`, `context_ops_tool.py`, `engine.py`, `notices.py`, `viewer.py` (only if it still offers `u`), `README.md` (grammar, DRP section, dashboard section), `docs/paper/lynx_blocks.tex` if it quotes the DRP syntax.
- Tests: `tests/test_ops_parser.py`, `test_drp_reason.py`, `test_protect.py`, `test_tree_ops.py`, `test_context_ops_tool.py` (schema length), `tests/test_uniform_syntax.py`.

## Tests

- `DRP <ids> <text>` parses with the text as reason; `DRP <ids>` still parses; `DRP <ids> reason=<text>` gives the same result; ranges and lists as for FLD.
- `DRP <ids> u=B-x ...` is rejected with the single `no longer takes u=` message; no `authorised_by` edge is written by any new DRP.
- `LOD`/`PRT` accept trailing text; a block ID in the text position is rejected for DRP, LOD and PRT (valid and mistyped IDs), `B-tree` words are text.
- Rejection suggestions for DRP keep the text bare (no `reason=`, no `u=`).
- Legacy rows with `u`/`authorised_by` and `reason=` still render in the dashboard and in `report.py`; a legacy `u=`-dropped block is still readable and loadable.
- Regression on the real failures: the raw lines of ops 1523-1528 and 1725-1727 from the live database (copy only the `raw` strings into the test) are accepted as DRP with a reason, or rejected only for their block state, never for "unexpected text".
- Full plugin suite stays green with `LYNX_BLOCKS_VIEWER_HOST`/`PORT` exported (conftest clears them); `./context.py` exits 0.

## Open questions

- Should the text be required for DRP like for FLD? Optional avoids a new rejection class; required forces an explanation. The ticket starts with optional.
- `u=`: reject with a message (as specified) or accept and ignore silently? Silent acceptance saves a round trip but hides that the field is gone.

## Status at creation

Part of this is already in the working tree, uncommitted, written while analysing the errors: bare text after the IDs for DRP (as reason), LOD and PRT, the ID-in-text guard, updated usage strings and model-facing texts, `tests/test_uniform_syntax.py`, and adjusted old tests (442 passed, 14 skipped). `u=` is still accepted there. This ticket finishes the job (removing `u=`) and reviews that work.

## Constraints

- Plugin only. Do not commit; the reviewer does. Never touch `~/.hermes` or `/home/mint/hermes_agent`.
