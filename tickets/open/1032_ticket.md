# Ticket 1032: Report the size loaded by a LOD op

Sub-ticket of 1030. From the 1018 report: after `LOD` neither the model nor the operator sees how much was
loaded. The `ops` row only has `fill_before`/`fill_after`, and the tool result line does not state the size.

## Tasks
- In `tree_ops.py`, the result line of an applied `LOD` states the loaded size, e.g.
  `LOD B-xxx: loaded 25 802 characters (~6 400 tokens) as B-yyy`. Use the existing token estimate of the
  plugin (search for how `fill`/`room_chars` estimate tokens) instead of a new formula. Keep it short: the line
  is read by a cheap model on every LOD.
- Partial LOD (line range) states the range and its size.
- Store the loaded characters in the `ops` row: add them to the `parsed` JSON (key `loaded_chars`, per source
  block and total). No schema change.
- `report.py` shows the loaded size for LOD ops where it lists ops.
- Tests for full LOD, partial LOD, several IDs in one LOD, and a rejected LOD (no size).

## Acceptance Criteria
- [ ] Result line and `ops.parsed` carry the loaded size
- [ ] Report shows it
- [ ] Tests green in both suites
