# Ticket 1023: Block ID rendering that the model does not imitate

Sub-ticket of 1010. Found in the 1018 run: the cheap model writes a bare `[B-xxx]` before every tool call (Hermes logs "Discarding bare
tool-call marker"), and earlier echoed the prefix at the start of replies, although the tool description says not
to. Models copy a pattern they see at the start of every message.

## Tasks
- Try alternatives and measure the echo rate on a short scripted session with the dev Hermes, e.g.:
  - the ID at the end of a message instead of the start, in a form that does not look like reply text;
  - IDs only on tool results, stubs and summaries, not on assistant messages (assistant blocks are reached by
    ranges);
  - a compact block index (ID, kind, size, first line) in the cleanup notice instead of inline prefixes.
- Pick the variant with the lowest echo rate that still lets the model address every block; keep rendering
  deterministic and cache-stable; strip echoed markers on registration as today.

## Acceptance Criteria
- [ ] Echo rate measured for at least two variants, documented with numbers
- [ ] Chosen variant implemented; the model can still address every block it needs (test)
- [ ] All existing tests still pass

## Related Tickets
- Blocks: -
- Blocked by: 1018
- Related: 1010 (parent), 1018 (run where it was found)
