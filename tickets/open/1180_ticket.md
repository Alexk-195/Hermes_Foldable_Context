# Ticket 1180: Persistently protect context blocks with PRT

## Goal

Add a permanent protection operation to the `context_ops` DSL. The model can mark a current block as protected; from then on, no lynx_blocks operation or automatic compaction may remove or fold it. The dashboard must visibly identify protected blocks.

Current protections are transient: `message_blocks.protected_blocks()` derives them from recent user messages, tool pairs and the system prompt. `tree_ops._Call.check_removable()` applies them to FLD, DRP and LOD replacement, while `compaction._protected()` supplies the set used by emergency folds. Persistent protection must be included in both paths. The store is append-only and records every op.

## Interface

- Add `PRT <ids>` (`PROTECT <ids>` as a case-insensitive long alias), using the existing ID/list/range syntax.
- A PRT operation marks the named block IDs in the calling session's current frontier. It is non-destructive: it writes the protection record and an `ops` row, but does not alter block content or the frontier. It may protect a block that is transiently protected by the current-turn rules.
- Protection is permanent for that block in that session for as long as the database exists. There is no unprotect operation.
- Repeating PRT for an already protected block is idempotent and reports that it was already protected; do not insert duplicate protection records.
- The dashboard marks protected block rows with a clear `protected` indicator and shows the permanent-protection status in the selected block's detail view. The read-only data response must include the protection flag.

## Rules

- Persist protection in an append-only database table keyed by session and block ID, including the PRT operation ID/time. Add it to the store's append-only triggers/table list; never update or delete protection records.
- Resolve PRT IDs against the calling session's current frontier. Unknown or non-frontier IDs reject that PRT line without marking any IDs in that line; other lines in the `context_ops` call continue as usual.
- Merge persistent protections with existing transient protections everywhere blocks can leave the frontier:
  - `FLD` and `DRP` reject an operation if any selected block is protected (all-or-nothing, including ranges and tool-pair expansion).
  - `LOD ... replace=...` rejects replacement of any protected block.
  - Emergency/automatic folds in `compaction.py` skip protected blocks and their inseparable tool-pair unit. If nothing else can be folded, preserve the existing no-progress behavior.
- Exclude permanently protected blocks from `notices.candidates()` so cleanup notices do not recommend an impossible fold.
- Do not change the existing transient `protect_users`, `protect_pairs`, system-prompt or in-progress-tool protection semantics.

## Also update

- `ops_parser.py`: grammar, `PRT`/`PROTECT` canonicalization and parsed operation type.
- `tree_ops.py`, `tree_store.py`, and `context_ops_tool.py`: persistence, validation, result text and integration with the current protection set.
- `compaction.py` and `notices.py`: emergency-fold and cleanup-candidate behavior.
- `context_ops_tool.py` tool schema, `engine.py` system prompt, syntax reminders/notices, and relevant docs/README: describe PRT as permanent and explain that protected blocks cannot be folded or dropped.
- Dashboard data/UI and tests: protected badge in the block row and protection status in block details.

## Tests

- Parser accepts `PRT` and `PROTECT`, including lists and ranges; malformed/unknown syntax returns a per-line error without raising.
- PRT marks current-frontier blocks without changing their content or frontier; protection survives closing and reopening the store, and is scoped to the correct session.
- Repeated PRT is idempotent. Invalid or non-frontier IDs do not partially mark blocks on that line.
- Applied and rejected PRT operations are logged; a failed PRT leaves no protection record.
- Protected blocks are rejected by direct FLD, DRP, and LOD replacement, including partial ranges and tool-pair expansion; transient protection behavior remains unchanged.
- Emergency `compress_rows` and in-loop emergency folds skip persistently protected blocks. When all candidates are protected, existing no-progress behavior remains.
- Cleanup-notice candidates omit permanent protections.
- Dashboard read-only responses flag protected blocks; the UI displays the status in both the row and detail view.
- Append-only tests confirm protection records cannot be updated or deleted.
- Full plugin suite stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
- `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` untouched.

## Related tickets

- #1010 (append-only store and protection rules)
- #1013 (context_ops parser)
- #1014 (operation semantics)
- #1015 (transient protection calculation)
- #1016 (emergency compaction)
- #1021 (protection rejection messages)
- #1160 (dashboard)
