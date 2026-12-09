# Ticket 1090: Figures of the lynx_blocks method as SVG

## Goal

Create 3-4 figures (SVG) that explain the lynx_blocks method. Store them in `docs/figures/`. They are
meant for the paper (`docs/paper/lynx_blocks.tex`) and the README.

## Sources

Read these before drawing. A figure must show only what the code really does:

- `docs/paper/lynx_blocks.tex` (the paper);
- `hermes_plugin/lynx_blocks/`, especially `engine.py`, `tree_ops.py`, `tree_store.py`, `notices.py`,
  `compaction.py`, `message_blocks.py`, `context_ops_tool.py`.

## Figures (proposal; you may adjust them if the code suggests something better)

1. **Block tree and request-only rendering:**
   - the persistent, append-only tree of blocks;
   - how `select_context` renders one request from it (loaded blocks in full, folded blocks as stubs);
   - that the stored history is not changed.
2. **The four ops:** FLD, LOD, DRP, SUM, each as a small before/after picture of blocks, with stub,
   summary and sources.
3. **Fill level and thresholds:**
   - an axis 0-100 % of the context window, with the cleanup line (65 %), the emergency fold (90 %)
     and the target (50 %);
   - when the notice comes, when it repeats (three levels), and what the emergency fold does.
4. Optional: **request flow in Hermes**:
   - user message, `select_context`, LLM, tool call, `context_ops`, `handle_tool_call`, tree, next
     request;
   - the trailing cleanup request in the tool loop.

## Requirements

- Hand-written, valid SVG 1.1:
  - with `viewBox`;
  - with no external fonts or images; use the `sans-serif` family;
  - readable on a white background and in grayscale (use colours sparingly).
- File names: `docs/figures/fig1_block_tree.svg` and so on.
- Check every file with `python3 -c "import xml.dom.minidom,sys; xml.dom.minidom.parse(sys.argv[1])" <file>`.
- Also add `docs/figures/README.md` with one line per figure: file name and what it shows.
- Do not change the paper. Do not commit.

## Result

In `1090_ticket_result.md`: the list of files, a short description of each, and the check output.
