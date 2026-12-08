# Ticket 1020 Result

LOD has no per-call limit any more: the only check is that the fill after loading stays below the cleanup line. A large block can be loaded in parts (`LOD B-x:<from>-<to>`, `B-x:<from>-`), a range that is already in the context is not loaded twice, and the optional `replace=` drops the old copy in the same op. The op-294 case (fold with children 102 + 25 802 characters) loads when it fits.

## Changes Made
- `tree_ops.py`: removed `DEFAULT_MAX_LOAD_CHARS` and the `max_load_chars` parameter of `apply_ops`. `load()` rewritten: items (whole IDs, ranges, line ranges) become segments (block, first line, last line); coverage by earlier LOD results is subtracted; the room check uses only the selected lines; `too_large()` writes the rejection (sizes with line counts, room left, ways out: fold first, load fewer, `LOD B-x:<from>-<to>` with the line count and how many lines fit); `replace=` drops old copies with the DRP checks.
- `context_ops_tool.py`: removed `max_load_chars` / `LYNX_BLOCKS_MAX_LOAD_CHARS` (and the unused `_env_int`); tool description (partial LOD, only the cleanup line limits, `replace=`) updated. `settings.py`, `config.example.yaml` and `CONTRIBUTING.md` never had the key (1019 left it out on purpose), so nothing to remove there.
- `block_id.py`: new item type `LineRange(block, start, end)`; `parse_id_items(..., allow_lines=False)` parses `B-x:<from>-<to>` / `B-x:<from>-`, `format_item` prints it.
- `ops_parser.py`: `LOD` takes line ranges and `r=`/`replace=` (`LoadOp.r`); other ops reject line ranges ("only allowed in LOD").
- `tree_store.py`: `edges` gets the columns `line_from`, `line_to`, `line_total` (migration like the `usage` columns; append-only, triggers unchanged) and an index on `(to_block, kind)`; `add_edge(..., lines=)`, `loaded_edges`, `line_ranges`, `lines`, `render_lines`, `split_lines`.
- `notices.py`: syntax reminder names `LOD <ids> (part: B-x:<from>-<to>)`. `report.py`: a block loaded in several pieces is listed once.
- `tickets/open/1010_ticket.md`: Operations table, "LOAD in detail", edge table updated. `1020_ticket.md`: criteria ticked.

## Testing
- `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q` gives `246 passed, 6 skipped`.
- `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q -p no:cacheprovider` gives `297 passed` (a first run had one failure in `test_notice_wording_gets_more_urgent_inside_a_cycle`: it is tuned to the size of the notice text, so the notice addition was kept short).
- New tests: `test_tree_ops.py` (op-294 case exactly 102 + 25 802 characters, rejection naming sizes/line count/ways out, room cumulative, partial lines and open end, header and stored range, size counts selected lines, invalid ranges, repeated LOD: already in context / partial overlap / hole in the middle / dropped copy loadable again / same call, `replace=`), `test_ops_parser.py` (syntax and errors), `test_tree_store.py` (columns, migration of an old table, append-only), `test_context_ops_tool.py` (op-294 through the tool, repeat detection via the tool result row, room), `test_notices.py`.

## Notes
### Decisions
1. **Line range storage:** columns on `edges` instead of a new table; NULL means the whole block, so old rows stay valid. The rendered header is part of the stored loaded text (`[LOD B-x:1-200 of 640] ...`).
2. **Lines** are the text split at `\n`; one trailing newline adds no line. `to` beyond the last line is clamped (noted in the result), `from` beyond it is rejected.
3. **Ranges only on single blocks** (leaf, loaded block). A stub with children rejects a range and names the children; the model loads the stub, then a range of a child.
4. **Repeat detection:** an earlier LOD result counts as "in the context" when its `loaded` block is on the frontier or its text is contained in a tool result leaf on the frontier (that leaf is what the model sees, 1015). So the message names a block ID the model can see (`already in the context as B-<tool result>`); a folded or dropped result does not count. Within one call, earlier LOD ops of the same call count too. A whole-block LOD uses the same logic, so a block that is fully loaded already is not loaded again either. A stub child is loaded whole or not at all.
5. **`replace=`** (alias `r=`) is implemented: DRP semantics for the listed blocks, so the old copy is the tool result together with its call (`replace=B-call..B-result`); invalid `replace=` rejects the whole op before anything is loaded; the replaced blocks do not count as coverage.
6. The room check is unchanged (`cleanup_fraction`, room = line minus fill before the call, cumulative inside a call; none when the window is unknown or `cleanup_fraction` is 0).
