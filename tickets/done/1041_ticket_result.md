# Ticket 1041 Result

Implemented in the separate clone `/home/mint/hermes_flex`, branch `flex-1041`, commit `72be451ea8` (on top of `lynx-blocks` 9dcc0aec47). Not pushed. Deviation from the ticket text: not in `hermes_dev`/`lynx-blocks` (binding instruction); the commit must be brought over to `lynx-blocks` (cherry-pick / merge) before 1042.

## Summary
`agent.service_tier: flex` with provider `openrouter` now sends top-level `service_tier: "flex"` on every main-model request, if OpenRouter lists a flex endpoint for the model (or the lookup is unreachable). Other providers never get it; priority/ultrafast unchanged. Inkling is not a "fast mode" model (`model_supports_fast_mode` untouched).

## Changes Made
- `agent/fast_mode.py`: `flex` in `STATIC_TIERS` and `SERVICE_TIER_WORDS`; `service_tier_word("flex") == "flex"`.
- `hermes_cli/models.py`: `resolve_fast_mode_overrides` gets a `tier == "flex"` branch first (`_openrouter_flex_overrides`): provider must be explicitly `openrouter` and host empty/`openrouter.ai`; known "no flex endpoint" -> None; unknown (offline) -> flex sent, logged once per model. First-party OpenAI flex, Codex, Bedrock, Anthropic, custom: None.
- `hermes_cli/models_reasoning_caps.py`: `openrouter_model_has_flex(model_id)`: GET `https://openrouter.ai/api/v1/models/<id>/endpoints` (no key), `endpoints[].service_tier == "flex"`; memory + disk cache `HERMES_HOME/cache/openrouter_flex_endpoints.json` (24 h), failures not retried for 60 s, `:variant` suffix ignored. This one lookup does block on HTTP (4 s timeout) the first time per model (resolve is called at agent build/turn prepare, not per request).
- `plugins/model-providers/openrouter/__init__.py`: `get_usage_cost`: for a response served on `flex` with a numeric `usage.cost`, books that cost (status `actual`); otherwise the old estimate path. No hard-coded flex prices.
- `agent/turn_finalizer.py`: the result's requested `service_tier` also reads the top-level override (flex is top-level, not in `extra_body`).
- Surfaces: `tui_gateway/server.py` and `gateway/session_local.py` (`fast` flag, `service_tier_fast`) no longer report flex as Fast. Served tier itself was already kept (`with_served_service_tier` reads the Chat Completions top-level `service_tier`); no change needed there.
- Docs: `website/docs/user-guide/configuration.md` (new "Flex tier on OpenRouter" section + yaml comment), `configuring-models.md` (pointer).
- Tests: new `tests/agent/test_openrouter_flex.py` (10 tests): tier word, gate (openrouter yes; openai/codex/anthropic/bedrock/custom/nous/other host/no provider no), no-flex-endpoint and offline behaviour (log once), endpoint lookup + memory/disk cache with mocked HTTP, request body (top-level `service_tier` + `extra_body.provider`), served tier + reported cost, capacity-error classification.

## Testing
Note: `scripts/run-in-hermes-env python -m pytest` fails here ("No module named pytest"): `python` resolves to the tools interpreter, pytest lives in the separate test environment. Used the repo's canonical runner, which applies that environment, per-file isolation, sandboxed HERMES_HOME (tests/conftest.py):
- `cd /home/mint/hermes_flex && scripts/run_tests.sh tests/agent/test_openrouter_flex.py tests/agent/test_openai_ultrafast.py tests/agent/test_bedrock_ultrafast.py tests/agent/test_fast_mode_auto.py tests/agent/test_codex_service_tiers.py tests/agent/test_gpt62_support.py tests/agent/test_usage_pricing.py tests/agent/test_usage_pricing_sentinels.py tests/agent/test_error_classifier.py tests/agent/test_error_classifier_observed.py tests/agent/transports/test_chat_completions.py tests/hermes_cli/test_fast_command.py tests/hermes_cli/test_regional_fast_mode.py tests/hermes_cli/test_reasoning_caps_disk_cache.py tests/hermes_cli/test_inventory_reasoning_caps.py tests/gateway/test_turn_service_tier_isolation.py tests/gateway/test_turn_request_overrides.py tests/gateway/test_custom_provider_request_overrides.py tests/tui_gateway/test_fast_session_scope.py tests/tui_gateway/test_tui_gateway_server.py tests/tools/test_delegate_auto_resume_route.py tests/agent/test_codex_app_server_integration.py tests/agent/transports/test_codex_transport.py -q` -> 23 files, 987 passed, 0 failed, 8 skipped.
- 22 more files mentioning openrouter (tests/providers, tests/plugins, turn/aux accounting) -> 389 passed, 0 failed.
- Side effect: the first run provisioned the clone's environment under `/home/mint/.hermes/installs/f935cb29472fef5d` (pm's install store, keyed by checkout; not config or sessions).

## Notes
- **Capacity error format**: OpenRouter documents no specific flex-capacity error. Docs (service-tiers.md): with flex on the cheapest endpoint "nothing qualifies and a flex capacity error surfaces, the same as when you call that provider directly". Errors page: body `{"error": {"code": <status>, "message": ..., "metadata": {...}}}`, HTTP status = `error.code`; 429 rate limited, 502 model down / invalid provider response, 503 no available provider meeting routing requirements; `Retry-After` may come on 429/503. A provider failure is typically wrapped as `"Provider returned error"` with `metadata.provider_name` / `metadata.raw`. The exact status/body for Prime Intellect flex was not verifiable without a key. Hermes already classifies 429 (rate_limit / upstream_rate_limit), 502 (server_error) and 503 (overloaded) as retryable, never as context overflow; the test pins this for those shapes. No classifier change made. Worth one real observation during 1042.
- Left out: first-party OpenAI flex; `/fast` command, TUI/web speed picker and per-model capability tiers (flex is config-only; `/fast flex` is not accepted by `_FAST_TIERS`; the TUI `_set_fast` would refuse it as unavailable); `provider_routing.allow_fallbacks`; the CLI `task_service_tier` error text still says "normal, fast, or ultrafast" although per-task `flex` works on OpenRouter.
- Models in `OPENROUTER_ENDPOINT_PINS` (openai/gpt-6-astra) get `provider.only` pinned to standard endpoints; flex via `service_tier` there would not reach a flex endpoint. Not handled (not relevant to Inkling).
- Served tier is visible in canonical usage (`raw_usage.service_tier`, so cost) but not as a separate field of the result dict; the result's `service_tier` is the requested one.

## Integration (main agent)
Developed in the separate clone `/home/mint/hermes_flex` (branch `flex-1041`) so the running dev Hermes
never loaded half-edited code; fast-forwarded `/home/mint/hermes_dev` `lynx-blocks` to `72be451ea8`.
`tests/agent/test_openrouter_flex.py` re-run in `hermes_dev`: 10 passed.
Side effect: the clone's first test run created a dependency install store
`/home/mint/.hermes/installs/f935cb29472fef5d` (656 MB) in the live Hermes home (no config, sessions or
credentials touched). Left in place; to be removed only with the user's consent.
