# Ticket 1020: LOD of large blocks: single-block exception and partial LOD

Sub-ticket of 1010. Found in the 1018 run: op 294 `LOD B-ADW` was rejected with "too large to load: 25906
characters (0 already loaded in this call) exceed the per-call limit 20000; sizes: B-8S5 102, B-8T3 25802; ask for
fewer blocks". `B-8T3` is one tool result (a whole file read) of 25 802 characters. A single block larger than the
per-call limit can never be loaded, and the hint "ask for fewer blocks" cannot help: a dead end for the model.

Today LOD has two limits (`tree_ops.py`, `context_ops_tool.py`): the per-call limit `max_load_chars`
(`DEFAULT_MAX_LOAD_CHARS = 20000`, `LYNX_BLOCKS_MAX_LOAD_CHARS`, after 1019 also in the config file) and the room
left before the cleanup line (`_room_chars`, LOD may not lift the fill above `cleanup_fraction`).

## Tasks

1. **Single-block exception** (do first):
   - The per-call limit applies to the sum of several blocks. A LOD of exactly one block (or the children of one
     inner node) is always allowed if it fits into the room before the cleanup line, even when it is larger than
     the per-call limit.
   - The room limit stays the real protection and is unchanged.
   - Rejection messages must say which way out exists: e.g. "B-8T3 alone has 25802 characters and fits; load it
     on its own" or "B-8T3 (25802) does not fit into the room left (12000); fold other blocks first or load a part
     of it (LOD B-8T3:<from>-<to>)".
2. **Partial LOD** (second):
   - Syntax `LOD B-x:<from>-<to>` loads lines `<from>` to `<to>` of one block (1-based, inclusive, like
     `read_file_lines`); also `B-x:<from>-` to the end. Lists may mix full and partial items.
   - The rejection message for a too large single block names its line count, so the model can choose a range.
   - The result block records the range: the `loaded_from` edge gets the line range (new column or a separate
     table; append-only as everything else), and the rendered item header shows it (`[LOD B-8T3:1-200 of 640]`).
   - Parser (`ops_parser.py`, `block_id.py` item types), tree semantics (`tree_ops.py`), tool description and
     cleanup notice text are updated; the size check counts only the selected lines.

## Acceptance Criteria
- [ ] A single block larger than the per-call limit loads when it fits into the room (test, including the case
      from op 294: a fold whose children are 102 + 25 802 characters)
- [ ] A block that does not fit into the room is rejected with a message that names folding and partial LOD as
      ways out, including its line count (test)
- [ ] `LOD B-x:<from>-<to>` loads exactly those lines; invalid ranges are rejected with clear messages (tests)
- [ ] The line range is stored as a reference and shown in the rendered header (test)
- [ ] Tool description and notice mention partial LOD; all existing tests still pass

## Notes
- Start after 1019 is merged: 1019 moves all settings (including `max_load_chars`) into one settings module and
  touches the same files.

## Related Tickets
- Blocks: none
- Blocked by: 1019
- Related: 1010 (parent), 1014 (LOD semantics), 1018 (run where it was found)
