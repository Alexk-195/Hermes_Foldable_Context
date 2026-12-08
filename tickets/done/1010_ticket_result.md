# Ticket 1010 Result

The Hermes Agent plugin `lynx_blocks` is built (`hermes_plugin/lynx_blocks/`): a ContextEngine whose
context is the frontier of a persistent, append-only tree of knowledge blocks, edited by the model through
the tool `context_ops` (`FLD`, `LOD`, `DRP`, `SUM`). All sub-tickets 1011-1026 are done.

## Changes Made
- 1011 skeleton and dev setup; 1012 block ID codec; 1013 ops DSL parser; 1014 tree DB and op semantics;
  1015 rendering, tool, protection, usage log; 1016 compaction ladder and durable commit; 1017 fill notices
  and SUM; 1018 end-to-end run with measurement; 1019 config file; 1020 LOD without per-call limit, partial
  LOD; 1021 rejection messages for protected blocks; 1022 emergency brake inside tool loops; 1023
  `id_style: tools_only`; 1024 emergency folds as summaries, headlines; 1025 LLM abstracts for large
  leaves; 1026 DRP always allowed.
- Block content in read-only files `blocks/<B-ID>.md`, SQLite holds IDs, edges, frontier versions, ops,
  usage, commits and notices; nothing is ever deleted.

## Testing
Pure suite 305 passed / 8 skipped; Hermes-env suite 374 passed. Live run in the tmux session `hermes`
(1018, report in `tickets/done/1018_ticket_result.md`).

## Notes
Acceptance criteria are covered by the sub-tickets' tests. Not yet verified live: the changes of
1020-1025 with a real model over a long session. Follow-ups: 1030 (1031-1034), 1040 (1041-1042); later a
second long run and the A/B measurement.
