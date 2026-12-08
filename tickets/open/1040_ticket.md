# Ticket 1040: Run the dev Hermes on "Inkling 2 Small" (OpenRouter, provider Prime Intellect, service_tier flex)

The user wants to run the dev Hermes on the model "Inkling 2 Small", served on OpenRouter by the provider
"Prime Intellect" with `service_tier=flex`. Hermes cannot select the flex tier yet, so flex is added to
Hermes first, then the dev Hermes is switched to this model and provider.

| Ticket | Title | Done by |
|---|---|---|
| 1041 | `service_tier: flex` in Hermes | Sonnet subagent (Hermes core change) |
| 1042 | Switch the dev Hermes to Inkling 2 Small / Prime Intellect / flex | main agent |

## Findings so far (Hermes worktree `/home/mint/hermes_dev`, branch `lynx-blocks`)

- `agent/fast_mode.py` holds the tier table: `STATIC_TIERS = {"priority", "ultrafast"}`,
  `SERVICE_TIER_WORDS` maps user/config words to `agent.service_tier` ("the single table every surface
  parses through, so a new tier is one edit"), `NORMAL_TIER_WORDS`, `service_tier_word()`.
- `agent.service_tier` is read in `gateway/session_policy.py` (`current_service_tier`, the `service_tier`
  client param), `gateway/session_worker_construct.py` (static tier pinned into `request_overrides`),
  `cli.py` (`_parse_service_tier_config`), `run_agent.py` (`service_tier=` constructor arg).
- Provider-specific handling exists for Codex (`agent/codex_service_tiers.py`, `CODEX_TIER_WORDS`) and
  Bedrock (`agent/bedrock_service_tiers.py`); pricing per tier in `agent/usage_pricing.py`
  (`with_served_service_tier`).
- OpenRouter provider routing: config `provider_routing` with `only`, `ignore`, `order`, `sort`,
  `require_parameters`, `data_collection`, per model under `provider_routing.models.<id>`
  (`hermes_constants.resolve_per_model_provider_routing`); merged into the request in
  `agent/chat_completion_helpers.py` (~line 467).
- Dev config `/home/mint/.hermes_dev/config.yaml` today: `model.default: openai/gpt-6-luna`,
  `model.provider: openrouter`, no `provider_routing`, no `service_tier`.

Expected cost with flex (user): **0.075 $ per million tokens**; checked in 1042.

## Open points to verify (not assumed)

- Exact OpenRouter model slug of "Inkling 2 Small" and the endpoint id of Prime Intellect
  (`GET https://openrouter.ai/api/v1/models` and `/api/v1/models/<slug>/endpoints`, no API key needed).
- How OpenRouter takes the flex tier: top-level `service_tier: "flex"` in the chat completions body
  (current OpenRouter API docs), and whether the response reports the served tier.
- Whether this endpoint supports tool calling (required: the plugin's `context_ops` tool and all Hermes
  tools), its context length (drives the lynx_blocks cleanup and emergency lines) and its flex price.
- Flex means slower and possibly queued or rejected requests: timeouts and retry behaviour of Hermes must
  tolerate that.

## Related Tickets
- Related: #1010, #1030
