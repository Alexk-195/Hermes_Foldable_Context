---
name: context-cleanup
description: Use when compacting the conversation with context_ops.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [context, cleanup]
    related_skills: []
---

# Context cleanup with context_ops

## When to Use

User asks to 'clean up your context' / compact the conversation, or asks to search past context/blocks ('use context search', 'search previous sessions'). Use `SRC` for read-only recall; do not answer from current-window guesses.

## Procedure

1. Identify foldable blocks: completed task detail, bulky tool outputs already
   consumed, raw file dumps. Keep stubs with the durable facts (paths, PIDs,
   versions, what's left to do).
2. Fold with FLD <ids> <stub> — the stub has at most 500 characters (shorter
   stubs are preferred). A stub is all you keep of the content: it names what a
   later turn needs (IDs, absolute paths, decisions, exit states, open
   questions) and ends with how to get the detail back (LOD <the new block>);
   the engine adds the range of the folded blocks itself. DRP for content with
   no residual value; LOD to re-expand a stub. A stub under 1 percent of a
   folded size above 20000 characters gets a warning in the result (never a
   rejection).
2b. LST [<ids>] (alias LIST) lists blocks, read only: ID, kind (leaf/fold/
   loaded), role, size, protection (PRT, or `protected: <rule>`) and the first
   line; without IDs the whole context in order, with IDs or a range exactly
   those blocks (capped at ops.list_rows, 100, the result says how many were
   left out). Use it before folding a range to see what it covers and which
   blocks are protected. A range B-a..B-b means all blocks between, in context
   order; every result line with a range names the blocks it hit (first and
   last three plus the count when there are many).
2a. For recall requests, search all stored blocks before answering: `SRC <query>` (omit `s=here` unless the user explicitly wants current-session hits). If that is too noisy or finds nothing, retry with more specific words/phrases, then `s=here` only for current-window confirmation.
   SRC [s=here|all] <query> (ticket 1110) is the read-only search op: FTS5 over
   all stored blocks, folded and dropped ones included; plain words AND-match
   (OR retry announced), "phrase"/prefix* passthrough, <=200 chars, <=3 SRC
   lines per call, up to search.max_hits (10) hits with ID + LOD hint. Use SRC
   before assuming a block is gone: a DRP'd or folded block is still findable
   and LOD-loadable by ID. The plugin's parser knows FLD, LOD, DRP, SRC, PRT,
   LST (SUM and DRP u= were removed — do not present them as available); check
   the plugin source for the exact current set before listing ops.
3. Copy block IDs EXACTLY from the [B-...] markers visible in the conversation.
   Never reconstruct them from memory — bad IDs are rejected by the tool and
   folding wrong ids destroys information. If unsure of an id, leave the block
   alone.
4. Rejection rules (a rejected line names its rule as `(rule: <name>)`; it
   changes nothing, the other lines of the call still run; a line is all or
   nothing, so one protected block in a list rejects the whole line: fold
   unprotected blocks separately or use LST first):
   - `system`: the system prompt is never changed.
   - `user`: the current and the last 2 real user messages are protected; fold
     them in a later turn.
   - `recent`: the newest 3 tool pairs of the running turn are protected; fold
     them after more tool calls or in a later turn.
   - `running`: the context_ops call being executed is always protected.
   - `PRT`: blocks tagged `[B-x PRT]` are permanently protected, they stay and
     can never be folded or dropped; leave them out of FLD/DRP lists.
   - `pair`: a tool call and its result are handled together, both IDs or
     neither.
   - `context`: only blocks in the current context can be folded or dropped (a
     folded or dropped block needs LOD first); unknown IDs; both ends of a range
     must be in the context, the first before the last.
   - `limit`: more than 200 IDs in a list or resolved range, more than 50 ops
     per call, a stub longer than 1500 characters (aim for 500).
   - `load`: LOD above the room before the cleanup line, or nothing to load.
   The cleanup notice says which of these are active now (`protected now: ...`);
   transient protection is not tagged on the blocks (LST shows it).
   Respect protection: don't fight it. Treat an explicit
   "do not fold" instruction for a named/current block as an absolute exclusion.
   If a range is rejected and the tool suggests a safe boundary, retry only that
   suggested range; do not broaden or reconstruct IDs.
5. After cleanup, report the folded range, resulting fill level and any rejected
   operation in one compact reply; do not narrate the procedure.

## Pitfalls

- SRC hits are not deduplicated across sessions (branch copies of the same
  conversation appear per session); an `(OR)` in the result means the AND query
  found nothing and the shown hits are the OR fallback. `M+` in "N of M" means
  the 200-candidate pool was full.
- Invented IDs: rejected as invalid (or fold the wrong block); the user notices.
  Copy, don't recall.
- Stub-only-if-useless is wrong: a stub that loses a path/PID/version forces a
  re-investigation; always include the concrete identifiers, and stay within
  500 characters (short stubs are preferred).
- Don't chase the last few percent: once fill is small, stop; marginal folds of
  recent turns cost trust.
- List ops/commands only after verifying the current plugin source (e.g. the op
  list in ops_parser.py). Skill text and the built-in tool description can list
  stale ops that were removed from the DSL — a removed op must never be presented
  as available. If the skill itself is wrong, patch it in the same turn and
  re-load it with skill_view to confirm.
