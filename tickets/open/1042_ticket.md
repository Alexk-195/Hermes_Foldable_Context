# Ticket 1042: Switch the dev Hermes to Inkling 2 Small / Prime Intellect / flex

Sub-ticket of 1040, after 1041.

## Tasks
- Verify the open points of 1040 (slug, Prime Intellect endpoint, tool calling, context length, flex
  price) via the public OpenRouter API; write the findings into the result.
- Back up `/home/mint/.hermes_dev/config.yaml` (`config.yaml.bak_1042`), then set:
  - `model.default: <slug of Inkling 2 Small>`, `model.provider: openrouter`,
  - `provider_routing` (per model if possible): `only: [<prime intellect endpoint>]` or `order` with
    fallbacks off, so no other provider serves the requests,
  - `agent.service_tier: flex`,
  - reasoning as supported by the model (today medium for gpt-6-luna).
  Check the lynx_blocks compaction settings against the new context length.
- Restart the dev Hermes in the tmux session `hermes` (only the dev instance, check
  `/proc/<pid>/environ` before killing anything), resume the session, run a short smoke test: one turn
  with a tool call and one `context_ops` call.
- Check with the OpenRouter activity / generation endpoint that the requests were served by Prime
  Intellect with tier flex.

## Acceptance Criteria
- [ ] Dev Hermes runs on Inkling 2 Small via Prime Intellect with flex, verified on the provider side
- [ ] Tool calls and `context_ops` work with this model
- [ ] Config backup exists, change documented in the result
