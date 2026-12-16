# Ticket 1260: Large Python files hidden by .skip_for_context and the open context.py hint

Origin: context.py run on 2026-12-16. Four Python files are excluded from the overview by a `.skip_for_context`
marker, so the agent never sees them in `context_sources.md`. Ticket 1250 and later work touch them without that
overview. context.py also reports one large file without a marker and two folders without a purpose.

## Findings (verified, context.py run and file sizes)

Limit in effect: `LARGE_FILE_LIMIT_BYTES = 30 * 1024` (`context.py:42`). The default `20 * 1024` in
`scripts/build_context.py:52` is overridden there, so it is not the operative limit.

Skipped Python files (marker `<file>.skip_for_context`, added in commit 4b8ba4c; absent from `context_sources.md`):
- `hermes_plugin/lynx_blocks/tree_store.py`  44089 bytes, 849 lines  (above limit)
- `hermes_plugin/lynx_blocks/tree_ops.py`    42341 bytes, 787 lines  (above limit)
- `hermes_plugin/lynx_blocks/engine.py`      36364 bytes, 638 lines  (above limit)
- `hermes_plugin/lynx_blocks/tests/test_tree_ops.py` 29278 bytes, 526 lines (below the 30 KB limit; the marker is not needed for the size rule)

Non-Python skipped files with the same marker pattern (out of scope here, listed for completeness):
- `docs/paper/lynx_blocks.tex.skip_for_context`, `docs/paper/lynx_blocks.pdf.skip_for_context`

Hints in `context_hygiene.md` (3 hints):
1. `hermes_plugin/lynx_blocks/viewer.py`: Large file (37.3KB). No marker. This is the only Python hint.
2. `hermes_plugin/lynx_blocks/skills`: Missing purpose (no `.folder_purpose.md`).
3. `hermes_plugin/lynx_blocks/skills/context-cleanup`: Missing purpose (no `.folder_purpose.md`).

Large Python files that are neither skipped nor hinted (below 30 KB, so no action required by the rule):
`ops_parser.py` 28953 B, `compaction.py` 27550 B, `message_blocks.py` 20731 B; test files `test_compaction_hermes.py`
23781 B, `test_search.py` 22039 B, `test_abstracts.py` 21519 B.

Not verified: whether the skip markers were added to hide size only or also for reasons of relevance. The commit
message says "file_purpose tags, .skip_for_context markers for large files (0 hints)", so size was the intent.

## Scope

### 1. Split the skipped modules below the limit
Split `tree_store.py`, `tree_ops.py` and `engine.py` into modules that each stay below 30 KB, so the marker can be
removed. Split along existing responsibilities (for example, tree_ops: fold/summary/DRP/LOD ops in separate modules
behind the same public names). Keep public imports stable: every name imported elsewhere in the plugin and in the
tests keeps its module path, or the importers are updated in the same change. Before moving code, grep the whole
tree for `from .tree_store import`, `tree_ops.`, `engine.` and the test imports.

Each new module gets a `@file_purpose` tag in its first lines and `@keywords` as the other modules do.

### 2. test_tree_ops.py
Under the limit: remove its `.skip_for_context` marker. Only do this if the test file is not too noisy in the
overview; otherwise keep the marker and say why in the result file.

### 3. viewer.py
Above the limit (38166 B) and unmarked. Split it (for example, the HTML/JS asset strings into a separate module, the
row formatting and the HTTP handler apart) so that it drops below 30 KB. Do not change the dashboard behavior or the
routes; `tests/test_viewer.py` and `tests/test_dashboard_session_url.py` must stay green.

### 4. Folder purposes
Add `.folder_purpose.md` (first line = purpose) to `hermes_plugin/lynx_blocks/skills/` and
`hermes_plugin/lynx_blocks/skills/context-cleanup/`. Check whether `skills/` is a symlink target before writing
(the skill is tracked in the repo and installed by symlink, see git log f7fc1e7).

### 5. Re-run context.py
After the changes run `./context.py` and confirm: exit code 0, `context_hygiene.md` has 0 hints, and the split
modules appear in `context_sources.md` with purposes. Remove markers only for files now below the limit.

## Acceptance Criteria
- [ ] `tree_store.py`, `tree_ops.py`, `engine.py` each below 30 KB, no `.skip_for_context` marker on them
- [ ] `tests/test_tree_ops.py` marker removed or kept with the reason in the result file
- [ ] `viewer.py` below 30 KB, dashboard behavior unchanged
- [ ] Both skills folders have `.folder_purpose.md`
- [ ] `./context.py` exits 0 and `context_hygiene.md` reports 0 hints
- [ ] Both test suites are green (pure suite and Hermes-env suite), real output in the result file
- [ ] No public import path broken; grep results for moved names are in the result file

## Notes
- Expected effort: one to two days. Splitting is mechanical, but tests import the internals of tree_ops/tree_store
  directly and must be checked.
- Out of scope: the `docs/paper/` skip markers (paper is a separate document), changes to the 30 KB limit,
  `scripts/build_context.py` default of 20 KB (could be aligned with context.py, but that is a separate decision).
- `fable_review.md` is untracked in the repo and is left alone.
- Do not commit unless asked.

## Related Tickets
- Related: #1250 (touches tree_ops/engine/viewer paths; sequence after it or rebase carefully), #1140 (SUM removal in tree_ops and engine)
- Related: commit 4b8ba4c (skip markers and file_purpose tags for context hygiene)
