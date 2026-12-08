# Ticket 1030 Result

All sub-tickets were implemented by the dev Hermes itself: 1031 on gpt-6-luna, 1032-1036 on Inkling 2 Small
(Prime Intellect flex). The main agent reviewed, tested, committed and closed each one.

## Changes Made
- 1031 regression tests for echoed IDs after non-text parts
- 1032 LOD reports the loaded size
- 1033 block files directory per database, copy-only migration (verified live: 490 files copied)
- 1034 `scripts/watch_ops.py`
- 1035 abstract/SUM budgets fit reasoning models (found live: 62 of 64 abstract calls returned no text)
- 1036 abstracts within `abstract.max_chars`, doubled budget after no-text failures

## Testing
Pure suite 327 passed / 8 skipped; Hermes-env suite 396 passed.

## Notes
Use of `context_ops` by Inkling in 1032: one cleanup notice in the tool loop at 85 343 tokens (line 85 196), answered
with one call of 8 FLD, all applied, 87k -> 64k tokens, precise focus texts, no LOD needed afterwards. Input cost of
1032-1034 about 0.14 $ for about 8M prompt tokens (96 % cache reads).
