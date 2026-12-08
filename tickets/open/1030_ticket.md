# Ticket 1030: Small follow-ups after 1011-1026, done by the dev Hermes itself

Small, well-bounded follow-ups from the 1018 run and the reviews. Each sub-ticket is simple enough to be
implemented by the dev Hermes (`gpt-6-luna`, reasoning medium) in the tmux session `hermes`, working on this
repo with the `lynx_blocks` plugin active. That doubles as a live run of the plugin on real work.

| Ticket | Title |
|---|---|
| 1031 | Regression test for echoed IDs after a non-text part (review finding 1) |
| 1032 | Report the size loaded by a LOD op |
| 1033 | Block files directory per database (`<db stem>.blocks/`) |
| 1034 | Script to watch the ops of a session live |
| 1035 | Abstracts and SUM fail with Inkling 2 Small ("the model returned no text") |
| 1036 | Abstracts too long with Inkling 2 Small; some still exhaust 4000 tokens |

## Rules for all sub-tickets

- Read `CONTRIBUTING.md` first (conventions, `@file_purpose`/`@keywords`, test commands).
- Tests must use a temp `LYNX_BLOCKS_DB`, `HERMES_HOME` and `LYNX_BLOCKS_CONFIG` (see `tests/conftest.py`).
- Both suites must stay green (pure and Hermes env, commands in `CONTRIBUTING.md`).
- Never touch `/home/mint/hermes_agent`, `~/.hermes` or `/home/mint/hermes_dev`; work only in this repo.
- Do not commit; fill in `NNNN_ticket_result.md` (summary, changes, testing). The main agent reviews,
  commits and closes.
- Nothing is ever deleted from the DB or the block files (append-only design of 1010).

## Not included (need design decisions or are larger)

- Marking/skipping Hermes review forks (touches Hermes internals).
- DRP of a stub: show and drop selected children.
- Settings YAML fallback vs. requiring PyYAML (needs a decision by the user).
- Second long live run comparing with 1018, A/B measurement (later).

## Related Tickets
- Related: #1010, #1018
