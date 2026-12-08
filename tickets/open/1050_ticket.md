# Ticket 1050: Settings file needs PyYAML; drop the stdlib YAML fallback parser

Decision of the user (2026-12-08): the lynx_blocks settings file is read with PyYAML only. The hand-written fallback
parser `_parse_simple_yaml` in `hermes_plugin/lynx_blocks/settings.py` (ticket 1019) is removed: it is over-engineered
and a second YAML dialect to maintain.

## Facts
- `settings.py` imports `yaml` lazily (`importlib.import_module("yaml")`, `yaml = None` on ImportError) and uses
  `_parse_simple_yaml(text)` when PyYAML is missing (line ~274).
- PyYAML is available in the Hermes runtime (Hermes reads its own `config.yaml` with it) and in the system Python
  (6.0.1), but **not** in the venv of the pure test suite
  (`/home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python`). The Hermes-env suite
  (`scripts/run_tests.sh`) has it.
- Modules importing `settings`: context_ops_tool, compaction, summariser, notices, tree_store, ops_parser and
  `scripts/watch_ops.py`. Importing `settings` must keep working without PyYAML (the pure suite and `watch_ops.py`
  need the defaults, not the file).

## Tasks
- Remove `_parse_simple_yaml` and its tests. Import PyYAML only when a settings file exists and is read.
- No settings file: defaults plus environment, no PyYAML needed (as today).
- Settings file present but PyYAML missing: log one clear error ("lynx_blocks: <path> needs PyYAML; using defaults and
  environment") and continue with defaults plus environment. Never crash the agent.
- Tests: settings-file tests use `pytest.importorskip("yaml")`, so they run in the Hermes-env suite and are skipped in
  the pure suite; add one test for the missing-PyYAML path (monkeypatch the import to fail) that runs in both suites.
- Update the module docstring, `config.example.yaml` header and `CONTRIBUTING.md` (settings section): PyYAML is required
  for the settings file.

## Acceptance Criteria
- [ ] No hand-written YAML parser left; PyYAML reads the file
- [ ] Without PyYAML: defaults + environment, one clear error if a file exists
- [ ] Both suites green (count the skipped tests in the result)
