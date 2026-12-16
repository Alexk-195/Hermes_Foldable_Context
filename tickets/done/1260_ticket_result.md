# Ticket 1260 Result

Implemented in the working tree (not committed). Hermes-env suite: 1484 passed, 23 skipped (baseline before the change: 1484 passed, 23 skipped).

## Summary
The three skipped modules and viewer.py are split below 30 KB, the skip markers of the Python files are gone, both skills folders have a purpose, and `./context.py` exits 0 with 0 hints. No behavior was changed: code was moved by line range into mixin classes and helper modules, and every old module keeps importing the old names.

## Changes Made
Sizes in bytes (limit 30720):

| module | before | after | new modules |
|---|---|---|---|
| `tree_store.py` | 44089 | 27632 | `tree_schema.py` (8105: constants, SCHEMA, StoreError, Leaf, Rendered, split_lines, span), `tree_store_parts.py` (11801: IndexMixin, AbstractsMixin, LogMixin) |
| `tree_ops.py` | 42341 | 24193 | `tree_ops_base.py` (3437: _Reject, _name, _names, _loaded_info, _short_text, _union, _subtract), `tree_ops_parts.py` (17383: HintMixin, LoadMixin) |
| `engine.py` | 36364 | 19556 | `engine_parts.py` (19237: BackgroundMixin, CompactionMixin, hermes_estimate, hermes_time_limit, _Pending) |
| `viewer.py` | 38166 | 25333 | `viewer_page.py` (8458: PAGE), `viewer_blocks.py` (6591: _connect, session_stats, cleanup_text, cleanup_command, _readonly_store, constants) |

- `Store`, `_Call` and `LynxBlocksEngine` now inherit the mixins; method bodies are unchanged.
- New modules use the same dual import pattern (`from .x import` with a fallback to top-level modules), have `@file_purpose` and `@keywords` lines, and keep the old logger names (`lynx_blocks.tree_store`, `lynx_blocks.engine`, `lynx_blocks.viewer`).
- Markers removed: `tree_store.py`, `tree_ops.py`, `engine.py`, `tests/test_tree_ops.py` (`.skip_for_context`). The `docs/paper/` markers stay (out of scope).
- `tests/test_tree_ops.py` (29278 B, under the limit): its marker is removed; the overview now lists it with its purpose line.
- `skills/.folder_purpose.md` and `skills/context-cleanup/.folder_purpose.md` added. `skills/context-cleanup` is the symlink target of `~/.hermes_dev/skills/productivity/context-cleanup`; the skill still loads with `skill_view` (checked).
- Module docstrings of the four split modules name the new modules; `hermes_plugin/lynx_blocks/README.md` rule table now points `load` to `tree_ops_parts.LoadMixin.load`.
- Source-scanning tests extended to the new files (they read source text, so a split would have weakened them): `test_tree_store.py::test_no_code_deletes_or_rewrites` (all six storage/ops modules), `test_lst_1250.py::test_rule_tags_in_the_source_are_known_rules` (`tree_ops_parts.py`, `tree_ops_base.py`), `test_viewer.py::test_viewer_never_uses_store` (`mode=ro` is now in `viewer_blocks.py`), `test_viewer_search.py::test_viewer_still_never_instantiates_store` (also checks `viewer_blocks.py`).

## Testing
Hermes-env suite (`PYTHONPATH=/home/mint/hermes_dev <active venv python> -m pytest -q hermes_plugin/lynx_blocks/tests`, interpreter from `test-environment/active.json`, gen-0dca9a7b...): 1484 passed, 23 skipped, exit 0. Baseline on the unchanged tree: the same counts.

Pure suite (same interpreter, no Hermes path): 1400 passed, 35 skipped, 1 failed. The failure is `test_lst_1250.py::test_texts_the_model_reads_name_every_rule` (`ModuleNotFoundError: agent` through `from engine import`). It fails identically on the unchanged tree (checked with `git stash`), so it is not caused by this ticket.

Public names: module attribute lists of `tree_store`, `tree_ops`, `engine`, `viewer` before and after compared. Nothing public is missing. Gone are only incidental imports: `tree_store.dataclass/List/Optional`, `engine.dataclass/abstracts/emergency/stub_summariser/LlmSummariser`, `viewer.Store`. A grep over the plugin and tests found no user of them (the tests' only `viewer.Path` use is kept). New: the mixin class names.

Importers of moved names outside tests (all still resolve): `compaction` (`tree_ops.apply_ops`, `tree_store.span`), `context_ops_tool` (`apply_ops`), `hooks` (`Store`, `db_path_from_env`), `search` (`FTS_TABLE`, `FTS_TOKENIZER`), `notices` (`span`), `message_blocks` (`Leaf`), `engine`, `viewer`. Tests monkeypatch only `tree_store._write_block_file` (stays in `tree_store.py`) and `viewer.CHILD_LIST_LIMIT` (stays in `viewer.py`).

`./context.py`: exit 0, `context_hygiene.md` has 0 hints, the new modules appear in `context_sources.md` with purposes, the only remaining `.skip_for_context` files are the two under `docs/paper/`.

## Notes
- Not committed. `fable_review.md` untracked and left alone.
- Largest Python file is now `ops_parser.py` (28953 B), still under the limit.
- The mixins need the state the main class sets up (`conn`, `frontier`, `config`, ...); they are not usable alone (stated in each module docstring).
- Not changed: the `pyflakes` finding `tree_store.py` "local variable tx assigned but never used" (pre-existing).
- Not checked: the live dev Hermes (tmux session) was not restarted; the plugin loads in the test harness through both package and file-path paths (`test_viewer.py::load_package`, top-level imports in the tests), but a running gateway has to be restarted to pick up the new files.

STATUS: DONE
