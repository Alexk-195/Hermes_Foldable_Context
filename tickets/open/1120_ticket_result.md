# Ticket 1120 Result

## Summary

SRC now accepts optional time bounds and can run as a pure "newest blocks" listing.
Both are fields on the SRC line, placed before the query:

    SRC [s=here|all] [since=<when>] [until=<when>] <query>

`<when>` is `YYYY-MM-DD` (whole local day, from 00:00 to 23:59:59), `today`, `yesterday`,
or `<n>h|<n>d|<n>w` (a number of hours/days/weeks back from now). All resolution happens
at the blocks plugin process, in the local time zone, when the op is parsed.

Bounds are applied as SQL parameters on the files' creation time; they never slice the
bm25 pool after the fact. An empty query with bounds is the listing mode (newest first,
capped by `search.max_hits`, no snippet because there is no match). The result text
always starts with `now: <YYYY-MM-DD HH:MM> (<tz>)`; with bounds it also shows the
resolved `range: <since> .. <until>` (open ends: `start` / `now`). The ops log `reason`
carries `range: X .. Y` next to the hit count.

## Changes

Files changed:
- `hermes_plugin/lynx_blocks/ops_parser.py` — `SrcOp` gained `since`/`until` (epoch
  seconds, resolved at parse time) plus the raw `<when>` strings; new `_SRC_FIELD`
  (fields-first key=value grammar, any order, duplicates rejected), `_resolve_when()`
  (`YYYY-MM-DD` = whole local day; `<n>h/d/w` = now - n*3600/86400/604800), and the
  SRC branch of `parse_ops` rewritten as the fields-first loop. Completely empty query
  without bounds is still rejected; an empty query with at least one bound parses into
  listing mode instead of an error. 200-character limit applies to the query only, not
  to the fields. `"SRC until="` (empty value) is a line error; a `since=`/`until=` after
  the query is part of the query text, as documented.
- `hermes_plugin/lynx_blocks/search.py` — `run_search(..., now=None)`; the bounds are
  `AND`ed into the FTS5 `MATCH` statement as
  `CASE WHEN b.kind = 'abstract' THEN COALESCE(leaf.created_at, b.created_at) ELSE b.created_at END >= ?`
  (LEFT JOIN to the `abstract_of` edge and the leaf, so an abstract hit is bounded by
  the leaf it summarises; a fold is bounded by its own fold time, as the ticket documents).
  `LIMIT POOL` applies after the filter. Empty query + bounds short-circuits into the
  listing query (`kind IN ('leaf','fold','summary')`, own `created_at`, `ORDER BY id DESC`,
  `LIMIT max_hits`). New first line `now: <YYYY-MM-DD HH:MM> (<tz>)  range: <s> .. <u>`;
  the `reason` carries the same resolved bounds. Shared `_render_hit()` used by both
  modes; listing lines are summary-only (no snippet).
- `hermes_plugin/lynx_blocks/tree_ops.py` — `now=` accepted on `apply_ops` and threaded
  into the `SRC` handler (used for the `now:` line).
- `hermes_plugin/lynx_blocks/context_ops_tool.py` — tool schema description SRC line:
  `[since=7d] [until=YYYY-MM-DD]` with `<when>` grammar; description still under the
  1700-character limit asserted by `test_context_ops_tool.py` (schema mentions the
  fields, example: `SRC since=7d wezterm`).
- `hermes_plugin/lynx_blocks/tests/test_search.py` — new "time range (ticket 1120)"
  section: fixed-clock/TZ tests (`utc_clock` fixture, `NOW` = 2026-12-05 12:00 UTC);
  parse tests (order, duplicates, invalid dates/units, `until=` empty, `s=` values,
  200-char query-only limit, listing vs. empty-SRC rejection); filter/ranking/whole-day
  boundary; abstract-uses-leaf-time; fold-uses-fold-time; listing mode (newest first,
  loaded/abstract excluded, capped by `search.max_hits`, `s=here` scoping);
  `since=7d` does not starve the 200-candidate pool with 210 old + 2 new matches;
  ops-log `reason` carries the resolved bounds.
- `CONTRIBUTING.md` — settings-table rows for `search.max_hits`/`search.summary_chars`
  now mention tickets 1110+1120 and the listing-cap; new "SRC syntax (ticket 1120)"
  paragraph after the ops table (fields, `<when>` values, listing mode, fold/abstract
  times).
- `docs/paper/lynx_blocks.tex` — one sentence about the SRC bounds and listing mode in
  the SRC paragraph (PDF not rebuilt).

## Grammar (as documented in the parser docstring)

    SRC [s=here|all] [since=<when>] [until=<when>] <query>

`<when>` := YYYY-MM-DD   (whole local day: 00:00 to 23:59:59)
          | today        (whole local day)
          | yesterday    (whole local day)
          | <n>h | <n>d | <n>w   (n hours/days/weeks before now)

Fields may appear in any order, duplicates are rejected, and fields are resolved before
the query text. `s=here` restricts to the current session, `s=all` (default) searches all
sessions. The 200-character limit applies to the query only. An empty query with bounds
lists the newest blocks (`ORDER BY id DESC`) capped by `search.max_hits`; a completely
empty SRC (no fields at all) is rejected as before. Local time zone of the plugin process.
Exact-identifier tier still ranks first; AND is tried before OR; the FTS5 pool of 200
candidates is applied after the time filter.

Example output (both real, from a scratch database built for this ticket):

    $ context_ops
    ops: SRC since=7d wezterm
    now: 2026-12-09 10:13 (UTC)  range: 2026-12-02 10:13 .. now
    SRC "wezterm" (all sessions): 2 hits
    B-1Y  leaf/visible  35 chars  here 2026-12-09  user: wezterm config backup for the fleet  | match: «wezterm» config backup for the fleet  (in context)
    B-2W  leaf/visible  34 chars  here 2026-12-09  user: wezterm config tweak: tab bar font  | match: «wezterm» config tweak: tab bar font  (in context)
    Load a hit with `LOD B-x` (`B-x:<from>-<to>` for lines); hits marked (in context) are already there.
    reason: 2 hits range: 2026-12-02 10:13 .. now

    $ context_ops
    ops: SRC since=7d
    now: 2026-12-09 10:13 (UTC)  range: 2026-12-02 10:13 .. now
    SRC (newest first, all sessions): 2 hits
    B-2W  leaf/visible  34 chars  here 2026-12-09  user: wezterm config tweak: tab bar font  (in context)
    B-1Y  leaf/visible  35 chars  here 2026-12-09  user: wezterm config backup for the fleet  (in context)
    Load a hit with `LOD B-x` (`B-x:<from>-<to>` for lines); hits marked (in context) are already there.
    reason: 2 hits range: 2026-12-02 10:13 .. now

## Testing

lynx_blocks suite (with a temporary HERMES_HOME):

    scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q
    => Summary: 26 files, 446 tests passed, 0 failed, 11 skipped (100% complete) in 44.9s (12 workers)

The pure-repo `python3 -m pytest -q` does not work here (python3 has no pytest); the
Hermes test-environment venv (per CONTRIBUTING.md) is what runs the lynx_blocks tests.

Not done / notes:
- Paper PDF not rebuilt; only the .tex SRC paragraph gained the sentence.
- Fold time (not leaf time) is used for fold hits, as the ticket documents.
- The `now:` line is always present (no opt-out); existing tests that asserted the old
  first line were updated, not worked around.
- Nothing committed; review is the reviewer's call.

## Review fixes (reviewer)

Review found four issues, all fixed in `ops_parser.py` and `tests/test_search.py`:
- DST: the day end (`until=today|yesterday|<date>`) is now the next local midnight minus 1 ms
  (`_day_end`), not start + 86399.999999; it is correct on 23h/25h days. New test
  `test_until_day_end_on_dst_days` (Europe/Berlin; 2026-03-29, 2026-10-25, 2026-12-05).
- Epsilon is `.999` as specified (was `.999999`).
- 1110 regression: a query starting with a single-letter `x=` word (e.g. `SRC c=5`) is query
  text again; only s/since/until are fields.
- Test pins that fields after the query are query text (`SRC wezterm since=7d`).
  The note in the tool description was skipped: it would exceed the 1700-char limit.

Suite: 447 passed, 11 skipped (Hermes test venv, PYTHONPATH=/home/mint/hermes_dev).
