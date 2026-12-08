# Ticket 1042 Result

The dev Hermes runs on `thinkingmachines/inkling-2-small` via OpenRouter, served by Prime Intellect with
`service_tier: flex`, verified on the provider side; the billed cost matches the flex prices exactly.

## Changes Made
- `/home/mint/.hermes_dev/config.yaml` (backup `config.yaml.bak_1042`):
  - `model.default: thinkingmachines/inkling-2-small`, `model.context_length: 131072`
  - `agent.service_tier: flex` (needs 1041, now on `lynx-blocks` in `/home/mint/hermes_dev`)
  - `provider_routing.models."thinkingmachines/inkling-2-small".only: [primeintellect]`
  - `agent.reasoning_effort: medium` kept (Inkling supports it; reasoning is mandatory).
- Plugin DB for this phase: `LYNX_BLOCKS_DB=~/.local/share/lynx_blocks/run_1030/lynx_blocks.db` in its own
  directory (see notes).

## Testing
Smoke test in tmux window `hermes:dev`: one `read_file` plus one `context_ops FLD`. The FLD was correctly
rejected (the block is one of the last 3 tool pairs of the running turn); the model reported it correctly
and named the block ID. OpenRouter `GET /api/v1/generation` for the three calls:

| Call | Provider | Tier | Prompt (cached) | Completion | Cost $ | Check |
|---|---|---|---|---|---|---|
| 1 | PrimeIntellect | flex | 15 515 (0) | 89 | 0.001185875 | 15515*0.075 + 89*0.25 per MT = 0.00118588 |
| 2 | PrimeIntellect | flex | 19 402 (15 488) | 161 | 0.00056612 | 3914*0.075 + 15488*0.015 + 161*0.25 = 0.00056612 |
| 3 | PrimeIntellect | flex | 19 669 (19 328) | 257 | 0.000379745 | matches as well |

Prices confirmed: input 0.075 $/MT, cache read 0.015 $/MT, output 0.25 $/MT. Prompt caching works.
Latency 0.7-2.4 s to first token, 2.6-4.0 s generation per call. No capacity errors seen yet.

## Notes
- First smoke attempts failed with "block file .../blocks/B-xxx.md exists already": a new DB placed next to
  the old ones shares the `blocks/` folder, and its low rowids collide with files of `run_1018.db`. This is
  exactly ticket 1033; until then every DB gets its own directory.
- The dev Hermes CLI starts a background dev gateway (`gateway run --idle-exit`) that keeps the code and
  environment of its first start. Restarting only the CLI is not enough after code or env changes: the dev
  gateway must be stopped as well (check `/proc/<pid>/environ` for `HERMES_HOME=/home/mint/.hermes_dev`).
- Mistake of the main agent: one config check ran `run-in-hermes-env` without `HERMES_HOME`, which created
  a dependency install store `~/.hermes/installs/1d82177d1c52fd4c` in the live Hermes home (no config,
  sessions or credentials touched). Reported to the user, left in place.
