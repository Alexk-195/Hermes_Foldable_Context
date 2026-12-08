# Ticket 1041: `service_tier: flex` in Hermes (OpenRouter route)

Sub-ticket of 1040. **Read the research in 1040 first**; it names all files and lines.

Work only in the worktree `/home/mint/hermes_dev` (branch `lynx-blocks`) with
`HERMES_HOME=/home/mint/.hermes_dev`. Never touch `/home/mint/hermes_agent` or `~/.hermes`. Commit on
`lynx-blocks`, do not push.

## Goal
`agent.service_tier: flex` in the Hermes config makes every main-model request on the `openrouter` provider
carry top-level `service_tier: "flex"`, when OpenRouter lists a flex endpoint for the model. Nothing changes
for other providers or tiers.

## Tasks
1. **Tier word.** `agent/fast_mode.py`: add `flex` to `STATIC_TIERS` and `SERVICE_TIER_WORDS`
   (`"flex": "flex"`); `service_tier_word("flex") == "flex"`. Flex is static: sent on every request, never a
   `/fast auto|cold` window. Check every `STATIC_TIERS` user listed in 1040 still does the right thing
   (e.g. `session_tui_config.py:289` toggles `normal`/`fast`: flex must not be shown as "fast").
2. **Gate.** `hermes_cli/models.py: resolve_fast_mode_overrides()`: a new branch for `tier == "flex"` before
   the fast-mode gates:
   - provider `openrouter` (use `normalize_provider`; base URL host `openrouter.ai`) and the model has a flex
     endpoint -> `{"service_tier": "flex"}`;
   - first-party OpenAI flex (`api.openai.com`, the models OpenAI offers flex for) only if trivial; otherwise
     leave it out and note it in the result;
   - everything else -> `None` (never send an unknown tier; Codex/Bedrock/Anthropic untouched).
   Do **not** make Inkling a "fast mode" model (`model_supports_fast_mode` stays unchanged).
3. **Flex capability per model.** Read it from OpenRouter
   `GET /api/v1/models/<id>/endpoints` (`endpoints[].service_tier == "flex"`), cached like the existing
   OpenRouter catalog cache in `hermes_cli/models_reasoning_caps.py` (`_OPENROUTER_CATALOG_URL`, disk cache
   under `HERMES_HOME/cache`). Offline/unknown -> send flex anyway when configured explicitly (OpenRouter
   routes normally at standard price if no flex endpoint exists, per docs), and log once.
4. **Served tier and cost.** Chat Completions responses carry top-level `service_tier`; make sure Hermes
   keeps it (`agent/usage_pricing.py: with_served_service_tier`, `agent/turn_finalizer.py:853`) so the usage
   record shows `flex`. Cost: prefer the `cost` OpenRouter returns in `usage`; no hard-coded flex prices.
5. **Capacity errors.** With flex on Prime Intellect there is no fallback (cheapest endpoint). Find out
   what OpenRouter returns for a flex capacity error (status code and error body; search the OpenRouter
   docs `api-reference/errors` and the service-tiers page) and make sure Hermes' retry logic treats it as
   retryable with backoff, not as fatal and not as a context-length error. Add a test with a mocked response.
6. **Surfaces.** `/fast` command, TUI/web speed picker: show `flex` ("Flex: cheaper, lower priority") only
   where the code already lists per-model tiers; keep it minimal and note what you left out.
7. **Docs.** `website/docs/user-guide/configuration.md` (fast mode section ~line 2231) and
   `configuring-models.md`: `agent.service_tier: flex`, OpenRouter only, capacity errors, check of the served
   tier.
8. **Tests** next to the existing fast-mode / service-tier tests (grep `tests/` for `service_tier`,
   `resolve_fast_mode_overrides`, `STATIC_TIERS`): parse, gate (openrouter yes, others no), the request body
   contains top-level `service_tier: "flex"` and the provider prefs in `extra_body`, served-tier recording,
   retry on capacity error. Run with `scripts/run-in-hermes-env python -m pytest <files>`.

## Not in this ticket
- Switching the dev config (1042).
- `provider_routing.allow_fallbacks` (not needed: flex on the cheapest endpoint has no fallback anyway).

## Acceptance Criteria
- [ ] `agent.service_tier: flex` + provider `openrouter` -> top-level `service_tier: "flex"` on every request
- [ ] Other providers never receive `flex`; priority/ultrafast behaviour unchanged (existing tests green)
- [ ] Served tier recorded; capacity error retried
- [ ] Docs and tests updated; relevant Hermes tests green; committed on `lynx-blocks`
