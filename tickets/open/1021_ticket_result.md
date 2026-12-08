# Ticket 1021 Result

Protection rejections now identify the applicable rule and when the block may be changed, while grouping affected IDs by rule.

## Changes Made

- `protected_blocks` returns a reason for each protected block, using configured N/K values and treating the in-progress `context_ops` call separately.
- `tree_ops` groups IDs with the same rule into one rejection line; the tool description states the rules explicitly.
- Cleanup notices no longer claim that all unlisted blocks are protected or already folded; they note that blocks may become foldable later.
- The autouse test fixture points `LYNX_BLOCKS_CONFIG` at a missing temporary file.
- Added coverage for all four protection rules, grouped IDs, parallel results as one pair, the op 339 third-last tool pair, and the empty cleanup-list wording.

## Testing

- Pure suite: `python -m pytest -q .` — 216 passed, 5 skipped.
- Hermes-importing suite: `python -m pytest /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q -p no:cacheprovider` — 264 passed.

## Notes

- The system prompt is not normally a tree block; it is explicitly described as immutable, and a system row is protected if present in the input messages.
- Pre-existing unrelated worktree changes were preserved. No processes were restarted; no commit or push was made.
