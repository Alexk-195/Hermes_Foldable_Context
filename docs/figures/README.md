# Figures of the lynx_blocks method

One line per figure: file name and what it shows. All figures are hand-written SVG 1.1 (viewBox width 980, `sans-serif`,
no external resources, readable in grayscale). Numbers are the defaults of `hermes_plugin/lynx_blocks/settings.py`.

- fig1_block_tree.svg — the stored, append-only block tree (leaves, FLD nodes, a SUM node; frontier blocks with a thick outline) and the one request `select_context` renders from the frontier (system prompt with the fixed lynx_blocks block, visible blocks in full, the summary as a short user message), without rewriting stored blocks.
- fig2_four_ops.svg — the ops of `context_ops`: FLD, LOD, DRP and SUM as before/after pictures of blocks (stub, loaded content in the tool result, drop without a trace, summary with sources), plus the read-only full-text search SRC with schematic hit lines.
- fig3_fill_thresholds.svg — the 0-100 % fill axis with the cleanup line (50 %), one notice level per `notice_step` (10 %: request, REMINDER, URGENT), the emergency line (90 %) and the emergency fold back to the target (50 %); how the cleanup request reaches the model (turn start: appended to the user message; tool loop: trailing request-only user message) and what the emergency fold keeps.
- fig4_request_flow.svg — the request flow in Hermes: user message, turn assembly, the four steps of `select_context`, provider call, assistant reply, tool calls (`context_ops` → `handle_tool_call` → block tree), the tool loop back into `select_context`, and the trailing cleanup request.
