# Ticket 1020: LOD of large blocks: no per-call limit, only the cleanup line; partial LOD

Sub-ticket of 1010. Found in the 1018 run: op 294 `LOD B-ADW` was rejected with "too large to load: 25906
characters (0 already loaded in this call) exceed the per-call limit 20000; sizes: B-8S5 102, B-8T3 25802; ask for
fewer blocks". `B-8T3` is one tool result (a whole file read) of 25 802 characters. A single block larger than the
per-call limit can never be loaded, and the hint "ask for fewer blocks" cannot help: a dead end for the model.

Today LOD has two limits (the user decided to keep only the second) (`tree_ops.py`, `context_ops_tool.py`): the per-call limit `max_load_chars`
(`DEFAULT_MAX_LOAD_CHARS = 20000`, `LYNX_BLOCKS_MAX_LOAD_CHARS`, after 1019 also in the config file) and the room
left before the cleanup line (`_room_chars`, LOD may not lift the fill above `cleanup_fraction`).

## Tasks

1. **Remove the per-call limit** (do first, decided by the user):
   - Delete `max_load_chars` / `DEFAULT_MAX_LOAD_CHARS` / `LYNX_BLOCKS_MAX_LOAD_CHARS` (and the `max_load_chars`
     key that 1019 adds to the config file and settings module).
   - The only LOD check is the room: a LOD is applied if the fill after loading stays below the cleanup line
     (`cleanup_fraction`); otherwise nothing is loaded.
   - Rejection message names the sizes and the ways out, e.g. "B-8T3 (25802 characters) does not fit into the
     room left before the cleanup line (12000); fold other blocks first, load fewer blocks, or load a part of it
     (LOD B-8T3:<from>-<to>, 640 lines)".
2. **Partial LOD** (second):
   - Syntax `LOD B-x:<from>-<to>` loads lines `<from>` to `<to>` of one block (1-based, inclusive, like
     `read_file_lines`); also `B-x:<from>-` to the end. Lists may mix full and partial items.
   - The rejection message for a too large single block names its line count, so the model can choose a range.
   - The result block records the range: the `loaded_from` edge gets the line range (new column or a separate
     table; append-only as everything else), and the rendered item header shows it (`[LOD B-8T3:1-200 of 640]`).
   - Parser (`ops_parser.py`, `block_id.py` item types), tree semantics (`tree_ops.py`), tool description and
     cleanup notice text are updated; the size check counts only the selected lines.

3. **Repeated LOD of the same block:** a LOD result is a copy (the original stays in the tree); with 1026 the
   model can drop an old copy with `DRP`.
   - If a requested range is already completely in the context as an earlier LOD result, do not load it again;
     say "B-8T3:1-200 is already in the context as B-xyz". If it overlaps partly, load only the missing lines
     and say so.
   - Optional: `LOD B-x:300-400 replace=B-xyz` loads the new range and drops the old copy in the same op
     ("paging" through a large block).

## Acceptance Criteria
- [x] No per-call limit exists any more (code, settings, config example, docs); the case from op 294 (a fold
      whose children are 102 + 25 802 characters) loads when it fits below the cleanup line (test)
- [x] A LOD that would lift the fill above the cleanup line is rejected with a message that names folding and partial LOD as
      ways out, including its line count (test)
- [x] `LOD B-x:<from>-<to>` loads exactly those lines; invalid ranges are rejected with clear messages (tests)
- [x] The line range is stored as a reference and shown in the rendered header (test)
- [x] A range already in the context is not loaded twice; partial overlap loads only the missing lines (tests)
- [x] Tool description and notice mention partial LOD; all existing tests still pass

## Notes
- Start after 1019 is merged: 1019 moves all settings (including `max_load_chars`) into one settings module and
  touches the same files.

## Related Tickets
- Blocks: none
- Blocked by: 1019
- Related: 1010 (parent), 1014 (LOD semantics), 1018 (run where it was found)
