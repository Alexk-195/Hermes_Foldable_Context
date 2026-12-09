# Ticket 1100 Result

Rejected FLD, DRP and SUM ops now end with `; suggestion: <op line>` when a valid replacement exists. The line is
checked with the real rules before it is shown, so sending it as the next op is accepted (tests do exactly that).
Nothing is applied automatically.

## Changes Made
- `hermes_plugin/lynx_blocks/block_id.py`: `decode_unchecked(text)` returns the number behind an ID whose check character
  is wrong (used for suggestions only, never to accept an ID).
- `hermes_plugin/lynx_blocks/ops_parser.py`: `LineError` carries `op`, `expr`, `rest` when the IDs of a FLD/DRP line were bad
  (via `_Reject.ctx`), so the stage that knows the frontier can rebuild the line. No other parser behaviour changed.
- `hermes_plugin/lynx_blocks/tree_ops.py`: all suggestion logic in `_Call` (`near_text`, `whole_pairs`, `suggest`, `hint`,
  `line_error`); `fold`, `drop`, `sum_inputs` append the hint to their rejection; `apply_ops` builds the text of a parse
  error through `call.line_error`; `resolve` names the nearest visible IDs for unknown / not-in-context IDs and range ends.
- `hermes_plugin/lynx_blocks/tests/test_suggestions.py`: 20 new tests.

## Where suggestions are computed and why
In `tree_ops._Call`, not the parser (no context there) and not `report.py` (it only formats stored text). `_Call` holds the
working frontier (including effects of earlier ops of the same call), the protected map and the pair information, and
`apply_ops` already turns a `LineError` into a rejected `OpResult`, so the wrong-check-character case needs no new plumbing
beyond the three extra `LineError` fields. The reason text is stored in the `ops` table and returned by
`context_ops_tool` unchanged, so no change there.

How: items are mapped to frontier positions (wrong-check number visible -> that block, "did you mean"; a range end not on
the frontier is trimmed to the nearest frontier block by number inside the range; a single unknown ID is dropped from the
suggestion). Protected blocks are cut out; each remaining run is made whole tool pairs (widened, or narrowed if widening
touches a protected block). A single item/range yields its largest run, a list keeps all runs. Finally the candidate goes
through `resolve` + `check_removable`; if it would be rejected, no suggestion is shown. Stub/focus is cut to 80 characters
(`...` at the end) in the suggestion. If everything is protected: `nothing in this range can be folded now` (dropped /
summarized for DRP / SUM).

## Example rejection texts (before -> after)
1. Wrong check character, number visible
   - before: `line 1: invalid ID B-20..B-4R (probable typo, wrong check character) - expected B-<id>, lists with ',' and ranges B-a..B-d`
   - after: same, then `; B-20: did you mean B-2W?; suggestion: FLD B-2W..B-4R tidy up`
2. ID not on frontier (range end)
   - before: `... invalid ID B-2W..B-1G0 (probable typo, wrong check character) - expected ...`
   - after: `...; B-1G0: no block B-1GY (nearest visible IDs: B-8G before); suggestion: FLD B-2W..B-8G tidy up`
   - unknown / folded IDs from `resolve` now read e.g. `B-x: unknown ID (nearest visible IDs: B-a before, B-b after)`; a single unknown ID gets no suggestion.
3. Protected blocks
   - before: `B-7J, B-8G: protected as the current or one of the last 2 real user messages; fold it later`
   - after: same `; suggestion: FLD B-3T..B-6M tidy up`
4. Split tool pair
   - before: `B-AC: tool call and result must be handled together, B-C8 missing in FLD`
   - after: same `; suggestion: FLD B-8G..B-C8 tidy up`

## Testing
`scripts/run_tests.sh` on the whole plugin test directory: 25 files, 414 passed, 0 failed, 11 skipped. New tests cover
cases 1-4, a round trip (suggestion sent as the next op is applied, also with `protected` and `complete_pairs`), long stub
shortening, SUM and DRP, and no suggestion for a single unknown ID, a non-visible typo, garbage IDs and when only a protected
part of a pair remains. The live dev DB was not opened.

## Notes
- Suggestions exist for FLD, DRP, SUM `r=`. Not for LOD (it loads any existing block, no frontier rule) and not for a bad ID
  in `SUM r=`/`c=` at parse stage (parser errors on `r=`/`c=`/`u=` fields get no suggestion).
- A list `FLD a, b stub` keeps every valid run in one op (one stub covers them, as the original did); a single range gives only its largest run, so the part on the other side of a protected block is not offered.
- Where a single item of a list is unrecoverable it is silently left out of the suggestion; the notes name it.
- In `sum_inputs` the `check_removable` call moved before the `c=` checks (needed to wrap it with the hint); only the order of two rejection reasons in a doubly-invalid SUM can differ. Tests pass.
- Widening a split pair is preferred over narrowing; this adds blocks the model did not name (it is only a suggestion).
