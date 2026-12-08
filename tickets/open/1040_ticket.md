# Ticket 1040: Run the dev Hermes on Inkling 2 Small (OpenRouter, provider Prime Intellect, service_tier flex)

The user wants to run the dev Hermes on "Inkling 2 Small", served on OpenRouter by Prime Intellect with
`service_tier: "flex"`. Expected cost: **0.075 $ per million input tokens** (see prices below). Hermes cannot
send `service_tier: flex` yet, so flex is added to Hermes first (1041), then the dev Hermes is switched (1042).
The user wants both set explicitly: the provider **and** the `service_tier` parameter.

| Ticket | Title | Done by |
|---|---|---|
| 1041 | `service_tier: flex` in Hermes (OpenRouter route) | Sonnet subagent (Hermes core change) |
| 1042 | Switch the dev Hermes to Inkling 2 Small / Prime Intellect / flex | main agent |

## Research (2026-12-08, public OpenRouter API and docs)

### Model and endpoints
`GET https://openrouter.ai/api/v1/models` and `/api/v1/models/thinkingmachines/inkling-2-small/endpoints`:

- Model id: `thinkingmachines/inkling-2-small` (canonical `thinkingmachines/inkling-2-small-20261107`),
  open weights, MoE 17B active / 594B total, text+image -> text.
- Context 1 048 576 tokens, max completion 943 718.
- Reasoning is **mandatory** (`reasoning.mandatory: true`), efforts `max high medium low minimal` (no
  `none`), default `high`.
- Supported parameters include `tools`, `tool_choice`, `reasoning`, `reasoning_effort`, `response_format`,
  `structured_outputs`.
- Prime Intellect has three endpoints for this model (all `fp4`, tool_choice none/auto/required/function
  supported, implicit caching):

| Endpoint tag | `service_tier` | Input $/MT | Output $/MT | Cache read $/MT |
|---|---|---|---|---|
| `primeintellect/flex` | `flex` | **0.075** | 0.25 | 0.015 |
| `primeintellect/fp4` | standard | 0.15 | 0.50 | 0.03 |
| `primeintellect/fast` | `priority` | 0.30 | 1.00 | 0.06 |

  The 0.075 $/MT of the user is the **input** price of the flex endpoint; output costs 0.25 $/MT.
  Other providers (Cloudflare, DeepInfra, Fireworks, Modal, Nebius, Together) are all at 0.15-0.30 input;
  Cloudflare, Modal and Together do not support `tool_choice: function`.

### How OpenRouter selects flex (docs `guides/features/service-tiers.md`)
- `service_tier` is a **top-level** body parameter, also on Chat Completions. Values `default`, `flex`,
  `priority`/`fast`, `ultrafast`.
- With `service_tier: "flex"`: flex endpoints are tried first, sorted by price. Fallback only to endpoints
  priced at or below the flex endpoint on both input and output. Prime Intellect flex is the cheapest
  endpoint of this model, so there is **no fallback: if flex has no capacity, a flex capacity error comes
  back** (as when calling the provider directly). Hermes must treat that as retryable.
- Alternative without `service_tier`: tier endpoint slug in `provider.only`/`provider.order`, e.g.
  `"provider": {"only": ["primeintellect/flex"]}`. The tier is the last slug segment.
- `:floor` model variant: sorts by price and admits flex endpoints (falls back to any tier).
- The response reports the tier that served the request: Chat Completions top-level `service_tier`
  (`"flex"`), Messages API inside `usage`. Billing follows the endpoint that actually served.

### Hermes today (worktree `/home/mint/hermes_dev`, branch `lynx-blocks`)
- Tier table in `agent/fast_mode.py`: `STATIC_TIERS = {"priority", "ultrafast"}`, `SERVICE_TIER_WORDS`
  (single table all surfaces parse through), `NORMAL_TIER_WORDS`, `service_tier_word()`.
- Static tiers become request overrides via `hermes_cli/models.py: resolve_fast_mode_overrides(model, provider,
  base_url, tier)` (callers: `gateway/session_worker_construct.py:254`, `gateway/session_local.py:579`,
  `hermes_cli/cli_agent_setup_mixin.py:541`, `gateway/run_turn_prepare.py:338`,
  `gateway/session_tui_config.py:282`, `agent/subagents/tuning.py`, `hermes_cli/web_routers/delegation.py`).
  It is gated by `model_supports_fast_mode()` (Anthropic fast models, OpenAI fast models, Grok 4.6) and
  `_fast_mode_route_supported()` (first-party hosts only: api.anthropic.com, api.x.ai, api.openai.com,
  chatgpt.com). **OpenRouter is never allowed today**, and Inkling is not a fast-mode model. This gate is
  what blocks flex, not the transport.
- Transport: `agent/transports/chat_completions.py:573` does `api_kwargs.update(params["request_overrides"])`,
  so a `{"service_tier": "flex"}` override already lands top-level in the request body. Provider routing goes
  to `extra_body["provider"]` (line 538) from `_provider_preferences_for_agent()`
  (`agent/chat_completion_helpers.py` ~460): keys `only ignore order sort require_parameters
  data_collection`, overlaid per model from `provider_routing.models.<id>`. `allow_fallbacks` is **not**
  supported.
- Inkling is known to Hermes: context 1 048 576 in `agent/model_metadata.py:330` (`"inkling"` prefix) and
  the reasoning-timeout floor in `agent/reasoning_timeouts.py:47`.
- Dev config `/home/mint/.hermes_dev/config.yaml`: `model.default: openai/gpt-6-luna`,
  `model.provider: openrouter`, no `provider_routing`, no `agent.service_tier`.

### lynx_blocks with a 1M window
`cleanup_fraction` 0.65 and `emergency_fraction` 0.90 are shares of the window
(`engine.context_length`). With 1 048 576 tokens the cleanup line would be at ~680k tokens: the plugin would
practically never fold, and every turn would resend a huge, cheap but slow prompt. 1042 must cap the window
via `model.context_length` (Hermes config, takes effect on the next message) to a value fitting the use case.
Proposal: 128k, the size of the 1018 run, so results stay comparable.

## Related Tickets
- Related: #1010, #1018, #1030
