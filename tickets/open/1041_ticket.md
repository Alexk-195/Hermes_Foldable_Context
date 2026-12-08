# Ticket 1041: `service_tier: flex` in Hermes

Sub-ticket of 1040. Add the flex tier (cheaper, slower, lower priority processing; OpenAI and OpenRouter use
the wire value `service_tier: "flex"`) to Hermes as a static tier, next to `priority` and `ultrafast`.

Work only in the worktree `/home/mint/hermes_dev` (branch `lynx-blocks`), with
`HERMES_HOME=/home/mint/.hermes_dev`. Never touch `/home/mint/hermes_agent` or `~/.hermes`. Read the
findings in 1040 first.

## Tasks
- `agent/fast_mode.py`: `flex` in `STATIC_TIERS` and `SERVICE_TIER_WORDS` (`"flex": "flex"`, maybe
  `"slow"`/`"cheap"` aliases only if the code style suggests it), `service_tier_word("flex") == "flex"`.
  Flex is static: it is sent on every request of the session, never opened as a `/fast auto` window.
- Config: `agent.service_tier: flex` is accepted everywhere `agent.service_tier` is parsed (CLI, gateway,
  TUI, session policy client param). Per-model or per-provider tier: check whether Hermes already supports
  `service_tier` per model (like `provider_routing.models.<id>`); if not, do not add it in this ticket,
  note it in the result.
- Request: with flex the OpenRouter chat completions request carries `service_tier: "flex"`; check how
  `request_overrides` reach the request body for the `openrouter` provider and that the cached prefix
  stays byte-identical across turns.
- Providers without flex: Codex (`CODEX_TIER_WORDS`), Bedrock, Anthropic: do not send an unknown tier;
  follow the existing pattern (Codex omits tiers it does not know). Log once at debug level.
- `/fast` command and the model picker: flex shows up as a speed choice where `ultrafast` is listed, with
  the right wording ("Flex: cheaper, slower"), only where the code has a per-model capability list. Keep it
  minimal if that UI part is large; then note it in the result.
- Pricing: `agent/usage_pricing.py` handles the served tier; add flex where the structure allows it
  (OpenAI flex is 50 % of Standard; for OpenRouter use the price the API reports, do not hard-code).
- Timeouts: flex requests can be slow or answered with HTTP 429 "resource unavailable"; check that the
  existing retry/backoff treats that as retryable and the request timeout is configurable. Report, change
  only if clearly broken.
- Docs: `website/docs/user-guide/configuration.md` (fast mode section) and `configuring-models.md`.
- Tests next to the existing fast-mode/service-tier tests; run the relevant Hermes test files with
  `scripts/run-in-hermes-env python -m pytest ...`.

## Acceptance Criteria
- [ ] `agent.service_tier: flex` sends `service_tier: "flex"` on every OpenRouter request
- [ ] Providers without flex do not receive it
- [ ] Docs and tests updated, relevant Hermes tests green
- [ ] Committed on branch `lynx-blocks` in `/home/mint/hermes_dev` (not pushed upstream)
