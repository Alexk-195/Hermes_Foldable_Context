# Ticket 1140 Result

Removed the model-facing `SUM` operation. The model can now manage context only with `FLD`, `LOD`, `DRP` and `SRC`; the emergency ladder writes ordinary fold nodes instead of summary nodes.

## Changes Made
- `hermes_plugin/lynx_blocks/ops_parser.py`: removed `SumOp`, `SUM` parsing, aliases, field handling and model-facing help for it; `SUM` is now rejected with a hint pointing at `FLD`.
- `hermes_plugin/lynx_blocks/tree_ops.py`: removed the summarisation call path and `SUM` handling from `apply_ops`; only the `FLD` fold path creates stubs and records the fold edges.
- `hermes_plugin/lynx_blocks/engine.py`: removed injection of the model SUM summariser; emergency folds use the ladder and write fold nodes.
- `hermes_plugin/lynx_blocks/compaction.py`: `_apply_summary` replaced by `_apply_fold_text` (FLD with the summary text, checked shorter than its sources first; headline stub as fallback). `summariser.py`, `notices.py`, `report.py`, `context_ops_tool.py`, `config.example.yaml`: wording, no model-facing `SUM`. (`emergency.py` and `settings.py` were not changed.)
- Model-facing help, notices, settings examples, README, CONTRIBUTING, plugin docs, paper text and figures: removed `SUM` operation descriptions and the four-operation wording; document the three folding operations alongside `SRC`.
- Tests: removed or rewrote model-facing `SUM` cases to assert the rejection; rewrote the emergency tests for fold nodes. Legacy `summary`/`summarized`/`context` rows remain readable for existing databases (see review fixes for the tests).
- Figures: renamed the operations figure and regenerated the paper figures from the updated sources.
- Internal `sum.*` settings keys were kept as agreed for the unchanged emergency ladder; they are not model commands or model-facing documentation.

## Review fixes (Claude Code, after the first pass)
- Paper: restored the measured data of run 1018 (`SUM` 6/10 in the per-kind counts, the live `SUM ... focus has 896 characters` rejection, the title of ticket 1035) and added a note that `SUM` was removed in ticket 1140. The first pass had dropped or rewritten them, so the counts no longer added up and the listing showed a rejection that never happened.
- `tests/test_notices.py`: restored 11 notice tests unrelated to SUM that the first pass had deleted (steps, repeats, rearm, standing notice, operator request, request-only notice size, own estimate after a fold, `build_messages`); kept `FakeLlm` (imported by `test_notices_hermes.py` and `test_display_usage.py`).
- Restored `docs/paper/.folder_purpose.md` (deleted by mistake).
- New tests: `test_legacy_summary_node_still_renders_loads_folds_and_drops` (tree_ops) and `test_long_summary_text_is_kept_whole_and_a_too_long_one_falls_back_to_the_headline_stub` (emergency, fold text > 1500 characters).
- Legacy comments in `tree_store.py`; `report.py` labels legacy summary nodes `SUM` again.
- Reverted the stand-in `ContextEngine` class added to `engine.py`; the pre-existing pure-suite failure in `tests/test_search.py::test_tool_text_and_settings` is fixed in the test instead (the `engine` check runs only when Hermes is importable).
- Fixed the broken `tree_ops.py` docstring sentence and the indentation of the SRC line in `context_ops_tool.py`.

## Testing
- Pure suite after the review fixes: `351 passed, 18 skipped`.
- Hermes environment suite (`cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`): `413 passed, 0 failed, 11 skipped` across 27 files (first pass). After the review fixes: all files green except `test_compaction_hermes.py::test_gateway_hygiene_calls_our_compress_with_a_large_transcript` once (mocked provider error while the machine was loaded); it passed on rerun (2 passed).
- `./context.py` completed with exit code 0.

## Notes
- Not committed. Changes, new figure files and this result file remain in the working tree.
- `tickets/done` history and `fable_review.md` were intentionally left untouched.
- The rejection message still contains the literal `SUM` token because the ticket requires an explicit `SUM` rejection with an `FLD` hint.

STATUS: DONE
