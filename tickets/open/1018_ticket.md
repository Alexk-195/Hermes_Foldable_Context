# Ticket 1018: End-to-end test in tmux session hermes and measurement log

Sub-ticket of 1010. Run the plugin in a real dev Hermes session and observe it. Ticket 1010: "Measurement"; rules for the tmux
session in `CONTRIBUTING.md`.

## Tasks
- Start the dev Hermes in tmux session `hermes` (command from 1011), with a cheap model.
- Run a long session (several hours of work or a scripted task with many file reads) until the cleanup notice
  fires several times; drive it with `tmux send-keys`, read it with `tmux capture-pane`.
- Measurement report from the database: fill level over time, ops per cleanup (applied/rejected and reasons),
  cache read/write per call, position of the first changed block, depth and size of the knowledge tree.
- A small script `hermes_plugin/lynx_blocks/report.py` that prints this report and the tree of one session.
- Collect observed model mistakes (wrong IDs, over-folding, reload loops) for the next round.

## Acceptance Criteria
- [x] One documented long session in the result file, with the report output
- [x] The tree of that session can be printed and every stub walked down to its originals
- [x] List of observed problems and proposed follow-up tickets

## Related Tickets
- Blocks: -
- Blocked by: 1016, 1017
- Related: 1010 (parent)
