# Ticket 1042: Switch the dev Hermes to Inkling 2 Small / Prime Intellect / flex

Sub-ticket of 1040, after 1041. Research and prices: see 1040.

## Target config (`/home/mint/.hermes_dev/config.yaml`)
Back up first: `config.yaml.bak_1042`.

```yaml
model:
  default: thinkingmachines/inkling-2-small
  provider: openrouter
  context_length: 131072        # cap the 1M window so the lynx_blocks lines work (see 1040)
agent:
  service_tier: flex            # needs 1041
  reasoning_effort: medium      # Inkling: reasoning mandatory, no "none"; key name as Hermes uses it today
provider_routing:
  models:
    thinkingmachines/inkling-2-small:
      only: [primeintellect]    # provider pinned; with service_tier flex OpenRouter picks primeintellect/flex
```

Check before writing: the exact config keys Hermes uses for reasoning effort and per-model routing
(`resolve_per_model_provider_routing`, spelling-tolerant), and whether `only: [primeintellect/flex]`
is needed in addition (it pins the endpoint even if `service_tier` were dropped; the user wants
`service_tier` set explicitly, so keep `service_tier` as the main switch).

## Tasks
- Apply the config above; keep the lynx_blocks settings, check `cleanup_fraction`/`emergency_fraction`
  and `emergency.chunk_tokens` against the 128k window.
- Restart only the dev Hermes in the tmux session `hermes` (check `/proc/<pid>/environ` has
  `HERMES_HOME=/home/mint/.hermes_dev` before killing anything), resume the session (`-c`).
- Smoke test: one turn with a normal tool call, one `context_ops` call (e.g. `FLD` of an old block).
- Verify on the provider side, via OpenRouter `GET /api/v1/generation?id=<id>` (needs the API key from the
  dev `.env`; never print the key):
  - provider `PrimeIntellect`, served `service_tier: "flex"`,
  - billed cost vs. tokens: input 0.075 $/MT, output 0.25 $/MT, cache read 0.015 $/MT.
  Report any difference to the user before longer runs.
- Note in the result: latency per turn compared to gpt-6-luna, any capacity errors and retries, whether the
  model uses `context_ops` sensibly (it is a smaller model: watch for invalid ops and echoed IDs).

## Acceptance Criteria
- [ ] Requests served by PrimeIntellect with `service_tier: flex`, verified via the generation endpoint
- [ ] Billed price matches 0.075 / 0.25 / 0.015 $/MT (or the difference is reported)
- [ ] Tool calls and `context_ops` work with this model
- [ ] Config backup exists; change and observations documented in the result
