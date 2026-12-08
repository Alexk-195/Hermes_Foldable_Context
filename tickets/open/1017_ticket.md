# Ticket 1017: Fill-level notices, cleanup trigger and SUM via ctx.llm

Sub-ticket of 1010. Tell the model when to clean up, and implement the real SUMMARIZE call. Ticket 1010: decision 6, "How the
plugin works" point 4, "SUMMARIZE in detail".

## Tasks
- Fill level: own estimate plus real `prompt_tokens` from `update_from_response`.
- Cleanup notice above the cleanup line: via `pre_llm_call` at turn start, and by appending to the newest not
  yet persisted tool result inside a tool loop (pattern `_maybe_inject_iteration_budget_warning`). The notice
  lists the largest foldable blocks with ID, size and first line, so the model can choose well.
- SUM through `ctx.llm.complete`: prompt (keep decisions, file paths, errors, open points; invent nothing),
  model configurable (default: main model), `usage` row for the call, failure rejects the op.
- Cleanup line and limits configurable (start: cleanup at 65 %, emergency at 90 %).

## Acceptance Criteria
- [ ] Notice appears exactly once per crossing of the cleanup line, at turn start and inside a tool loop (tests)
- [ ] Injection does not change already sent bytes (cache-safe, test)
- [ ] SUM works with a real model call in the dev Hermes and logs its usage

## Related Tickets
- Blocks: 1018
- Blocked by: 1015
- Related: 1010 (parent)
