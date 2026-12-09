# Ticket 1110 Result

SRC, a new op of `context_ops`, searches all stored blocks (leaf, fold, summary, abstract) with SQLite FTS5 and returns up to
`search.max_hits` ranked hits with ID, kind/state, size, session, summary, match snippet and a load hint. Not committed.
Two user decisions arrived during the work and replace the "Forget wins" rule of the ticket (see "Decisions").

## Changes Made
- `hermes_plugin/lynx_blocks/tree_store.py`: contentless FTS5 table `blocks_fts` (created `IF NOT EXISTS` in `_init_schema`, no trigger,
  not in `TABLES`); `Store.index_text` (called from `_Tx.new_block`, same transaction as the block write; failures logged, never fail
  the write), `index_pending(budget)` (backfill), `unindexed_count()`; `fts` flag when SQLite has no FTS5.
- `hermes_plugin/lynx_blocks/search.py` (new): query building, AND then OR fallback, tiered ranking, hit lines, snippets.
- `ops_parser.py`: `SrcOp`, `SRC [s=here|all] <query>` (alias SEARCH), query <= 200 chars, <= 3 SRC lines per call.
- `tree_ops.py`: SRC handler (read only: no frontier snapshot, no state change, an `ops` row with code `SRC`, query in `raw`,
  "N hits" in `reason`), backfill before the transaction, `readable()` no longer refuses `u=`-dropped blocks, DRP result text.
- `context_ops_tool.py`: schema description (SRC line, DRP hint), `EngineConfig.search_max_hits/search_summary_chars`.
  `settings.py`: `search.max_hits` (10), `search.summary_chars` (300), env `LYNX_BLOCKS_SEARCH_MAX_HITS/_SUMMARY_CHARS`.
  `config.example.yaml`, `CONTRIBUTING.md`: settings listed.
- `engine.py`: `SYSTEM_PROMPT_BLOCK` says "SRC searches all stored blocks, also folded and dropped ones" (stable text).
- `notices.py`: syntax-reminder wording for DRP/u=. `docs/paper/lynx_blocks.tex`: SRC row and paragraph, DRP wording (PDF not rebuilt).
- Tests: new `tests/test_search.py` (24 tests); adapted `test_tree_ops.py`, `test_emergency_summaries.py` (1024 headline-note tests
  now assert "no trace"), `test_context_ops_tool.py` (schema length limit 1450 -> 1700: SRC and the DRP hint add about 215 characters).
- `tickets/open/1110_ticket.md`: Rules, Tests updated for the decisions below.

## Decisions (design)
- **Tokenizer:** `porter unicode61 remove_diacritics 2`. unicode61 treats `_` as a separator, so `context_ops` is indexed as
  `context`, `ops`; the query token `context_ops` is quoted and becomes the phrase "context ops": the whole name and its parts
  (`ops`, `fold`, `request` of `fold_for_request`) are findable. Diacritics are folded (German), porter stems English.
  Side effect: the phrase also matches stemmed text ("contexts ops"), and bm25 prefers short documents. So the candidates (up to 200)
  are re-ranked in three tiers before bm25: literal phrase in the text, all words literally, otherwise. An exact identifier ranks first.
- **Index:** contentless (`content=''`, rowid = block id, text stays in the block files). FTS5 `snippet()` returns NULL on contentless
  tables, so the snippet is computed by running the real `snippet()` on a throw-away in-memory FTS5 table (same tokenizer, same MATCH)
  that holds the text of each returned hit. An abstract hit is shown as its leaf with the abstract as summary.
- **Migration (safe for the live dev DB):** additive and idempotent: only `CREATE VIRTUAL TABLE IF NOT EXISTS` at open (no data
  work, no long lock). The index is its own progress record (blocks with a file but no rowid in `blocks_fts`), so the backfill is
  resumable. The first SRC call indexes older blocks before its transaction, newest first, files read outside any transaction,
  one short write transaction per about 400k characters, time budget 3 s; if blocks remain the result says so. New blocks
  are indexed when written. Unreadable files are skipped, not retried in the process. No FTS5 -> SRC is rejected with a reason.
- **Query:** plain words are each quoted, joined with AND; OR retry announced in the result (`(OR)` also in `ops.reason`). A query with a
  `"` or `word*` is passed through; invalid syntax is a rejected line ("invalid search syntax (...)"), never an exception.
- **Cross-session LOD:** already worked (LOD only requires that the ID exists); a test covers the round trip (kind `loaded`, edge `loaded_from`).
- Hit marks: `(in context)` if in this session's frontier, else `(LOD B-x to load)`, for a `u=`-dropped block
  `(dropped on user request; LOD B-x to load)`.

## Decisions by the user during the work (replace "Forget wins")
1. DRP (also with `u=`) only removes from the context: SRC returns `u=`-dropped blocks, text may appear in snippets.
2. `u=` is only a record of who asked: LOD loads such blocks by ID (SUM `c=` may read them), the `readable()` ban is gone.
3. Every DRP leaves no trace in the context: the ticket-1024 hidden-headlines note is removed (`hidden_note`/`HIDDEN_LISTED`
   deleted); the DRP result is `dropped B-x,B-y (loadable by ID, findable with SRC)` (a count above 12 IDs). The schema hint:
   "To keep only a result: write it first (your reply or a FLD stub), then DRP the rest."

## Testing
- Full suite: `scripts/run_tests.sh .../lynx_blocks/tests` -> 26 files, 438 passed, 0 failed, 11 skipped.
- test_search.py covers: indexing on write (loaded copies not indexed), migration of an old DB (batches, budget 0, resumable, idempotent,
  lazy on first SRC, unreadable file), AND/OR, invalid syntax (6 cases), syntax characters in plain words, pass-through
  (phrase, prefix), limits (200 chars, 3 lines, scope), `s=here`, exact identifier first, hit line (summary sources, snippet, marks),
  `max_hits`, `u=`-dropped hit is returned, marked and loadable, LOD round trip across sessions, `ops` log and unchanged frontier,
  tool result through `run_context_ops`, settings. The "no trace" tests for DRP (with and without `u=`, stub and leaves) are in
  test_emergency_summaries.py.

## Probe on a copy of the dev DB
Copy made with sqlite3 `.backup` (original opened read-only, never written) plus a copy of `lynx_blocks.blocks/`, in the scratchpad.
2026 blocks, 2023 unindexed. **Migration: 2023 blocks indexed in 0.26 s.** Each query took 3-17 ms. Result lines (shortened with `...`
here only for the file; hit lines are one line each in the real result):

```
SRC "wezterm" (all sessions): showing 10 of 200+
B-1HWM  leaf/folded  2.4k chars  here 2026-12-09  terminal cd ~/evo970/wezterm && cargo build --release -p wezterm-mux-server 2>&1 | tail -30: Compiling wezterm-version v0.1.0 (...) (2.4k chars, 1 line)  | match: {"output": "Compiling «wezterm»-version v0.1.0 (/home/mint/evo970/«wezterm»/«wezterm»...  (LOD B-1HWM to load)
B-1JH9  leaf/visible  2.4k chars  other 2026-12-09  terminal cd ~/evo970/wezterm && cargo build ... (same text, other session)  (LOD B-1JH9 to load)
...
SRC "emergency fold" (all sessions): showing 10 of 104
B-1F8Z  leaf/visible  6.0k chars  other 2026-12-09  Block is a write_file tool call creating the complete hand-written SVG 1.1 file /home/mint/lynx_agent/docs/figures/fig3_fill_thresholds.svg. Header comment: "Figure 3: ... emergency fold" ...  | match: ...«emergency» «fold»", keywords include lynx_blocks, cl...  (LOD B-1F8Z to load)
B-182J  leaf/folded  8.0k chars  other 2026-12-08  The block is the result report for Ticket 1024 ... emergency compressions are now summaries ...  | match: ...It describes work on "«emergency» «folds»" in the Lynx agent / Hermes plugin...  (LOD B-182J to load)
...
SRC "PyYAML" (all sessions): showing 10 of 84
B-12C4  leaf/visible  2.4k chars  other 2026-12-08  read_file /home/mint/lynx_agent/tickets/open/1050_ticket.md: 1|# Ticket 1050: Settings file needs PyYAML; drop the stdlib YAML fallback parser (2.4k chars, 1 line)  | match: ...Settings file needs «PyYAML»; drop the stdlib YAML fallback parser\n2|\n3...  (LOD B-12C4 to load)
B-14T5  leaf/visible  2.4k chars  other 2026-12-08  (same, other session)  (LOD B-14T5 to load)
...
```
Extra: `context_ops` -> 10 of 195+, `s=here fold_for_request` -> "no hits" (that session has none). Dev DB copies of the same
conversation exist in several sessions, so many hits appear twice (one per session).

## Notes / uncertain
- Hits are leaves of tool results mostly; the headline of a leaf without abstract is long (tool, argument, first line) and is cut to `summary_chars`.
- "N of M" shows `M+` when the 200-candidate pool is full. Hits are not deduplicated across sessions (same text in a branch copy appears twice).
- `ops.reason` of a DRP is now non-empty (`dropped ...`); watch_ops shows it. The DRP result names the dropped IDs by design.
- The tool description grew from 1412 to about 1630 characters; the test limit was raised to 1700.
- Index backfill budget (3 s) and batch size are constants, not settings. The index is not covered by the append-only trigger (derived data).
- The paper still contains the historical remark about 1026 (DRP without `u=` stays loadable); unchanged on purpose.
