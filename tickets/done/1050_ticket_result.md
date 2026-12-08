# Ticket 1050 Result

[Summary]

The hand-written YAML fallback parser is gone. The settings file is read with PyYAML only, imported lazily and
only when a settings file exists and is read. Without PyYAML the plugin uses defaults plus environment; if a
settings file exists, exactly one clear error is logged ("lynx_blocks: <path> needs PyYAML; using defaults and
environment") and the agent never crashes. Importing `settings` still works without PyYAML (pure suite and
`scripts/watch_ops.py` need only the defaults). Not committed; the main agent reviews and commits.

## Changes Made

- hermes_plugin/lynx_blocks/settings.py
  - Removed `_parse_simple_yaml`, `_strip_comment`, `_scalar` and the module-level `try: import yaml` block
    (plus the now-unused `json`/`re` imports).
  - New `_load_yaml()` helper (`importlib.import_module("yaml")`), kept as a function so tests can simulate a
    missing PyYAML.
  - `SettingsLoader._read` imports PyYAML lazily; on ImportError it logs one error
    ("lynx_blocks: %s needs PyYAML; using defaults and environment") and returns defaults. No file -> defaults
    plus environment as before, PyYAML not needed.
  - Module docstring updated (PyYAML only, lazy import, missing-PyYAML behaviour).
- hermes_plugin/lynx_blocks/tests/test_settings.py
  - Settings-file tests now use `pytest.importorskip("yaml")` (they run in the Hermes-env suite, skip in the
    pure suite). Added `test_settings_file_without_pyyaml_uses_defaults_and_environment`, which monkeypatches
    `settings._load_yaml` to raise ImportError and runs in BOTH suites: asserts the file value is ignored, the
    environment override still applies and the error message names the path and PyYAML.
- hermes_plugin/lynx_blocks/tests/test_abstracts.py, test_emergency_engine.py, test_id_style.py
  - The settings-file tests (`test_abstract_settings_file_env_and_defaults`,
    `test_abstract_max_chars_setting_default_file_and_env`, `test_emergency_settings_file_env_and_defaults`,
    `test_setting_file_env_and_invalid`) also got `pytest.importorskip("yaml")`; they failed in the pure suite
    otherwise.
- hermes_plugin/lynx_blocks/config.example.yaml: header notes PyYAML is required for the settings file.
- CONTRIBUTING.md (lynx_blocks settings section): PyYAML is required for the settings file; a missing file
  needs no PyYAML; without PyYAML and with a file present, one error is logged and defaults plus environment
  are used.

No tests for the fallback parser existed (it was only referenced in settings.py), so there was nothing else to
remove.

## Testing

Pure suite (`/home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`):
319 passed, 17 skipped. Of the 17 skips, 10 are settings-file tests skipped via importorskip("yaml")
(7 in test_settings.py, 2 in test_abstracts.py, 1 in test_id_style.py) and 7 are Hermes-import skips
(agent.context_engine missing in the pure venv).

Hermes-env suite (`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh
/home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`):
=== Summary: 24 files, 386 tests passed, 0 failed, 11 skipped (100% complete) in 46.1s (12 workers) ===

The new missing-PyYAML test runs and passes in both suites.

## Notes

- Not committed, per the ticket rules; .claude/skills/tmux-communication/ remains untracked and untouched.
- test_emergency_engine.py's settings test is skipped in the pure suite anyway (module-level
  importorskip("agent.context_engine") fires first); the yaml importorskip was added for consistency and for
  the Hermes-env suite semantics.
- The log level for the missing-PyYAML message is ERROR (the ticket asks for "one clear error"); other
  config problems remain warnings.

