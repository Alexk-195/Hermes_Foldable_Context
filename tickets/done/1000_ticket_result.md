# Ticket 1000 Result

The idea (the model edits its own context with short coded operations, backed by a persistent, traceable
tree of knowledge blocks) was explored, designed and built as the Hermes Agent plugin `lynx_blocks`
(ticket 1010, sub-tickets 1011-1026). Closed by decision of the user on 2026-12-08.

## Changes Made
- Survey of open-source harnesses (1001), Hermes compaction internals and how to wrap them (1002),
  OpenCode compaction (1003); critical review of the idea in `1000_ticket_review.md`.
- Design: the hint format became one tool `context_ops` with three-letter ops `FLD LOD DRP SUM`, one op per
  line, executed immediately. Encodings compared during design: inline markers in the answer text (rejected:
  parse-unsafe, the model echoes them) vs. a tool call with a line DSL (chosen: validated, rejected ops get
  exact messages). Block IDs `B-` + Crockford Base32 + Luhn mod 32 (typo-safe, machine-wide).
- Prototype: the full plugin (1010) with tests for applied and rejected ops (`tests/test_tree_ops.py`,
  `tests/test_ops_parser.py` and others).

## Testing
Pure suite 305 passed / 8 skipped, Hermes-env suite 374 passed (state of 1025). Live run in 1018.

## Notes
Decision: **continue** with `lynx_blocks`. Next steps are tracked in 1030 (small follow-ups, done by the dev
Hermes), 1040 (cheap model Inkling 2 Small with flex) and later a second long live run and the A/B
comparison with and without the plugin.
