# Ticket 1250: Block list op, resolved ranges in op results, protection summary and rejection rules known from the start

Origin: feedback of a model working with the foldable context (session of 2026-12-16). Points that need work:
1. It cannot see which IDs a range `B-a..B-b` covers ("blocks between, in context order"); it infers it from the context it sees.
2. Protection rules (current and last N real user messages, newest K tool pairs, system prompt, PRT) are learned only from a
   rejection. Only permanent PRT blocks carry a tag now (ticket 1240); the transient ones are visible nowhere.
3. After a fold only the stub is left; it is not always clear what a stub must contain.
Not changed on purpose: `id_style` default `tools_only` (assistant text carries no ID; setting `LYNX_BLOCKS_ID_STYLE=prefix` exists),
tolerance for wrong check characters (already reported as a probable typo).

## Scope

### 1. Block list op `LST` (alias `LIST`)
`LST [<ids>] [<text>]`: same uniform line shape `CODE <ids> [fields] [<text>]` (ticket 1220). Without ids: the whole current
frontier in context order. With ids or a range: exactly those blocks (a range resolves as `FLD`/`DRP` do, in context order).
One row per block: ID, kind (leaf/fold/loaded), role, size in chars, protection flag (`PRT`, `protected: <rule>` for transient
ones, nothing otherwise) and the first line of the text (about 80 chars). Read only, writes no block and no frontier change; it is
logged in `ops` like `SRC`. Cap rows (setting, default 100) and say how many were left out and how to narrow it. Reuse the row
format of the dashboard child list (`viewer._child_lines`, ticket after 1240) and the search hit data where sensible.
The tolerant parser rules of ticket 1240 apply (any ID spelling, ranges, case, list markers). Model-facing syntax texts
(tool description, system prompt block, notices, skill `context-cleanup/SKILL.md`, README) get the new op; keep the tool schema
under its length test and shorten other wording if needed.

### 2. Resolved ranges in op results
A line that holds a range (`B-a..B-b`) reports what it hit: `line 2 FLD applied: B-a..B-b = 14 blocks (B-a, B-c, ... B-b)`;
for more than about 12 blocks the first 3 and last 3 plus the count. Same for DRP, LOD, PRT and rejected lines (a rejection
names the blocks that caused it). So a wrongly inferred range is visible at once, and cheaply (no extra call).

### 3. Protection summary in the cleanup notice
One line in the cleanup notice (end of the request, so the cached prefix is untouched): which transient rules are active now and the
count of permanent ones, e.g. `protected now: current and last 2 user messages, newest 3 tool pairs, 4 PRT`. No tag per block for
transient protection (it changes every turn and would break the prompt cache). `LST` (item 1) shows the flag per block when asked.

### 4. Rejection rules known from the start (owner requirement)
Write the rules under which an op line is rejected once, in the text the model reads at the start, so it does not learn them by
trial: the system prompt block (`engine.py`, limit about 600 chars: use the shortest form) and the `context_ops` tool description,
the fuller list in the skill `context-cleanup/SKILL.md` and README. Derive the list from the code, do not copy this ticket's guess;
verify each rule against `tree_ops.py`, `ops_parser.py`, `message_blocks.protected_blocks`, `compaction.py`. Expected content:
- the system prompt is never changed;
- the current and the last N real user messages (default 2), and the newest K tool pairs (default 3) of the running turn are protected
  (fold them later); the `context_ops` call being executed is always protected;
- `PRT` blocks (tag `[B-x PRT]`) can never be folded or dropped;
- a tool call and its result are handled together: both IDs or neither;
- only blocks in the current context can be folded or dropped (a folded or dropped block must be loaded with `LOD` first);
- unknown IDs; a range or list over the limit (200 items); more than 50 ops per call; stub longer than the maximum (500 told, 1500 enforced);
  `LOD` over the load budget; nothing to load;
- one rejected line changes nothing, but the other lines of the call still run; a line is all or nothing (one protected block in a list
  rejects the whole line, so fold unprotected blocks separately or use `LST` first).
Each rejection message keeps naming the rule and the corrected line (as today); add the rule name so it matches the list.
A test compares the rule list in the texts with the reasons the code can produce (a new reason without a matching text line fails the test).

### 5. Stub guidance
One or two sentences in the tool description and skill: a stub is all the model keeps of the content, so it names what is needed later
(IDs, file paths, decisions, open questions) and ends with how to get the detail back (`LOD`); the engine adds the range itself.
Optional: when a stub is shorter than 1 percent of the folded size and the folded size is above 20000 chars, the op result adds a
one line warning ("stub is 40 chars for 12977 chars folded; LOD B-x brings the detail back"). Only a warning, never a rejection.

## Acceptance Criteria
- [x] `LST` works with and without ids, in context order, with protection flags and a row cap; read only; tested (frontier, range, cap, protected, folded, tolerant spellings).
- [x] Op results of lines with ranges name the resolved blocks (short form above a limit); rejected lines name the blocking blocks and the rule.
- [x] Cleanup notice has the protection summary line; no change to the rendered block tags of unprotected or transiently protected blocks (cache prefix unchanged, test).
- [x] The rejection rules are in the system prompt block and the tool description (shortest form), fully in skill and README; the consistency test passes.
- [x] Stub guidance is in tool description and skill; optional warning implemented or deliberately skipped (say which in the result).
- [x] Tool schema length test and system block length limit pass; full plugin suite green with Hermes on PYTHONPATH.
- [x] Dashboard, models and gateway restarted after the change is not part of this ticket; the owner does it (not done by me).

## Notes
- Related code: `ops_parser.py` (grammar), `tree_ops.py` (ops, `_Reject`, results, `hint`), `search.py` (SRC row format), `notices.py`
  (cleanup notice), `engine.py` (system text), `context_ops_tool.py` (schema text), `viewer.py` (`_child_lines`), skill file in `~/.hermes_dev/skills/productivity/context-cleanup/SKILL.md` (outside the repo; edit it in step).
- Keep the parser tolerant (owner requirement from ticket 1240): no new error for input whose intent is clear.
- Tokens count: every added sentence is paid on every request; prefer one precise line over examples. Measure the system block and tool description size before and after and write both numbers into the result.

## Related Tickets
- Related: #1220 (uniform syntax), #1240 (PRT tag, tolerant parser), #1210 (dashboard search and detail)
