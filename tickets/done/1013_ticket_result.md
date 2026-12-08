# Ticket 1013 Result

Parser and syntax validation for the `context_ops` DSL (`FLD`, `LOD`, `DRP`, `SUM`) written as pure Python.
`parse_ops` returns one result per non-empty line, either a parsed op or a line error, and never raises.
It does no database checks (1014).

## Changes Made
- `hermes_plugin/lynx_blocks/ops_parser.py` (new). API:
  - `parse_ops(text, limits=OpsLimits()) -> list[FoldOp | LoadOp | DropOp | SumOp | LineError]`
  - `format_errors(results) -> str`: the `LineError` messages joined by newlines, empty string if none.
  - `OpsLimits(max_ops=50, max_ids=200, max_text=500)`: frozen dataclass, `DEFAULT_LIMITS`.
  - Op dataclasses, all with `line_no`, `raw` and canonical `code`:
    - `FoldOp(ids, text)`
    - `LoadOp(ids)`
    - `DropOp(ids, u)`, `u` is an int or None
    - `SumOp(r, c, text)`, `c` is `[]` if absent
  - `LineError(line_no, raw, message)`, message `line N: ...`.
  - IDs are int lists (block numbers) from `block_id.parse_id_list`. `block_id.py` is unchanged.
  - The import is `from . import block_id` with a fallback to `import block_id`. There are no Hermes imports.
- `hermes_plugin/lynx_blocks/tests/test_ops_parser.py` (new), 49 test cases, 73 tests including the existing ones.
- `tickets/open/1013_ticket.md`: acceptance criteria ticked.

## Testing
`cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
gives `73 passed in 2.97s`.

Covered:
- every op with single IDs, lists and ranges, and with aliases and any case
- forgiving formatting
- about 35 rejected lines, at least one per rule
- limits (custom and defaults), non-string input, and an unexpandable huge range
- fuzz: 20000 random strings plus 5000 mutated valid lines with a fixed seed, so the parser never raises

## Notes
Grammar (one op per line, `<ids>` as in `block_id.parse_id_list`):
```
FLD <ids> <stub>
LOD <ids>
DRP <ids> [u=<id>]
SUM [c=<ids>] r=<ids> [<focus>]
```
Aliases: `FOLD LOAD DROP SUMMARIZE`. Codes and field names are case-insensitive.

Syntax decisions:
1. Lines are split with `splitlines()`, and `line_no` is 1-based over all lines, blank ones included. Blank lines, surrounding whitespace and lines starting with three backticks (code fences) are ignored.
2. Field names are `c`, `r`, `u`, plus the long forms `context`, `replace`, `user`.
   - Whitespace around `=` is allowed (`r = B-1Y`).
   - A field value is one ID expression.
3. Inside an ID expression, blanks after `,` and around `..` are tolerated (`B-a, B-b`, `B-a .. B-d`). Blanks inside a single ID are not. IDs follow the codec (prefix `B-` required, lower case and lookalikes accepted). Duplicates collapse and the written order is kept.
4. `FLD` needs at least one ID and a non-empty stub. A single-block fold is allowed.
5. `SUM` needs `r=`. `c=` is optional and the focus is optional (may be empty). Fields come first and may be in any order.
6. `LOD` and `DRP` allow no text after the IDs (error `unexpected text`).
7. `DRP` accepts a list or range of IDs (more lenient than the ticket's single `<id>`). `u=` takes exactly one ID.
8. A field the op does not take is an error (for example `LOD ... u=`, `FLD r=`, `SUM u=`).
9. A duplicate field is an error.
10. An unknown single-letter `x=` at field position is an error. A longer `word=` there is taken as free text.
11. Fields are recognised only directly after the code (`SUM`) or after the IDs (`DRP`). Later `x=` in text is just text.
12. `c=` and `r=` of one `SUM` must not share a block (error `overlap`). This check needs no database.
13. Limits (defaults documented in the module docstring):
    - `max_ids` applies per ID field or list. It is passed to `parse_id_list`, so huge ranges are never expanded.
    - `max_text` applies to the stub and the focus. Over-long text is rejected, not cut.
    - `max_ops` counts non-empty lines. Only the first `max_ops` are parsed. One `too many ops, limit N per call` error then stands for the rest, and parsing stops.
14. Non-string input gives a single `LineError` with `line_no` 0. A defensive catch-all turns an unexpected internal exception into a line error.
15. Error messages are short and start with `line N:`. Examples:
    - `line 2: invalid ID B-7K3X (probable typo, wrong check character) - expected B-<id>, lists with ',' and ranges B-a..B-d`
    - `line 3: SUM needs r= (usage: SUM [c=<ids>] r=<ids> [focus])`
    - `line 4: unknown op XYZ (use FLD, LOD, DRP or SUM)`

## Follow-up found in review (main agent)
- Ranges `B-a..B-d` are expanded by number here. With machine-wide IDs (1010 "Block ID creation") other
  sessions' blocks lie between a and d, so a range must be resolved in frontier order by the database layer.
  Handed to 1014: the parser keeps ranges as (start, end) endpoints; 1014 resolves them against the frontier
  and applies the ID limit after resolution.
