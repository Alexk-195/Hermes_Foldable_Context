# Ticket 1100: Rejected ops suggest a valid replacement

## Problem

Live run, session `local-83eee3b2…` (dev DB `~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`, ops 503-520).
After the automatic cleanup notice Inkling 2 Small sent 9 ops. 4 were rejected:

| op | rejection |
|---|---|
| 506 | `FLD B-1PYJ..B-1Q15 …`: invalid ID B-1PYJ (probable typo, wrong check character) |
| 508 | `FLD B-1R00..B-1TDA …`: invalid ID B-1R00 (wrong check character; looks invented) |
| 510 | `FLD B-1T9J..B-1TDA …`: B-1TBE protected as one of the last 2 real user messages |
| 511 | `FLD B-1TBE..B-1TDA …`: same |

The model did not retry on its own. Only after the user pointed it out did it send corrected ops (516-520),
all of them applied.

The rejections were right, but the reasons do not say what *would* work. The model has to re-read its context
to find valid IDs, and a small model gives up.

## Goal

Every rejection caused by an ID or a protection names one concrete replacement that would be accepted, as a
ready-to-copy op line, so that the model can retry in its next call without help.

The suggestion is only text. Never apply it automatically: FLD and SUM are written by the model, and a changed
range changes what the stub covers.

## Cases

1. **Wrong check character, number visible:**
   - The ID's number part decodes, but the check character is wrong, and a visible block (on the current
     frontier) has that number.
   - Suggest that block's correct ID: "did you mean B-xxxx?".
2. **ID not on the frontier** (wrong check character with no such block, an unknown number, or a folded or
   dropped block):
   - Name the nearest visible IDs before and after it, by number or by position in the rendered context.
   - For a range end, suggest the range trimmed to existing frontier blocks.
3. **Range contains protected blocks** (the last real user messages, the last tool pairs, the context_ops call
   in progress):
   - Suggest the largest sub-range(s) before or after the protected blocks, with the same stub.
   - Example: `FLD B-1T9J..B-1TB9 <stub>`, which ends right before the protected B-1TBE.
   - If no unprotected part is left, say so: "nothing in this range can be folded now".
4. **Tool call and result split** (the existing pair rule): suggest the range widened or narrowed to whole
   pairs.

Format, in the existing error line: `…; suggestion: FLD B-a..B-b <same stub, shortened to 80 chars if longer>`.
Keep it to one suggestion per rejected line.

## Where

- Read first: the parser `hermes_plugin/lynx_blocks/ops_parser.py` (it has no context, so ID suggestions
  must happen where the frontier is known), `block_id.py` (encode/decode, check character), `tree_ops.py`
  (`apply_ops`, range resolution, validation), `message_blocks.py` (`protected_blocks`, around line 370-410)
  and `report.py` (result text).
- A parse error from a wrong check character currently stops at the parser. It needs the frontier at the
  point where the result text is built. Choose the cleanest place, and explain the choice in the result.

## Tests

- Unit tests for cases 1-4, including:
  - a suggestion that is itself accepted when sent as the next op (round trip);
  - no suggestion when nothing valid exists.
- `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests`
  must stay green.

## Constraints

- Plugin only, no Hermes changes. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Never write to the live dev DB: open it read-only (`file:...?mode=ro`) when you look at the ops above.
