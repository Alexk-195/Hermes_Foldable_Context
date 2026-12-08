# Ticket 1014: Knowledge tree database and op semantics

Sub-ticket of 1010. The SQLite knowledge tree and the semantics of every op, independent of Hermes. Ticket 1010: "Central
concept", "Operations" (FOLD/LOAD/SUMMARIZE in detail), "Protected", "Database schema", "How the plugin works"
point 6.

## Tasks
- One machine-wide database file (1010 "Block ID creation": default `~/.local/share/lynx_blocks/lynx_blocks.db`,
  `LYNX_BLOCKS_DB` overrides); block IDs from `blocks` AUTOINCREMENT, unique for the whole computer.
- Block content as files, database with references only (1010 "Block storage"): `blocks/<ID>.md` next to the
  database, content only (no header; metadata lives in the database), written once (temp + `fsync` + rename),
  then read-only.
- Schema exactly as in 1010 ("Database schema"), append-only: no `UPDATE` of history and no `DELETE`
  (current state via new rows / versions). WAL mode, `busy_timeout`, one transaction per `context_ops` call.
- Register leaves: a message (role, content, `message_uid`, tool-pair link) becomes a `leaf` block with the next
  block ID (1012).
- Apply ops on the frontier:
  - `FLD`: new `fold` node, `fold` edges, stub with source IDs rendered from edges, frontier replaced;
  - `LOD`: size check (per-call limit and room before the cleanup line), new `loaded` block with
    `loaded_from` edges, appended to the frontier;
  - `DRP`: stub or summary freely; original only with `u=` pointing to a real user block, `authorised_by` edge;
  - `SUM`: through an injected summariser function (the real LLM call comes in 1017); `summary` and `context`
    edges; rejected if the summary is not shorter than its sources.
- Database checks per op: ID exists ("unknown ID"), not protected, tool pairs complete, not already dropped on
  user request. Protection inputs (N, K, which blocks are real user messages) are passed in by the caller.
- Queries: render the frontier, walk a node down to its leaves, rebuild the frontier of any past op, fill level.

## Acceptance Criteria
- [ ] Tests for every op, applied and rejected, including group folds and LOD of inner nodes and originals
- [ ] Test: no code path deletes or rewrites history rows or block files (e.g. a trigger, a check over all
      statements, read-only files)
- [ ] Test: the database contains no block content and the files contain only content
- [ ] Test: every inner node walks down to its original leaves; every past frontier can be rebuilt
- [ ] Test: two connections writing in parallel (WAL) do not fail with `database is locked`
- [ ] Test: two processes allocating blocks in parallel never get the same ID
- [ ] No import from Hermes

## Related Tickets
- Blocks: 1015
- Blocked by: 1012, 1013
- Related: 1010 (parent)
