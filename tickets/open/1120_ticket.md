# Ticket 1120: SRC: keyword search with an optional time range

## Goal

The model can narrow a block search (SRC, ticket 1110) by time, not only by keywords. Typical needs are
"what did we do about wezterm last week" or "blocks from today". Today SRC answers only "how relevant",
never "when".

## Interface

Extend the existing `SRC` op; do not add a new tool. The time bounds are fields in the same `key=value`
form as `s=`, `u=`, `r=` and `c=`, and they use the existing field parsing in `ops_parser.py`:

```
SRC [s=here|all] [since=<when>] [until=<when>] [<query>]
```

- **Fields:**
  - They come before the query, in any order, each at most once, and each is optional.
  - A word without `=`, such as `since` in `SRC since when does wezterm crash`, is part of the query and
    never a field.
- **`<when>`:**
  - an absolute date `YYYY-MM-DD`;
  - or a relative value, computed by the plugin from the real current time:
    - `today` and `yesterday`;
    - `<n>h`, `<n>d` or `<n>w` (hours, days, weeks back from now, for example `since=7d`).
- **Day bounds:** an absolute or day value (`2026-12-01`, `today`, `yesterday`) means:
  - for `since`: the start of that day, 00:00;
  - for `until`: the end of that day, 23:59:59.999.

  Relative values in `h`/`d`/`w` are points in time: `since=7d` means now minus 7 × 24 h.
- **Time zone:** local time is the time zone of the process the plugin runs in. Tests fix it, for example
  with `TZ` and `time.tzset()`, or by injecting a clock or time zone.
- **Invalid input:** a wrong format, `since` after `until`, a duplicate field or an unknown value is a
  rejected line with a reason, never an exception.
- **Query:** unchanged: plain words joined with AND, OR fallback, `"phrase"` and `prefix*` passed through.
  - An empty query with at least one time bound is allowed. It lists the newest blocks in the range,
    newest first (`ORDER BY id DESC`; block IDs grow with time), instead of ranking them by bm25.
    Listing is capped by `search.max_hits` like a normal search, and hit lines carry the summary
    only, with no match snippet (there is no query to snippet around).
  - A completely empty SRC stays rejected, as today.
- **Result:** the hit line format is unchanged (it already shows the date).
  - Every SRC result, with or without bounds, gets a first line `now: <YYYY-MM-DD HH:MM> (<time zone>)`.
    The model does not reliably know the current date: the system prompt only holds the session start,
    and it is frozen in resumed sessions. This changes the result text of existing SRC calls; tests that
    assert the exact result text must be updated, not worked around.
  - If time bounds were given, the line also shows them resolved to absolute times, for example
    `range: 2026-12-02 10:15 .. now`.
- **Ops log:** the `ops` row keeps the line as written in `raw` and the resolved bounds in `reason`, next to
  the number of hits.

## Rules

- **Read-only,** as before: no frontier snapshot and no state change, only an `ops` row.
- **Filter in SQL:**
  - The time filter is in the same statement as `MATCH`, as a `WHERE` condition on `blocks.created_at` of
    the matched row.
  - The `LIMIT 200` candidate pool is applied after the filter, so a narrow range cannot starve it. Do not
    filter the bm25 pool afterwards.
  - No new index is needed.
- **Which date counts:**
  - **Leaf:** its own `created_at`.
  - **Abstract:** the `created_at` of the leaf it summarises, its `abstract_of` target. An abstract is
    written later in the background, and the hit already shows the leaf.
  - **Fold or summary block:** its own `created_at`, which is the time it was folded or summarised, not the
    time of the content inside it. This is intended: a fold made today is a fact of today. Document it in
    the tool schema or docstring so the model is not surprised.
- **Listing without a query:**
  - It only lists kinds that are in the search index (`FTS_KINDS`: leaf, fold, summary, abstract). Loaded
    copies are never listed.
  - Abstracts are not listed on their own: they would duplicate their leaf.
- **Unchanged from 1110:**
  - `s=here` combines with the bounds (both filters apply).
  - Blocks dropped on user request are still returned.
- **Limits:** the 200-character limit applies to the query only; the fields do not count. The limit of 3 SRC
  lines per call stays. Document the exact grammar in the parser docstring.
- **No FTS5:** if SQLite has no FTS5, SRC is rejected as today, also with bounds only.

## Also update

- The tool schema description in `context_ops_tool.py`: one short clause for `since=`/`until=` with an
  example such as `SRC since=7d wezterm`. Keep the schema small and watch the length-limit test.
- `SYSTEM_PROMPT_BLOCK` in `engine.py`: change it only if needed to stay accurate, and keep the text stable.
- `CONTRIBUTING.md`: document the syntax next to the SRC settings.
- `docs/paper/lynx_blocks.tex`: one sentence in the SRC paragraph. Do not rebuild the PDF.

## Tests

- **Parser:**
  - bounds in both orders, either bound alone, with and without `s=`;
  - absolute and relative values (`today`, `yesterday`, `2h`, `7d`, `1w`);
  - an invalid date, `since` after `until`, a duplicate field, an unknown unit;
  - `since` without `=` treated as a query word;
  - SRC with bounds only (allowed), an empty SRC (rejected).
- **Search:**
  - the range filters results (blocks before, inside and after the range);
  - the range combines with the AND/OR fallback, and `s=here` with the range;
  - a listing with bounds only is newest first, without loaded copies or abstracts;
  - a narrow range does not starve the pool (many matching blocks outside the range, few inside);
  - the ranking of hits inside the range is unchanged;
  - an abstract hit is filtered by its leaf's date;
  - the `now:` and `range:` lines appear;
  - the `ops` row carries the resolved bounds.
- **Fixed clock and time zone** in all time tests.
- **Full suite** stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests`

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the untracked `docs/figures/` and `tickets/open/1090_*` alone.
- Fill in `tickets/open/1120_ticket_result.md`: changed files, exact grammar, example result lines, tests.
