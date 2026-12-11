# Ticket 1210: Dashboard search view for block IDs and text

## Goal

Add a third dashboard view for finding stored blocks by ID or text, with full block details shown in the existing detail pane at the bottom when a result is selected.

## Interface

- Add a third side-by-side view, `Search`, beside `Current context blocks` and `Newest operations`. It contains a search input, a Search button, and a scrollable results list. Keep the existing full-width detail pane below the views.
- Submit on Enter or Search-button click only. Do not search on each keystroke, on session-selector changes, or automatically. Display validation errors and empty-result status in the Search view.
- Trim the submitted input, then dispatch by prefix:
  - If it starts with `B-`, treat it as one exact block-ID lookup. Validate it with the existing block-ID codec and look it up across stored blocks, not only the selected session's current frontier. A malformed or unknown ID is reported as such and is never reinterpreted as text.
  - Otherwise, treat the input as the body of an `SRC` operation (the user does not type the `SRC` command). Use the existing parser and search semantics, including `s=here|all`, `since=` / `until=`, quoted phrases, prefix syntax, AND/OR fallback, time-only listing mode, query limits, ranking, and configured `search.max_hits` / `search.summary_chars`. `s=here` refers to the session currently selected in the dashboard; the default scope remains all sessions, as in `SRC`.
- Show search hits as selectable rows with the block ID, kind/state, size, session/date, summary and match snippet where applicable. Preserve `SRC` status information such as OR fallback, resolved time range, and a warning when blocks are not yet indexed.
- Clicking a hit loads that block's full content and relevant metadata (session, kind/state, role, timestamp and dropped/in-context status where available) into the bottom detail pane. The clicked row is selected/highlighted. Use the existing safe text-rendering approach; never interpret block or query text as HTML.
- The block-ID lookup result is also selectable and opens the same full detail view. Searching or selecting a result does not change the dashboard's selected session or URL.

## Rules

- Reuse the parser and shared `SRC` search implementation; do not create a second ranking/query implementation. If the viewer needs structured hits, factor a shared result representation while preserving the existing `context_ops` SRC output and behavior.
- Keep dashboard access read-only (loopback by default; `viewer.host`, e.g. `0.0.0.0`, is the owner's deliberate override, do not remove it): use GET routes, SQLite `mode=ro` / `query_only`, and immutable block files. Search and detail requests must not write an `ops` row, change the frontier, migrate the schema, or backfill/change the FTS index. If indexed blocks are pending, report the pending count rather than indexing them from the dashboard.
- Keep the existing current-frontier view fully loaded and preserve its session selector, initial-load/Refresh behavior and ticket #1200 session URLs. Search runs only on explicit submit; a detail request occurs only after the user clicks a hit. Do not add polling, push, pagination or automatic fetching.
- This ticket is an explicit narrow exception to #1150's prohibition on app search and lazy loading: it adds this dedicated search view and click-triggered detail loading only for search results. It does not change how current-frontier blocks are loaded.

## Also update

- `hermes_plugin/lynx_blocks/viewer.py`: search view, safe read-only search/block-detail route(s), and result selection in the existing detail pane.
- Add focused tests under `hermes_plugin/lynx_blocks/tests/` for dispatch, SRC equivalence, read-only behavior, and result-to-detail selection.
- `hermes_plugin/lynx_blocks/README.md`: document the Search view, ID-versus-text dispatch, explicit submit behavior, and detail-on-click behavior.

## Tests

- A valid `B-` ID returns exactly that stored block, including a folded, dropped or cross-session block; clicking it displays its complete content and metadata. Invalid and unknown IDs show clear errors and never fall through to text search.
- Non-`B-` input produces the same ordered hit IDs and SRC semantics as the context operation for equivalent input, including default/all and `s=here` scope, time bounds, phrase/prefix syntax, AND/OR fallback, configured limits, summaries/snippets and pending-index warning.
- Search results are shown in the third view; clicking each result loads the matching full block in the bottom detail pane without mixing sessions or changing the URL/selected session.
- Typing does not issue a request; Enter and the Search button each issue exactly one search request. Changing the session selector alone does not search; selecting a hit issues only its detail request. No timer or background fetch is introduced.
- Search and detail requests leave schema, rows, frontier, journal mode, FTS index and block files unchanged, and do not add `SRC` rows to `ops`.
- Existing dashboard, session-URL and `context_ops` SRC tests remain green; `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit unless explicitly requested.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Do not stage or alter the pre-existing staged/unstaged worktree changes. Leave `fable_review.md` and tickets #1150–#1200 untouched.

## Related tickets

- #1150 (dashboard shared rules)
- #1160 (dashboard layout and read-only data)
- #1110 and #1120 (SRC search semantics)
- #1190 (dashboard result/detail styling)
- #1200 (session-specific dashboard URLs)
