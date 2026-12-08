# Ticket 1001: Survey how easily open-source agent harnesses can adopt hint-based context editing

Sub-ticket of 1000. For each selected harness in the `Lynx_Search_Agents` MCP index, find out how easily the
context-editing idea of ticket 1000 could be built into it. One subagent analyses one harness and writes one
report file.

## The idea to evaluate (short version)

- The context is a list of **blocks** with stable, checkable IDs (Lynx-style UIDs: prefix + Crockford Base32 +
  Luhn mod 32 check character, e.g. `B-7K3Q`). The IDs are rendered from the start so prompt caching stays intact.
- The LLM (or a cleanup agent with a smaller model) emits **short encoded operations**:
  - `FOLD id key "stub"`: move a block to a memory store, leave a one-line stub. The default way to shrink.
  - `REPL id "text"`: replace a block (internally a FOLD, so the original stays recoverable).
  - `LOAD key`: insert a memory entry (or a Lynx `F-`/`C-` file or chunk) as a new block.
  - `DROP id by <user-block-id>`: remove completely, only when a user message asks for it.
- Operations are **collected in a queue** and applied in a batch when the context reaches a threshold, especially
  when they touch blocks early in the context (one cache miss instead of many).
- Cleanup is **triggered from outside** (by the harness, on token count), not on every turn, so the main LLM does
  not have to think about it. Cleanup may be delegated to a smaller model.
- The operation block is stripped from the assistant message before that message is appended to the history.
- System prompt, user requirements and the last 1-2 turns are protected.
- Cache hits and misses must be measurable per turn (`cache_read_input_tokens`, `cache_creation_input_tokens`).

## What to analyse per harness

Answer each point with concrete evidence: file path, line range and Lynx UID (`F-...`/`C-...`). If something does
not exist, say so explicitly.

1. **Context assembly**: Where is the message list built before each LLM call? Is there a single choke point
   where the whole context passes through? What is the data model (messages, parts, tool results)?
2. **Existing context management**: compaction, summarization, pruning, truncation of tool output. What triggers
   it (token threshold, manual command), which model does it, what is kept, how is it stored?
3. **Response post-processing**: Is there a place where the assistant response can be parsed and changed (strip an
   op block) before it is stored in the history? Streaming implications?
4. **Message identity**: Do messages or parts have stable IDs? Could a short checkable block ID be attached and
   rendered into the prompt without breaking anything (UI, persistence, provider format)?
5. **Prompt caching**: How are cache breakpoints set (Anthropic `cache_control`, others)? Are cache usage numbers
   read and logged or stored? What would a mid-context edit do to caching?
6. **Token counting and triggers**: Is the context size tracked? Is there a hook or event on which an external
   cleanup trigger could fire?
7. **Memory / storage**: Is there a session store, memory feature or database where folded blocks could live?
   Can external retrieval (e.g. an MCP server like Lynx) be used to reload content?
8. **Secondary model / subagents**: Can the harness call a cheaper model or a subagent for a side task like
   cleanup?
9. **Protected parts**: Can system prompt, user messages and recent turns be told apart reliably?
10. **Extension mechanism**: Can the feature be built as a plugin, hook, extension or MCP server, or does it
    need a fork with core changes?
11. **Effort estimate**: list the integration points, a rough size (lines of code), main risks, and a rating
    from 1 (trivial) to 5 (very hard), with a one-paragraph justification.

## Output

One file per harness: `tickets/open/1001_ticket_<harness>.md` (`<harness>` = the Lynx source name, e.g.
`opencode`). Structure:

```
# 1001 analysis: <harness>
## Summary            (3-5 sentences, rating 1-5, plugin vs. fork)
## 1. Context assembly
... one section per point above ...
## 11. Effort estimate
## Key files          (table: path | lines | UID | role)
```

Keep it factual and compact (about 150-300 lines). No code changes in this project.

## Harnesses

Selected from the Lynx index: see the result file for the final list and a comparison table.

## Acceptance Criteria
- [x] One analysis file per selected harness, following the structure above, with file/line evidence
- [x] Comparison table in `1001_ticket_result.md`: harness, rating, plugin vs. fork, best integration point
- [x] Recommendation which harness is the best base for the prototype of ticket 1000

## Notes
Use the `Lynx_Search_Agents` MCP tools (`search`, `search_by_element`, `read_outline`, `read_file_lines`), with
`source=<harness>`. Read the lynx-search skill first.

## Related Tickets
- Blocks: none
- Blocked by: none
- Related: 1000 (parent)
