# Ticket 1015: Context engine: rendering, context_ops tool, protection rules, usage log

Sub-ticket of 1010. The Hermes `ContextEngine` that connects the knowledge tree (1014) to Hermes. Ticket 1010: "Decisions",
"Hermes integration points", "How the plugin works" points 1, 2, 6, 7, "Protected".

## Tasks
- `select_context`: register new Hermes rows as leaves (by `message_uid`), render the frontier with block IDs,
  deterministic; drop provider replay data (`anthropic_content_blocks`, Codex items) of folded assistant rows.
- `get_tool_schemas` / `handle_tool_call`: the `context_ops` tool with a short description of the DSL; result
  report with applied/rejected ops and fill level. The `context_ops` call and result stay normal blocks.
- Protection rules: system prompt, current and last N real user messages (Hermes helpers
  `_is_real_user_turn`, `_is_real_user_message`), last K tool pairs of the running turn.
- `bind_session_state` / `on_session_start`: only set the session ID; `clone_for_agent`: new SQLite
  connection, no shared state. Optional read cache keyed by `MAX(op_id)`.
- `update_from_response`: write a `usage` row per API call.
- Tests inside the Hermes worktree (`scripts/run_tests.sh`), modelled on
  `tests/agent/test_plugin_context_engine_init.py` and `tests/agent/test_context_engine_message_uid.py`.

## Acceptance Criteria
- [ ] Same database state gives byte-identical rendering (test)
- [ ] `context_ops` works end to end on a mocked provider: FLD, LOD, DRP, SUM (with a fake summariser)
- [ ] Protected blocks and split tool pairs are rejected (test)
- [ ] A cloned engine sees the folds made by another instance (test)

## Related Tickets
- Blocks: 1016, 1017
- Blocked by: 1011, 1014
- Related: 1010 (parent)
