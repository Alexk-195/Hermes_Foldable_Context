# Ticket 1019 Result

Implemented machine-wide, reloadable configuration for lynx_blocks with environment-variable overrides.

## Changes Made

- Added `settings.py` as the central source for defaults, safe YAML loading, per-key validation, and precedence (`LYNX_BLOCKS_*` environment > config file > defaults). The default file is `~/.local/share/lynx_blocks/config.yaml`; `LYNX_BLOCKS_CONFIG` selects another path independently of `LYNX_BLOCKS_DB`.
- Wired settings into `EngineConfig`, `OpsLimits`, database selection, notices, emergency compaction, and the SUM summariser. The engine/hooks refresh on session binding, context selection, and `context_ops`; database path changes replace the thread-local store.
- Added `config.example.yaml` with comments/defaults and documented all settings and reload behavior in `CONTRIBUTING.md`.
- Added settings coverage for every file/environment setting, invalid and unknown values, missing/broken files, mtime reload, and engine behavior. `max_load_chars` was intentionally not added to the file.

## Testing

- `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/1d82177d1c52fd4c/test-environment/gen-419ec3c3ca4240228b35b41b3de9122d/venv/bin/python -m pytest -q .` — 213 passed, 5 skipped.
- `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev PYTHONPATH=/home/mint/hermes_dev /home/mint/.hermes_dev/installs/1d82177d1c52fd4c/test-environment/gen-419ec3c3ca4240228b35b41b3de9122d/venv/bin/python -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q -p no:cacheprovider` — 261 passed.

## Notes

- Malformed or missing config does not stop the plugin; malformed input and invalid/unknown settings are logged and ignored. A stdlib scalar-mapping parser keeps pure tests independent of Hermes' YAML dependency.
- No processes were restarted, and no commit or push was made.
