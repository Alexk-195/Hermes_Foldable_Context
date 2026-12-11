# Ticket 1170: /blocks statistics and manual cleanup request

Sub-ticket of #1150; implement after #1160. Extend the `/blocks` command registered by #1160.

## Goal

Make `/blocks` useful for quick status checks and provide an explicit one-shot cleanup trigger for testing the existing threshold-notice flow.

## Interface

- `/blocks` with no subcommand reports simple statistics for the calling session: current-frontier block count, persisted block count grouped by kind, latest-state counts, and cumulative rendered-context reduction from successful `FLD` operations in approximate kB (sum of positive `fill_before - fill_after` deltas; 1024 rendered characters = 1 KiB). Include the dashboard URL when the dashboard is running; otherwise report its stopped state. If no session/database is available, return a concise no-data response.
- `/blocks cleanup` queues a one-shot user-role request to the calling session asking the agent to clean up its context with `context_ops` (FLD/DRP as appropriate). This is primarily for testing; it is not an automatic threshold change or a cleanup operation applied by the plugin.
- Use the plugin command's session context (`session_key`/`session_id`) to target the calling session, not an arbitrary or globally latest chat.
- Inject via `ctx.inject_message(...)`. This starts/queues an agent turn, so it must fail closed with a clear response unless `plugins.entries.lynx_blocks.allow_gateway_injection: true` is configured. Never change that permission automatically. Report success only when the host accepts the injection.
- Reuse the existing cleanup-notice wording/candidate information from `notices.build_notice` where available, but force this manual test request regardless of the cleanup threshold. Do not write a threshold `notice`/`rearm` row or change normal threshold state. If the usage/window data needed for the full notice is missing, inject a concise generic cleanup request instead.
- The request is one-shot: it is injected only by `/blocks cleanup`; it does not repeat on subsequent model calls unless the user invokes the command again.

## Rules

- Statistics use read-only DB access and report only counts/metadata, never block contents.
- Keep `/blocks dashboard_on` and `/blocks dashboard_off` behavior from #1160 unchanged.
- Keep threshold notices, standing notices, rearming and `context_ops` semantics unchanged.

## Also update

- `hermes_plugin/lynx_blocks/README.md`: document `/blocks`, its folding-reduction statistic, `/blocks cleanup`, the gateway-injection permission and dashboard status/link.
- Add tests under `hermes_plugin/lynx_blocks/tests/` for per-session stats (including cumulative FLD reduction in kB), empty state, server status, denied/allowed injection, exact session targeting, one-shot behavior, and no mutation of threshold notice state.

## Tests

- `/blocks` reports correct frontier count, persisted counts by kind and latest-state counts for the calling session. Its cumulative folding statistic sums only positive `fill_before - fill_after` deltas from successful `FLD` ops, converts rendered characters to KiB at 1024 chars/KiB, and is zero when no folds reduced the context. It includes or omits the URL according to dashboard state.
- A missing session/database returns a concise no-data response without raising.
- `/blocks cleanup` with gateway injection disabled sends nothing and explains the required setting; with permission enabled it injects one user-role request into the invoking session and returns success only if accepted.
- The manual request can be triggered below the threshold, does not add or alter `notices` rows, and does not cause standing notices to repeat it.
- Tests verify no block contents are sent in the `/blocks` statistics response and that existing threshold/rearm tests remain green.
- Full plugin suite stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
- `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` untouched.

## Related tickets

- Parent: #1150
- Dependency: #1160
