# Ticket 1070: Cleanup notices outside tool results

Found in the 1060 run (Inkling 2 Small, session `local-25a50ac1...` in
`~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`): three cleanup notices inside the tool loop (86 606, 101 018 and
111 660 tokens, table `notices`, place `tool_loop`) and no `context_ops` call. Asked afterwards, the model quoted the
notices correctly, first claimed the tool was missing (it was not; it then called it at once: 9 FLD, frontier
274 744 -> 81 288 characters) and admitted it weighed the notices against finishing the ticket.

Today the in-loop notice is appended to a tool result (`hooks.transform_tool_result`, text starts with
`[SYSTEM NOTICE - context cleanup]`); at turn start it goes through `pre_llm_call` as `{"context": ...}`. Many models are
trained to distrust instructions that arrive inside tool output, and a notice inside the output of `read_file` reads like
part of that file. Decision of the user: deliver notices **outside tool results**. Emergency folding (90 %) stays as it
is; no automatic folding at notice level.

## Tasks
1. Find out how Hermes places `pre_llm_call` `context` (which message, which role; `/home/mint/hermes_dev`, read only)
   and which roles OpenRouter/OpenAI-compatible providers accept after tool messages (a `system` message in the middle of
   the conversation is rejected by some providers; check what Hermes itself does for its own mid-conversation notes, e.g.
   grep for how it injects budget or guardrail notes).
2. Deliver the in-loop notice in `select_context` as a request-only message at the **end** of the request (after the
   last tool result), in the role Hermes uses for its own notes, clearly marked as coming from the context engine, not
   from a tool. Request-only: never stored in Hermes' message list, never registered as a block, not counted as a leaf.
   The cache prefix must stay unchanged (appending at the end does not break it). Keep the notice table, crossing,
   re-arm and `notice_step` logic as is.
3. Stop appending notices to tool results (`transform_tool_result` keeps only what is not a notice, e.g. the re-read hint
   of 1024 if it is still needed; check).
4. Turn start: check whether the `pre_llm_call` path already puts the notice outside tool output; if it lands in the
   user message, keep it but make the wording say it comes from the context engine.
5. Wording: short, starts with what to do; name the tool call directly (`context_ops`), list the largest foldable
   blocks as today. Keep the existing 1500-char-ish size.
6. Tests: the notice appears as the last message of the rendered request and not inside any tool content; it is not in
   the stored list after a durable commit; byte-identical rendering of the rest; repeat steps still work.
7. Update `CONTRIBUTING.md` / ticket 1010 notes only if they describe the notice placement.

Work only in `/home/mint/lynx_agent`. Run both suites (commands in `CONTRIBUTING.md`; the Hermes-env suite is
`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`).
Do not commit; fill in `tickets/open/1070_ticket_result.md`. The main agent does the live check with the dev Hermes.

## Acceptance Criteria
- [ ] In a tool loop the notice is a request-only message at the end of the request, not part of a tool result
- [ ] Notices are never stored or registered as blocks
- [ ] Tests green in both suites
