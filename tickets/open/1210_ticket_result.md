# Ticket 1210 result: Dashboard search view for block IDs and text

[Summary]
Added a third dashboard view, `Search`, that finds stored blocks by exact `B-` ID or by SRC text and opens the full block in the existing bottom detail pane. It is explicit-submit only and read-only. The ticket is not closed.

## Changes Made
- `hermes_plugin/lynx_blocks/search.py`: factored a structured hit representation out of the hit rendering. `_hit_data` returns the fields, `_hit_line` formats them, and `_render_hit` is unchanged for callers. `run_search` takes an optional `hits=` list that receives the field dicts. The text returned to `context_ops` is byte-identical (existing SRC tests are green).
- `hermes_plugin/lynx_blocks/viewer.py`:
  - `search_blocks(db_path, text, session)` dispatches on the trimmed input. A `B-` prefix means one exact ID lookup across all stored blocks (codec validation, "Unknown block ID" for a missing one, never a text fallback). Anything else becomes `SRC <input>` and goes through `ops_parser.parse_ops` and `search.run_search` with the configured `search.max_hits` / `search.summary_chars`; `s=here` means the dashboard's selected session. Status lines (now/range, OR fallback, the `Note:` about unindexed blocks) are returned next to the hits.
  - `block_detail(db_path, id)` returns the full content plus session, kind/state, role, local time, size, in-context status, dropped-on-user-request and protection.
  - New GET routes `/api/search?q=&session=` and `/api/block?id=`. They go through the existing host check, and POST/PUT/DELETE still return 405.
  - Both use a read-only `Store` view (`mode=ro`, `query_only`; `fts` is set from the presence of the index table). The dashboard never indexes: pending blocks are only counted.
  - Page: a Search section with an input, a Search button, a status line and a result list. A search fires only on Enter in the input or a button click. A hit click does one `/api/block` request, highlights the row and shows the text through `textContent`. The session, URL and `/api/data` handling are untouched; a selected search hit survives Refresh.
- `README.md`: documented the Search view, ID-versus-text dispatch, explicit submit and detail-on-click; adjusted the "no app search" and "manual refresh" sentences.
- Tests:
  - New `tests/test_viewer_search.py` (31 tests): dispatch, ID lookup of folded/dropped/cross-session blocks, invalid/unknown IDs, SRC equivalence with `apply_ops` on a copy of the database (18 query/scope cases, limits, pending-index warning), read-only snapshot checks (schema, rows, journal mode, FTS, block files, no `SRC` ops rows), HTTP routes (405/403), and a node harness against the real server (typing = 0 requests, Enter = 1, button = 1, selector change = 0, each hit click = exactly 1 detail request and the matching block, URL unchanged, no timers).
  - Updated three existing assertions `page.count("fetch(") == 1` to `== 3` (`test_viewer.py`, `test_dashboard_session_url.py`, `test_drp_reason.py`). The ticket explicitly allows these two extra call sites.
  - The DOM stub in `test_dashboard_session_url.py` now creates unknown elements on demand, so the new search elements do not break it.

## Testing
Hermes test venv, `pytest -q hermes_plugin/lynx_blocks/tests`: 492 passed, 14 skipped. The same run with `LYNX_BLOCKS_VIEWER_HOST=0.0.0.0 LYNX_BLOCKS_VIEWER_PORT=8790` exported: 492 passed, 14 skipped. `./context.py` exits 0. Live databases, `~/.hermes` and Hermes were not touched.

## Decisions on open points
- The `B-` prefix is case-sensitive as written in the ticket; `b-12` is treated as text.
- Input over 1000 characters is rejected; the SRC 200-character query limit is enforced by the parser. Newlines are folded to spaces.
- Without a selected session, `s=here` finds nothing and no hit is marked in context.
- Hit rows are neutral grey (hit data carries no role); the detail pane shows the role.
- Parser errors are shown without the "line 1:" prefix.

## Not done / open
- No browser-level (real DOM) test; the page JS is checked in node with a stub DOM.
- The viewer's bind-address behaviour is unchanged (`HOST` stays as it was in `viewer.py`).
