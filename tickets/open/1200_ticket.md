# Ticket 1200: Session-specific dashboard URLs

## Goal

Make each dashboard session view directly addressable with a URL, so a link can open the dashboard on the intended session rather than always showing the latest one.

## Interface

- Support `/?session=<session-id>` on the dashboard URL. Decode the parameter safely and load that session on the initial page fetch.
- With no `session` parameter, preserve the current behavior: load the latest active session.
- Keep the URL's `session` parameter in sync with the session whose data is displayed after an explicit Refresh, so the address can be copied and reopened to reproduce that view. Use `history.replaceState`; do not trigger an additional fetch or page navigation just to update the URL.
- Preserve the existing session selector behavior: changing the selection alone does not fetch data. Refresh loads the selected session and updates the URL after a successful response.
- If the requested session is missing or invalid, retain the existing fallback to the latest session; update the URL to the session actually returned by the API.
- Continue to encode the session ID as a query parameter, including IDs containing reserved URL characters.
- When the dashboard is running, bare `/blocks` must print the full, copyable dashboard URL for the calling session, including the encoded `?session=<session-id>` parameter. If no calling session ID is available, print the dashboard root URL.

## Rules

- Keep dashboard reads SQLite read-only and do not change session data selection semantics in `load_data`.
- Keep the existing initial-load and explicit-Refresh-only fetch policy; no polling, push, or automatic fetch on selector change.
- Session URLs must render the same session consistently across its blocks and operations; do not mix payloads from different sessions.

## Also update

- `hermes_plugin/lynx_blocks/viewer.py`: initialize the page from the URL parameter and synchronize it after a successful Refresh.
- `viewer.py`'s `/blocks` status response and `hermes_plugin/lynx_blocks/README.md`: show/document the full session-specific dashboard URL.
- Add focused tests under `hermes_plugin/lynx_blocks/tests/` for initial session selection, fallback behavior, URL encoding/synchronization, and unchanged manual-refresh behavior.

## Tests

- A direct dashboard URL with a valid `session` parameter initially fetches and displays that session, even when another session is newer.
- A URL without the parameter continues to select the latest session; a missing/invalid session falls back to latest and the URL reflects the actual displayed session.
- Session IDs containing URL-reserved characters round-trip correctly.
- Bare `/blocks` with the dashboard running prints a complete URL that opens the calling session; without a session ID it prints the dashboard root URL.
- After selecting another session, no request occurs until Refresh. Refresh fetches that session, updates the URL without navigating or making a second request, and the resulting URL reopens the same session view.
- Existing read-only, session-selection and no-polling tests remain green; `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` and tickets #1150–#1190 untouched.

## Related tickets

- #1150 (dashboard shared rules)
- #1160 (dashboard and session selector)
- #1190 (dashboard detail improvements)
