# Ticket 1019: Config file for lynx_blocks settings

Sub-ticket of 1010. Today every setting of the plugin is read from `LYNX_BLOCKS_*` environment variables
(`EngineConfig.from_env` in `hermes_plugin/lynx_blocks/context_ops_tool.py`), and some limits exist only in code
(`OpsLimits` in `ops_parser.py`). Environment variables are awkward: the dev Hermes gateway keeps the environment
of its first start, so changing a setting needs a gateway restart. Add a machine-wide config file that is read at
runtime, with environment variables still overriding it.

## Settings to cover

| Key (file) | Env variable | Default | Meaning |
|---|---|---|---|
| `db` | `LYNX_BLOCKS_DB` | `~/.local/share/lynx_blocks/lynx_blocks.db` | database; `blocks/` lies next to it |
| `cleanup_fraction` | `LYNX_BLOCKS_CLEANUP_FRACTION` | 0.65 | fill level for the cleanup notice |
| `emergency_fraction` | `LYNX_BLOCKS_EMERGENCY_FRACTION` | 0.90 | fill level for emergency folding |
| `emergency_target` | `LYNX_BLOCKS_EMERGENCY_TARGET` | 0.50 | target fill level after emergency folding |
| `protect_users` | `LYNX_BLOCKS_PROTECT_USERS` | 2 | N: protected last real user messages |
| `protect_pairs` | `LYNX_BLOCKS_PROTECT_PAIRS` | 3 | K: protected last tool pairs of the running turn |
| (`max_load_chars`) | `LYNX_BLOCKS_MAX_LOAD_CHARS` | 20000 | LOD limit per call; will be removed in 1020, no need to add it to the config file |
| `chars_per_token` | `LYNX_BLOCKS_CHARS_PER_TOKEN` | 4 | own fill estimate |
| `sum.model`, `sum.provider` | `LYNX_BLOCKS_SUM_MODEL`, `LYNX_BLOCKS_SUM_PROVIDER` | main model | model for SUM |
| `sum.timeout` | `LYNX_BLOCKS_SUM_TIMEOUT` | 120 s | SUM time limit |
| `sum.max_tokens` | `LYNX_BLOCKS_SUM_MAX_TOKENS` | 2000 | SUM output limit |
| `sum.stub` | `LYNX_BLOCKS_SUM_STUB` | false | placeholder summariser (development) |
| `ops.max_ops` | - (new) | 50 | ops per `context_ops` call |
| `ops.max_ids` | - (new) | 200 | IDs or ranges per field |
| `ops.target_text` | - (new) | 500 | stub/focus length the model is asked for |
| `ops.max_text` | - (new) | 1500 | stub/focus hard limit |

## Tasks
- File: `~/.local/share/lynx_blocks/config.yaml` (machine-wide, next to the default database); its path can be
  overridden with `LYNX_BLOCKS_CONFIG`. A missing file means all defaults.
- Precedence: environment variable > config file > default.
- Reload without restart: read the file when a session is bound and again before each `context_ops` call and
  `select_context` if its modification time changed (cheap `stat`). The engine stays stateless apart from this
  cached file content.
- Validation: unknown keys and invalid values are logged and ignored (that key falls back to its default); a
  broken file never stops Hermes.
- One place for all settings: a new module (e.g. `settings.py`) used by `EngineConfig`, `OpsLimits`, notices,
  compaction and the summariser; remove duplicated defaults.
- Write an example file `hermes_plugin/lynx_blocks/config.example.yaml` with every key, its default and a
  one-line comment, and document the file in `CONTRIBUTING.md`.
- `LYNX_BLOCKS_DB` moves the database only; the config file location is independent of it (tests set both to
  temp paths).

## Acceptance Criteria
- [x] Every setting of the table is read from the file, overridable by its environment variable (tests)
- [x] A changed file takes effect in a running engine without restart (test with changed mtime)
- [x] Unknown keys and invalid values are logged and fall back to defaults; a missing or broken file works (tests)
- [x] `config.example.yaml` and `CONTRIBUTING.md` document every key
- [x] All existing tests still pass

## Notes
- Assigned to the dev Hermes agent itself as real work on this repository during the 1018 run.
- Tests must set `LYNX_BLOCKS_CONFIG` and `LYNX_BLOCKS_DB` to temp paths (see `tests/conftest.py`).

## Related Tickets
- Blocks: none
- Blocked by: none
- Related: 1010 (parent), 1017 (gateway keeps its first environment), 1018 (run in which Hermes implements it)
