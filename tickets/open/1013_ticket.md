# Ticket 1013: context_ops DSL: parser and validation

Sub-ticket of 1010. Parser and syntax validation for the string argument of the `context_ops` tool. Ticket 1010, "Operations"
(codes `FLD`, `LOD`, `DRP`, `SUM`, fields `c=`, `r=`, `u=`, aliases, ranges, free text).

## Tasks
- Grammar, one op per line: `FLD <ids> <stub>`, `LOD <ids>`, `DRP <id>` / `DRP <id> u=<id>`,
  `SUM [c=<ids>] r=<ids> <focus>`; `<ids>` = IDs, lists and ranges. Long names as aliases, case-insensitive
  codes. Empty lines and surrounding whitespace ignored.
- Output: a list of parsed ops, each with the raw line, or a per-line error. One bad line does not stop the
  others.
- Error messages short and actionable for the model, e.g. `line 2: invalid ID B-7K3X (probable typo)`,
  `line 3: SUM needs r=`.
- Limits: max ops per call, max IDs per op, max stub/focus length (configurable, defaults in the ticket).
- Validation that needs the database (exists, protected, size, tool pairs) is done in 1014; keep this module
  pure.

## Acceptance Criteria
- [ ] Tests for every op with single IDs, lists and ranges, aliases, and at least one rejected line per rule
- [ ] Parser never raises on any input string (fuzz test), only returns errors
- [ ] No import from Hermes

## Related Tickets
- Blocks: 1014
- Blocked by: 1012
- Related: 1010 (parent)
