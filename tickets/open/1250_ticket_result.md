# Ticket 1250 Result

Implemented in the working tree (not committed, ticket not closed). Plugin suite: 1483 passed, 23 skipped (baseline 1447 + 36 new tests in `tests/test_lst_1250.py`).

## Changes Made
- `LST` / `LIST` (`ops_parser.ListOp`, `tree_ops._Call.list_blocks`, `search.block_row`): without IDs the whole context in context order; with IDs or a range exactly those blocks. Rows: ID, kind, role, size, `PRT` or `protected: <rule>`, first line (80 chars). Read only, no frontier snapshot, logged in `ops`. Row cap setting `ops.list_rows` (default 100; `settings.py`, `config.example.yaml`, CONTRIBUTING table), the result says how many rows are left out and gives a narrowing range. Tolerant: all ID spellings of ticket 1240, IDs separated by blanks form a list, words that are no ID are the free text, a block that is not in the context is listed with a note, unknown IDs are skipped with a note (no rejection). Dashboard knows the `LST` op class.
- Resolved ranges: `OpResult.resolved` ("B-a..B-b = 14 blocks (B-a, B-c, ... B-b)", first 3 and last 3 above 12 blocks) in the result line of FLD, DRP, LOD (also `replace=`), PRT, LST, applied and rejected; rejections already named the blocking blocks, now with the rule. The suggestion check does not add to the reported ranges.
- Protection summary: `notices.protection_summary`, one line in the cleanup notice (`protected now: current and last 2 user messages, newest 3 tool pairs, the running context_ops call, 4 PRT`); the syntax reminder names `LST`. No tag change for unprotected or transiently protected blocks (test compares the rendered request before and after).
- Rejection rules: one table `ops_parser.RULES` (system, user, recent, running, PRT, pair, context, limit, load). The system prompt block and the tool description are built from it (`rule_list`), the README table and the skill list all of them in full. Every such rejection now ends with `(rule: <name>)` (`_Reject(message, rule)`, `tree_ops.rule_of` maps the protection reasons of `message_blocks.protected_blocks`). Rules derived from `tree_ops.py`, `ops_parser.py`, `message_blocks.protected_blocks`; `compaction.py` has no op-rejection rules of its own. Consistency tests: every reason the code produces carries a rule of the table, every `rule_tag`/`_Reject(..., "rule")` in the source (AST scan) is in the table, system block, tool description, README and skill name every rule.
- Stub guidance: in tool description and skill. Optional warning implemented (`stub is 16 chars for 24000 chars folded; LOD B-x brings the detail back`, only for stub < 1 percent and folded size > 20000, never a rejection).
- Skill `~/.hermes_dev/skills/productivity/context-cleanup/SKILL.md` edited (LST, rules, stub guidance; removed the stale `u=` sentence).
- Parser: `- LST` / `1. LST` (list marker before a code without arguments) is now read too.

## Sizes (characters)
| text | before | after |
|------|--------|-------|
| tool description `prefix` (the only style the old test measured) | 1775 | 1905 |
| tool description `tools_only` (the default style) | 1960 | 2090 |
| system prompt block | 599 | 664 |

## Testing
`PYTHONPATH=/home/mint/hermes_dev $PY -m pytest -q hermes_plugin/lynx_blocks/tests` gave 1483 passed, 23 skipped. New: parser (spellings, blanks, words), LST (frontier, range, cap, protected, folded, unknown), resolved ranges (short and long form, rejected, LOD/PRT), summary line, cache-prefix check, stub warning, rule consistency.

## Notes
Deviations:
- Length limits raised. The old test measured only the `prefix` style (< 1800) while the default `tools_only` text was already 1960. The test now checks all three styles (< 2100) and the system block limit is 680 instead of 600 (664 used). Other wording was shortened (SRC/LOD/DRP/PRT sentences, the old "Protection:" paragraph replaced by the rule list); the added content (LST, rules, stub guidance) did not fit into the old limits.
- Rule names are short keys (`user`, `recent`, ...), and "running" is a separate rule from "recent". The `context` rule covers unknown IDs, folded/dropped blocks and bad range ends. Syntax errors carry a usage example, not a rule.
- The system block says "SRC searches all stored blocks" (dropped "also folded and dropped ones"); `test_search.py` assertion adjusted.
- The dashboard child-list row (`viewer._child_lines`) was not changed; LST uses its own row builder in `search.py` with the same columns instead of importing the viewer.
- Rules in the system block are generic ("current and last user messages"); numbers (2, 3, 200, 50, 1500) are in the tool description (defaults of the settings, not read from a changed config).
