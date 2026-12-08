# Ticket 1021: Rejection messages for protected blocks name the rule and the way out

Sub-ticket of 1010. Found in the 1018 run, op 339: `FLD B-TKZ,B-TMX TDD workflow loaded: ...` was rejected with
`protected, cannot be changed: B-TKZ, B-TMX`. The rejection was correct: `B-TKZ`/`B-TMX` (a tool call and its
result) was the third-last tool pair of the running turn (K = 3; the running `context_ops` call is protected on
top and not counted; a call with several parallel results counts as one pair). But the message does not say which
rule applies or when the block can be changed, so the model may retry at once or give up for good.

## Tasks
- Every protection rejection names the rule and the way out, one short line per rule, e.g.:
  - last K tool pairs: "B-TKZ, B-TMX: protected as one of the last 3 tool pairs of the running turn; fold them
    after more tool calls or in a later turn"
  - current / last N real user messages: "B-X: protected as one of the last 2 user messages; fold it later"
  - system prompt: "B-X: the system prompt is never changed"
  - the running `context_ops` call: "B-X: the context_ops call in progress cannot be changed"
- Group the blocks of one op by rule, so one op gives at most one line per rule.
- Where the protection is computed (`message_blocks.protected_blocks` / `context_ops_tool.py`) return the reason
  per block, not only a set; `tree_ops.py` uses it in the message. Keep N and K from the settings (1019).
- Same wording in the cleanup notice where it lists foldable blocks, if it mentions protected ones.

## Acceptance Criteria
- [x] Each protection rule has its own message naming the rule and the way out (tests for all four)
- [x] The case of op 339 gives the tool-pair message (test)
- [x] All existing tests still pass

## Related Tickets
- Blocks: none
- Blocked by: 1020 (same files)
- Related: 1010 (parent), 1015 (protection rules), 1018 (run where it was found)
