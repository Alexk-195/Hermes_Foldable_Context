# Ticket 1110: Search memories: full-text search over the blocks

## Goal

The model can search all stored blocks with a full-text search. It gets back a short list of hits, each
with a block ID and a summary, and can then load a hit with `LOD`. Folded, summarised or dropped knowledge
thus stays findable instead of being lost to the model.

## Interface

A new op in the existing `context_ops` tool, not a separate tool. The model already reliably calls
`context_ops` (1080), and one tool keeps the schema small.

```
SRC <query>            search all sessions of this database
SRC s=here <query>     only this session
```

- **Query:** plain words. The plugin turns them into a safe FTS5 query: each token quoted, joined with AND.
  If AND gives no hit, it retries with OR and says so in the result. A user's FTS5 syntax such as `"exact phrase"`
  or `prefix*` may be passed through if it is valid. Invalid syntax is never an exception, only a rejected line
  with a reason.
- **Result,** in the tool result of the call: at most `search.max_hits` hits (default 10), ranked by `bm25`.
  One line per hit:
  `B-xxxx  <kind>/<state>  <size>  <session: here|other, date>  <summary>`
- **Summary,** at most `search.summary_chars` (default 300). Take the first of these that exists:
  1. the block's abstract (1025);
  2. for fold/summary blocks, their own stub or summary text;
  3. the headline (`headlines.first_meaningful_line`).

  Then add an FTS5 `snippet()` around the match, about 12 tokens.
- **What a hit says:**
  - A hit that is already visible in the context in full is marked `(in context)`.
  - A hit that is folded or dropped is marked `(LOD B-xxxx to load)`.
- **Next step:** the result ends with a one-line hint on how to load a hit.

## Rules

- **Forget wins:** never return a block that was dropped with `u=` (a user asked to forget it). This also
  applies to a fold, summary or abstract built from such a block: either exclude it, or show it without the
  forgotten text.
  - The text of a forgotten block must not appear in a snippet.
- **Read-only:** SRC does not change the frontier or any block state. Log it in the `ops` table (code `SRC`,
  the query in `raw`, the number of hits in `reason`) so that `watch_ops.py` shows it.
- **Cross-session hits:** check whether `LOD` can load a block of another session today.
  - If not, extend `LOD` so that it can. It loads a copy into this session (kind `loaded`, edge `loaded_from`),
    as it does for blocks of this session.
  - Forget still wins.
- **Indexing:**
  - Use an FTS5 table in the same database over the text of leaf, fold, summary and abstract blocks. Store the
    block id as rowid; the text itself lives in the block files.
  - Index each block when it is written.
  - A migration fills the index for existing blocks (the dev DB has several thousand). It must be resumable
    and must not block the agent noticeably: in batches, or lazily on the first SRC with a time budget.
  - Tokenizer: `unicode61 remove_diacritics 2` plus `porter` (German and English text, code identifiers).
    Code identifiers such as `context_ops` or `fold_for_request` should be findable by their whole name and by
    their parts. Explain your choice in the result.
- **Limits:** a query of at most 200 characters, and at most 3 SRC lines per call.

## Also update

- The tool schema description in `context_ops_tool.py`: one line for SRC.
- `SYSTEM_PROMPT_BLOCK` in `engine.py`: add "SRC searches all stored blocks, also folded and dropped ones". It
  must stay a stable text.
- `CONTRIBUTING.md`: the settings `search.max_hits` and `search.summary_chars`, with their env names, as the
  other settings are listed.
- `docs/paper/lynx_blocks.tex`: a short paragraph on SRC in the ops section. Do not rebuild the PDF.

## Tests

- Indexing on write and migration of an existing DB.
- AND and OR fallback, and invalid FTS syntax.
- Ranking: an exact identifier match ranks first.
- Forget exclusion, including snippets of folds that contain forgotten blocks.
- `(in context)` marking, and LOD of a hit (also cross-session) with a round trip.
- Logging in `ops`, and that the frontier is unchanged.
- The full run must stay green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests`.
- Also run a read-only probe against a **copy** of the dev DB (`~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`
  with its `.blocks/` directory, copied into a temp dir): migrate it and run 3 queries, for example `wezterm`,
  `emergency fold` and `PyYAML`. Put the result lines and the migration time in the result file. Never
  write to the original.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the untracked `docs/figures/` and `tickets/open/1090_*` alone.
