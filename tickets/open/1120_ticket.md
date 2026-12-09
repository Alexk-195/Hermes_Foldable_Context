# Ticket 1120: SRC: keyword search with an optional time range

## Goal

The model can narrow a block search (SRC, ticket 1110) by time, not only by keywords. Typical
need: "what did we do about wezterm last week" or "blocks from today". Today SRC answers only
"how relevant", never "when".

## Interface

Extend the existing `SRC` op, not a new tool. Scope prefix is extended with optional time bounds:

```
SRC [s=here|all] [since <date>] [until <date>] <query>
```

- **Dates:** ISO `YYYY-MM-DD` only. `since 2026-12-01` = blocks created at or after 00:00 local
  time of that day; `until 2026-12-08` = blocks created at or before 23:59:59 local time of that
  day. `since`/`until` may appear in either order, each at most once; both are optional and
  independent of `s=`. Invalid dates (wrong format, since > until) are a rejected line with a
  reason, never an exception.
- **Query:** unchanged (plain words AND, OR fallback, `"phrase"`/`prefix*` pass-through). An
  empty query with at least one time bound is allowed and lists the newest blocks in the range
  (ranked by recency, not bm25); a completely empty SRC stays rejected as today.
- **Filtering happens in SQL** (`blocks.created_at`, indexed range scan) before/while ranking,
  not by post-filtering the bm25 pool — the 200-candidate pool must not starve when the range is
  narrow. If the pool can still fill, keep it; otherwise iterate as today but with the range in
  the WHERE clause.
- **Result:** unchanged hit line format, plus the hit's date is already shown, so no format
  change. The `ops` row logs the bounds (e.g. `s=all since=2026-12-01 until=2026-12-08`) in `raw`.

## Rules

- Read-only, as before: no frontier snapshot, no state change; only an `ops` row.
- Time bounds apply to `created_at` of the block (the time shown in hit lines today), not to file
  mtime and not to the session's activity window.
- `s=here` composes with bounds (both filters AND).
- Dropped-on-user-request blocks are still returned (unchanged from 1110/user decisions).
- Query limit stays 200 characters and 3 SRC lines per call; the added qualifiers count toward
  the 200 characters? No — qualifiers are parsed before the query and do not count against the
  query part, but document the exact grammar in the parser docstring.
- If SQLite has no FTS5, SRC is rejected as today (bounds do not make it work).

## Also update

- `context_ops_tool.py` schema description: one extra clause for the time bounds (keep the
  schema small; watch the length-limit test).
- `engine.py` `SYSTEM_PROMPT_BLOCK`: only if needed to stay accurate; keep stable text otherwise.
- `CONTRIBUTING.md`: document the syntax next to the SRC settings if SRC is described there.
- `docs/paper/lynx_blocks.tex`: one sentence in the SRC paragraph. Do not rebuild the PDF.

## Tests

- Parser: bounds in both orders, either bound alone, with/without `s=`/`s=here`, invalid date,
  since > until, duplicate bound, qualifier-only SRC (allowed), empty SRC (rejected).
- Search: range filters results (blocks before/inside/after range), range composes with AND/OR
  fallback, `s=here` + range, qualifier-only lists newest-first, narrow range does not starve
  the pool, ranking of in-range hits unchanged, `ops` row carries the bounds.
- Full suite stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests`

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave untracked `docs/figures/` and `tickets/open/1090_*` alone.

## Open questions for the implementer

- Whether to also accept relative bounds (`since today`, `since 7d`) — default: no, ISO dates
  only; add later if the model asks for it.
- Whether the date filter should apply to abstract hits via their leaf's `created_at` — default:
  yes, filter on the leaf row (one `blocks` row per block).
