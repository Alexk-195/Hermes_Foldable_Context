# Ticket 1022: Emergency brake inside a tool loop and repeated cleanup notices

Sub-ticket of 1010. Found in the 1018 run: during Hermes' long single-turn coding task (1019) the real prompt grew to 145k tokens
(4x the cleanup line 36.7k, 2x the emergency line 73.5k; thresholds lowered for the run) without any emergency
fold and without a new notice for 10 minutes. The last notice was at 15:52: notices fire once per crossing and
re-arm only when the fill drops below the line, which never happened. The last `compress()` ladder ran at 15:54 at
turn start; inside the tool loop it never ran. The frontier held 86 blocks / 365k characters, mostly big unfolded
tool results. Details: `1018_ticket_result.md`.

## Tasks
1. **Find out why the emergency ladder does not run inside a tool loop.** Hermes asks `should_compress()` after
   each tool round (post-tool compression, `agent/turn_preflight.py`; analysis in `tickets/done/1002_ticket_result.md`
   layer 4). Check in `/home/mint/hermes_dev` and with the 1018 database/logs: does Hermes call it, what does our
   `should_compress` return (own estimate vs real `prompt_tokens`), is it skipped (e.g.
   `awaiting_real_usage_after_compression`, cooldowns, attempt caps), or does `compress()` run but fold nothing
   (protection of the running turn, ladder only on provider overflow)? Write the root cause into the result file
   before fixing.
2. **Fix it** so that above the emergency line the ladder runs inside a tool loop and folds unprotected blocks of
   the running turn (all but the last K tool pairs).
3. **Repeated notices:** above the cleanup line repeat the notice in steps, e.g. after every further +10 % of the
   window or every N tool calls, worded more urgently each time and listing the largest foldable blocks. Still at
   most one notice per step, state in the database (instances are stateless).
4. Test with a scripted long single turn that grows past both lines: notices at each step, emergency fold inside
   the loop, fill brought back below the target.

## Acceptance Criteria
- [ ] Root cause documented with evidence
- [ ] Inside a tool loop the fill never stays above the emergency line for more than one tool round (test)
- [ ] Notices repeat per step above the cleanup line, once per step (test)
- [ ] All existing tests still pass

## Related Tickets
- Blocks: -
- Blocked by: 1018
- Related: 1010 (parent), 1018 (run where it was found)
