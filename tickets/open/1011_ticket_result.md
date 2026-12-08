# Ticket 1011 Result

Plugin skeleton, dev config and start command are in place. The engine loads from the dev worktree and is selected by
`context.engine: lynx_blocks` (verified headlessly). The interactive acceptance criterion (engine name shown in the
running dev Hermes) is open: the dev home has no provider credentials, so Hermes does not start a chat.

## Changes Made
- `hermes_plugin/.folder_purpose.md`, `hermes_plugin/lynx_blocks/.folder_purpose.md`
- `hermes_plugin/lynx_blocks/plugin.yaml` (declares `pre_llm_call`), `__init__.py` (`register(ctx)`),
  `engine.py` (`LynxBlocksEngine`, `name = "lynx_blocks"`, base-class defaults, `clone_for_agent` is the default
  deepcopy for now; threshold 0.90 x window; `should_compress` False)
- `hermes_plugin/lynx_blocks/tests/` with `.folder_purpose.md`, `conftest.py` (autouse fixture sets `LYNX_BLOCKS_DB`
  to a temp file, adds package dir to `sys.path`), `test_test_setup.py`; `pytest.ini` in the repo root
- Symlink `/home/mint/.hermes_dev/plugins/lynx_blocks` -> `hermes_plugin/lynx_blocks`
- `/home/mint/.hermes_dev/config.yaml` with the compaction configuration of ticket 1010
- `CONTRIBUTING.md`: start command, plugin link, headless check, test command
- `1010_ticket.md`: `plugins.enabled` answer recorded in Notes

## Testing
- `scripts/run-in-hermes-env python -c "... _select_context_engine(load_config()).name"` with the dev home prints
  `lynx_blocks`; `load_context_engine('lynx_blocks').clone_for_agent()` works.
- pytest via the Hermes test-environment python: 1 passed (`test_test_setup.py`).
- Started `python hermes` in tmux session `hermes`: it prints "Hermes isn't configured yet -- no API keys or providers
  found. Run: hermes setup. Run setup now? [Y/n]". Answered `n`; session left clean.
- Live gateway (`~/.hermes`, `/home/mint/hermes_agent`) still running and untouched; `hermes_dev` git status clean.

## Notes
- Missing for the open criterion: a provider and credentials in `/home/mint/.hermes_dev` (`.env` and `model`/provider
  in `config.yaml`, or `hermes setup` with `HERMES_HOME=/home/mint/.hermes_dev`). Not copied from `~/.hermes`.
  After that: start with the documented command, then check `/context` or `/home/mint/.hermes_dev/logs` for
  "Using context engine: lynx_blocks" (logged unless quiet mode).
- `plugins.enabled`: not needed for the engine; hooks registered in `register(ctx)` are dropped by the engine loader
  (no-op `register_hook`) and only work through the general plugin system, which needs `plugins.enabled`. Details in 1010 Notes.
- User plugins may run under an isolation host (`user_plugin_host`); `__init__.py` imports `engine` relatively and it
  worked in the headless check. Re-check when `block_id.py`/the database module are imported (1015).
- pytest is not installed in the plain Hermes env; the test-environment venv path contains a generation hash, hence the glob.

## Follow-up by the main agent
- On user request the live setup was copied into `/home/mint/.hermes_dev`: `config.yaml` (live config plus the
  `context` and `compression` blocks of 1011; previous dev config saved as `config.yaml.before-live-setup`),
  `.env`, `auth.json`, `SOUL.md`. Not copied: sessions, memories, gateway state, platforms, cron, kanban.
- Started the dev Hermes in tmux session `hermes` with the documented command; one chat turn ran
  (`openai/gpt-6-luna` via OpenRouter). The CLI talks to its own dev gateway, which runs the worktree code
  (`PYTHONPATH=/home/mint/hermes_dev:...`, `HERMES_HOME=/home/mint/.hermes_dev`). The lynx_index MCP servers are
  configured there too. The "Using context engine" line is not logged because gateway agents run in quiet mode
  (`agent/agent_init.py` L1807-1808); the selection check from CONTRIBUTING.md prints `lynx_blocks`.
- Note for 1016: the skeleton's `compress()` returns the messages unchanged; an overflow in the dev Hermes would
  end in `compression_exhausted` until 1016 is done.

