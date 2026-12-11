# Ticket 1160: Optional context dashboard and dashboard_on/off commands

Sub-ticket of #1150. Implement this before #1170, which adds statistics and cleanup behavior to `/blocks`.

## Goal

Serve a read-only browser dashboard for the current lynx_blocks context and recent operations. The dashboard can start at plugin startup from config or be explicitly started/stopped with `/blocks` subcommands.

The repository has no existing web UI. `Store` is unsuitable for viewer reads: opening it creates directories, initializes/migrates the schema and changes SQLite journal settings. Block contents are stored in `<db stem>.blocks/`. `scripts/watch_ops.py` demonstrates opening the DB read-only.

## Interface

- Add settings to the existing YAML config:

```yaml
viewer:
  enabled: false
  port: 8765
```

- Bind the server to `127.0.0.1` only. No remote access or authentication in this ticket. Reject Host headers other than `127.0.0.1:<listener-port>` or `localhost:<listener-port>` with HTTP 403 to prevent DNS-rebinding reads.
- If `viewer.enabled` is true, start one server during plugin registration. The plugin's `register(ctx)` is reached through two paths; ensure only one listener is created. Disabled by default.
- Add `/blocks dashboard_on` to start the server and return its URL/status. Add `/blocks dashboard_off` to stop it and confirm. Repeated start/stop calls are idempotent. A bind failure is reported without breaking the context engine.
- Runtime commands do not rewrite the config file. On the next process start, `viewer.enabled` determines the initial server state. This is the proposed default; see Open questions.
- Register `/blocks` via `ctx.register_command("blocks", ...)`; do not collide with built-in `/context`.
- UI layout:
  - Top menu/header with session selector and Refresh button.
  - Two side-by-side scrollable lists: current context blocks on the left, 20 newest non-`REG` operations on the right.
  - One row per block/operation; clicking highlights the row and renders its complete content in a full-width detail pane below both lists.
  - Default session is the latest by activity. Include a selector when multiple sessions exist.
- Put every block in the selected session's current frontier into the document in frontier order. The browser's native find is the only search; no app search field.
- Fetch data on initial page load and only after an explicit Refresh click. Changing the session selection alone must not fetch; the next Refresh fetches the selected session. Do not poll or use push updates.
- Use Python standard-library HTTP support; no new runtime dependency.

## Rules

- All viewer reads use SQLite URI `mode=ro`; never instantiate `Store` from the server. Read immutable block files from the database-specific directory. Escape block and operation content in the UI.
- Do not expose folded/dropped historical blocks as current context; use the latest frontier snapshot. Operation details include full `raw`, `parsed`, result and reason fields.
- Add `viewer.enabled` and `viewer.port` defaults, validation and environment overrides to `settings.py`; document the keys and environment names in `CONTRIBUTING.md` and `config.example.yaml`. Listener settings from config take effect at process startup.

## Also update

- `hermes_plugin/lynx_blocks/README.md`: setup, loopback URL, settings, manual refresh behavior, and dashboard_on/off commands.
- Add focused tests under `hermes_plugin/lynx_blocks/tests/` for settings, dashboard server lifecycle, read-only routes, session selection, full row/detail data, and no automatic refresh/push.

## Tests

- Disabled config starts no server; enabled config starts exactly one server even if `register(ctx)` is called through both plugin paths.
- `/blocks dashboard_on` starts the server, `/blocks dashboard_off` stops it; repeated commands are idempotent. Port conflicts return a clear result and leave engine registration usable.
- Config is unchanged by runtime start/stop commands and controls the initial state after restart.
- Viewer returns all current-frontier blocks in order and the 20 newest non-`REG` operations; selecting either item displays its full detail.
- Data is fetched on page load and explicit Refresh only. Tests prove session change alone sends no request and there is no timer, polling or push channel.
- Non-loopback Host headers are rejected with HTTP 403; no setting or environment override can widen the loopback bind.
- Read-only access leaves DB schema, rows, journal mode and block files unchanged.
- Full plugin suite stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
- `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` untouched.

## Open questions

- Runtime dashboard_on/off commands are temporary; after a process restart, `viewer.enabled` wins. Change this if command state should persist.

## Related tickets

- Parent: #1150
- Related: #1034, #1033, #1016
