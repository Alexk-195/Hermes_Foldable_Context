# Ticket 1040 Result

Hermes supports `agent.service_tier: flex` on OpenRouter (1041, branch `lynx-blocks` of the dev worktree),
and the dev Hermes runs on Inkling 2 Small via Prime Intellect flex (1042). Billed prices verified:
0.075 $/MT input, 0.015 $/MT cache read, 0.25 $/MT output.

## Changes Made
- 1041: flex tier, OpenRouter gate with endpoint lookup, served-tier cost, docs, tests.
- 1042: dev config switched, smoke test, provider-side verification.

## Testing
See 1041 and 1042 results.

## Notes
The follow-up tickets 1032-1034 are now done by the dev Hermes on this model (doubles as its live test).
