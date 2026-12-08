# Ticket 1024: Emergency folds as summaries; headlines for leaves; LOD instead of re-reading

Sub-ticket of 1010. Found in the 1018 run: emergency stubs are useless listings ("emergency compaction of 47 blocks (assistant 24,
tool 23)"), a DRP of such a stub hides unrelated facts, and the model re-reads folded files instead of using LOD.
Decided with the user: emergency folds are created like a summary (an LLM call, as SUM), not as a listing.

## Tasks
1. **Headlines (deterministic, no LLM):** compute a one-line headline for every leaf at render time, not stored:
   tool results give tool name and main argument (file path, command, query), the first meaningful line and the
   size; messages give the start of their text. Used in stubs, notices and as fallback below.
2. **Emergency folds as summaries:** the `compress()` ladder folds in coherent sections (e.g. per turn or per
   contiguous task), each section becomes a `summary` node written by the summariser (`ctx.llm`, same prompt rules
   as SUM, author `emergency_compress`), with `summary` edges to its sources, sources listed by the engine.
   - Run the summariser outside the database write lock and within Hermes' `compress()` time limit (check
     `compression.context_timeout_seconds`); chunk the input so one call stays within the model's context.
   - Fallback when a call fails or would exceed the time limit: a fold node whose stub lists the headlines of its
     children. `compress()` must still shrink by more than 5 %, never ending in `compression_exhausted`.
3. **LOD instead of re-reading:** stubs of file reads name the file path (from the headline); tool description and
   notice say "to see folded content again use LOD, do not re-read the file". Optional: when a tool call reads a
   file whose earlier read is folded, append a one-line hint with the stub ID to the tool result.
4. **DRP of group stubs:** the DRP result lists what becomes hidden (headlines of the children), so the model sees
   which facts it drops.

## Acceptance Criteria
- [ ] Emergency folds produce summary nodes with real content; with a failing summariser they produce headline
      stubs and still shrink by more than 5 % (tests)
- [ ] Headlines name tool, file path or command for tool results (tests)
- [ ] Re-read hint and LOD advice present; DRP result lists hidden headlines (tests)
- [ ] All existing tests still pass

## Related Tickets
- Blocks: -
- Blocked by: 1018, 1022
- Related: 1010 (parent), 1018 (run where it was found)
