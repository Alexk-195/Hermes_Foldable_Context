# Ticket 1150: Context dashboard and /blocks controls

## Goal

Provide an optional browser dashboard for visualizing lynx_blocks context, plus explicit `/blocks` controls for the dashboard and for testing context cleanup.

The work is split into ordered sub-tickets: implement the dashboard and its start/stop controls first, then extend `/blocks` with statistics and a manual cleanup request.

## Sub-tickets

| Ticket | Title | Depends on |
|---|---|---|
| 1160 | Optional context dashboard and dashboard_on/off commands | — |
| 1170 | `/blocks` statistics and manual cleanup request | 1160 |

## Shared rules

- Dashboard reads only the selected session's current frontier and recent operations; it never mutates lynx_blocks data.
- Load all frontier rows into the document so the browser's native find works. No app search, pagination, lazy loading or virtualization.
- Fetch dashboard data only at page load and on explicit Refresh clicks; no polling or push updates.
- `/blocks cleanup` is a manual test trigger only. It must be an explicit user invocation and must not alter the normal threshold/rearm behavior.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` untouched.
- Related: #1034 (`watch_ops.py`), #1033 (per-database block files), #1016 (session-scoped trees).
