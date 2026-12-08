# Ticket 1000: Explore LLM-refined agent context via encoded hints

Explore a new way of building and managing the context that is given to an LLM in an agentic loop.

Instead of a static or hand-curated context, the context is continuously refactored and modified by hints that the LLM returns together with each response. The hints are short and encoded, so they cost few tokens. The harness applies them to the context before the next turn.

(Original formulation. The current concept is in "Decisions" below: the LLM calls a `context_ops` tool when a
cleanup notice asks for it, and the context is the frontier of a persistent tree of knowledge blocks.)

Open questions to answer during exploration:
- What is the hint encoding? (a compact DSL, JSON-like operations, line-based edit commands, ...) It must be short, unambiguous and safe to parse.
- Which operations must hints support? (add, replace, drop, summarize, pin, mark stale, ...)
- How is the hint applied, and how is the result checked, so a bad hint cannot silently corrupt the context?
- How much does the context shrink or stay useful over many turns compared with a plain growing transcript?
- Which context parts should never be refactored by hints (system instructions, user requirements)?

Reference material: the `Lynx_Search_Agents` MCP server (`source_list` shows 23 open-source agent projects, e.g. Cline, OpenCode, Codex, Goose, OpenHands) can be searched for how existing agents build and compact their context.

## Acceptance Criteria
- [x] Short written design of the hint format and the apply step, with at least two candidate encodings compared on token cost and parse safety
- [x] Survey of how at least 3 open-source agents in the Lynx index manage or compact context, summarized in the result file
- [x] Minimal prototype: a loop where a model response carries hints that modify a context object, with a test showing an applied and a rejected hint
- [x] Decision recorded in the result file: continue, change direction, or stop

## Notes
This is an exploration ticket. Its outcome is a decision and a prototype, not a finished feature. Split into sub-tickets (1001, 1002, ...) once the hint format is chosen.

## Decisions
- 1001: the prototype is built as a **Hermes Agent plugin** (`ContextEngine`), opencode is the fallback.
- Ops are sent through a **`context_ops` tool** whose argument is a string with a sequence of short operations
  (the compact DSL), not as a text block in the answer.
- Block IDs are **typo-safe like in lynx_index**: prefix + Crockford Base32 + one Luhn mod 32 check character
  (`lynx_index/src/lynxindex/CrockfordBase32Luhn32.java`, `Uid.java`, lynx_index ticket 2880).
- Hermes' auto-compaction must be switched off or wrapped: analysed in 1002. Result: every compaction path
  ends in the active engine's `compress()`; keep `compression.enabled: true` and make our `compress()` always
  shrink while keeping block IDs (details in 1010).
- **Ops are executed immediately**, no queue across turns, so the LLM always sees the real state. Batching comes
  from the flow: cleanup is triggered from outside and many ops arrive in one `context_ops` call (one cache miss).
- **Fill level is told to the LLM** only when needed and cache-neutral: through the Hermes `pre_llm_call` hook
  (appended to the current user message), by appending to the newest tool result inside a tool loop, and in
  every `context_ops` result. Hermes itself shows the fill level only in the UI, not to the model.
- **Everything is stored in SQLite, nothing is deleted**: all blocks (every version) and all operations, also
  rejected ones. DROP takes a block off the context, the row stays in the database, marked `dropped`. This
  replaces the earlier idea that DROP also erases the content from the store.
- **No separate cleanup model**: the main LLM writes the ops itself. This replaces the earlier idea of
  delegating cleanup to a smaller model.
- **New op SUMMARIZE**: a separate LLM call summarises several blocks (`r=`), optionally reading extra
  `c=` blocks; the summary replaces them as a new block, and the engine appends the source block IDs.
- **Central concept: a persistent, traceable tree of knowledge blocks.** Leaves are the original messages,
  inner nodes are FLD stubs and SUM summaries over their children (also over earlier inner nodes). The context
  is the frontier of this tree; FLD/SUM move it up, LOD brings content back down, nothing is deleted. The tree
  is stored in SQLite and can be explained down to the original messages.
- **Only block IDs as references**: all ops, LOD included, take block IDs (`B-` prefix, check character)
  only; no fold keys and no Lynx `F-`/`C-` UIDs, so the two projects stay separate. Files are read with the
  Lynx index's own MCP tools; their results are ordinary leaf blocks. LOD checks the total size before loading.
- **Target use case**: an agent on a cheap model in a session that never ends and is only modified.
  Usability comes before cost; extra cost for cache misses and SUMMARIZE is accepted.
- **Op set**: FLD (one or several blocks into one stub, also group folds of stubs), LOD, DRP, SUM, with
  three-letter codes. REPL is removed: it is too close to FOLD and rewrites text without a trace.
- **DROP**: the model may drop any unprotected block itself (user decision, replaces "originals only on user
  request"); a dropped block stays loadable. `u=` is optional and marks a block the user asked to forget, which is
  then no longer loadable. Rows and files are never deleted.
- **Exact trace**: every change is recorded (database, the `context_ops` call in the context, source IDs in
  every stub).
- **A/B comparison later**: the same task with and without the plugin, comparing tokens and context size.
- Critical review: `1000_ticket_review.md` (verdict "change direction"); its findings on cache cost (durable
  commit is not cache-neutral in Hermes) and protection rules (running turn must be foldable) are taken into 1010.
- **Block IDs are unique for the whole computer**: allocated from one machine-wide SQLite database
  (default `~/.local/share/lynx_blocks/lynx_blocks.db`, `LYNX_BLOCKS_DB` overrides), shared by all sessions,
  Hermes profiles and `HERMES_HOME`s.
- **Block storage**: every block is a read-only Markdown file `blocks/<ID>.md` with only its content (no
  header); the SQLite database holds IDs, metadata, references and logs, no content. So the blocks can later be indexed with lynx_index
  like any other files.
- **Engine state**: the SQLite database is the only source of truth; engine instances keep no context state.
- Implementation: ticket 1010 (Hermes plugin `lynx_blocks`), split into 1011-1018.

## Related Tickets
- Blocks: none
- Blocked by: none
- Related: 1001 (sub-ticket: harness survey), 1002 (sub-ticket: Hermes auto-compaction), 1003 (sub-ticket: opencode auto-compaction), 1010 (Hermes plugin implementation)
