# Ticket 1090 Result

[Summary]
Four hand-written SVG 1.1 figures that explain the lynx_blocks method are in docs/figures/, with a README.md (one line per
figure) and a .folder_purpose.md. After a review of the rendered pictures all four figures were reworked: overlaps and
overflowing text removed, content brought in line with the current code (tickets 1070, 1080, 1110; defaults of settings.py).
No paper changes, no commit.

## Changes Made
- docs/figures/fig1_block_tree.svg (viewBox 980x470) — redrawn. The separate frontier area that lay on top of the tree is
  gone: frontier blocks (B-1, B-9, B-6) now have a thick outline in the tree itself, folded/summarised blocks a dashed one,
  with a legend. The notes of the left panel are shorter and stay inside the panel. Right panel: the request with the system
  prompt (fixed lynx_blocks block, ticket 1080), `[B-1]` user message, `[B-9]` summary as a user message with
  `[sources: B-7, B-8]`, and the assistant message without an ID (id_style tools_only). Empty area above the tree removed.
- docs/figures/fig2_four_ops.svg (viewBox 980x664) — checked against tree_ops.py / context_ops_tool.py and corrected:
  - DRP: leaves no trace in the context; result line "dropped B-8 (loadable by ID, findable with SRC)"; u= only records
    which real user asked. The lines "u=id only when the user asked to forget — then not loadable" and "DRP of a stub
    lists the dropped subtree's headlines" are removed.
  - LOD: the loaded text arrives in the context_ops tool result (new block of kind loaded), the stub stays; LOD of a stub
    loads its sources one level; line ranges, replace=, limit = room before the cleanup line.
  - FLD: stub rendered as `[B-8 = FLD B-3..B-4]`, about 500 characters, hard limit 1500. SUM: summary must be shorter than
    its sources.
  - New fifth panel SRC (ticket 1110): read-only full-text search over all stored blocks, schematic hit lines with ID,
    kind/state, size, summary and "(LOD B-x to load)" / "(in context)".
- docs/figures/fig3_fill_thresholds.svg (viewBox 980x480) — redrawn with the current defaults: cleanup line 50 %
  (cleanup_fraction), a new notice level every notice_step = 10 % (levels at 50/60/70/80 %; wording request, REMINDER,
  URGENT), emergency line 90 % (emergency_fraction), emergency fold back to the target 50 % (emergency_target). The level
  labels are separate boxes and no longer overlap. Text panels: the cleanup request starts with "Operator request: context
  cleanup", the system prompt has a fixed block that names it; at turn start it is appended to the user message
  (pre_llm_call hook), in a tool loop it is a trailing request-only user message, repeated on every request until a
  context_ops op is applied or the fill is below the line; emergency fold in select_context (also in tool loops), summaries
  or headline stubs, protection (current + 2 previous real user messages, last 3 tool pairs, the first user message). The
  "ticket 1022" reference and "appended to tool results" are removed.
- docs/figures/fig4_request_flow.svg (viewBox 980x456) — redrawn with orthogonal routing; no line crosses a box, a text or
  another line. Main row: user message → Hermes turn assembly → select_context (four numbered steps) → provider call →
  assistant reply → turn ends; below: tool calls (other tools / context_ops → handle_tool_call), one arrow to the block
  tree, one arrow "tool results: next request" back into select_context. The outdated "notice appended if fill ≥ cleanup
  line" in the tool result and the unverified "(≤ 1 tool call)" are removed; two note boxes explain the turn start
  (system prompt block, pre_llm_call hook) and the trailing cleanup request.
- docs/figures/README.md — rewritten for the new content (one line per figure).
- docs/figures/.folder_purpose.md — unchanged.

Sources read for the content: settings.py, notices.py, engine.py, hooks.py, emergency.py, compaction.py, tree_ops.py,
tree_store.py (render_block, states), search.py, message_blocks.py, context_ops_tool.py.

## Testing
XML check of the ticket, run for every file:

    $ for f in docs/figures/*.svg; do python3 -c "import xml.dom.minidom,sys; xml.dom.minidom.parse(sys.argv[1])" $f && echo "$f OK"; done
    docs/figures/fig1_block_tree.svg OK
    docs/figures/fig2_four_ops.svg OK
    docs/figures/fig3_fill_thresholds.svg OK
    docs/figures/fig4_request_flow.svg OK

No external resources: `grep -c 'href\|<image\|font-face\|@import' docs/figures/*.svg` gives 0 for every file.

Visual check: every figure rendered with headless Chrome (`google-chrome --headless=new --screenshot`, window 1300x900) and
looked at as PNG; no overlapping boxes or labels, no text over a panel border, no line through a text. The PNG files are in
a temporary folder only, not in the repository. `./context.py` exits with 0.

## Notes
- Not committed (per ticket). The paper docs/paper/lynx_blocks.tex was not changed.
- Fig. 3 shows both ways the cleanup request reaches the model, as the code has them: the trailing request-only user message
  in a tool loop (engine.py, ticket 1070) and, at turn start, the text appended to the user message by the pre_llm_call hook
  (hooks.py).
- Fig. 3 ties the wording (request, REMINDER, URGENT) to the levels 1-3. In the code the wording follows the number of
  notices since the fill was last below the line; this is the same as the level when the fill rises step by step. The panel
  text says "wording by count".
- The SRC hit lines in Fig. 2 are schematic (`<summary>`, `match: …`), not a real output.

STATUS: DONE
