# Ticket 1190: DRP reasons and richer operation details in the dashboard

## Goal

Let `DRP` carry an optional human explanation, and show operation timestamps and fold outputs clearly in the dashboard. Improve list readability with role- and operation-specific colors.

## Findings

A read-only query of `/home/mint/.local/share/lynx_blocks/lynx_blocks.db` found 41 `ERR` rows, 17 rejected `DRP` rows and 85 applied `DRP` rows at ticket creation time. Rejection reasons include IDs/range endpoints that are no longer in the current frontier (often folded or dropped) and blocks protected as part of a recent tool pair. `ERR` examples include invalid IDs and unexpected trailing text after DRP IDs. The current parser usage is `DRP <ids> [u=<id>]`; `ops` already stores `raw`, `parsed`, machine `reason`, `result` and `created_at`.

The dashboard currently sends `created_at` as a raw epoch value for display. Applied FLD outputs are represented by blocks whose `block_files.op_id` points to the producing operation; their contents are in the immutable block files.

## Interface

- Extend DRP syntax with an optional free-text reason:
  `DRP <ids> [u=<id>] [reason=<text>]`
  - `reason=` is a DRP-only field and consumes the remainder of the line, including spaces. A `u=` author field must precede it; any later `u=...` string remains ordinary reason text, not author metadata. Existing `DRP <ids>` and `DRP <ids> u=<id>` syntax remains valid.
  - Reject empty reasons, malformed fields and reasons longer than `OpsLimits.max_text` (default 1500 characters) with an actionable usage message. Reason text is explanatory metadata only: it does not bypass block validation or change whether a DRP is accepted.
  - Preserve the user reason in the parsed operation data and raw command. Do not overwrite `ops.reason`, which remains the machine-generated success/rejection detail. The dashboard operation detail must show the user reason distinctly from the machine result/rejection reason; parser `ERR` rows have no parsed data, so display their raw command and machine error.
- In the operation detail pane, render operation time as a readable date/time in the server's local timezone (include timezone abbreviation where available), not a bare epoch. Keep the underlying timestamp available for data/API consumers.
- For each applied FLD operation, show the returned fold block ID and its complete summary text in the operation detail pane. Resolve outputs only for applied FLD rows by matching `block_files.op_id` and `blocks.kind = 'fold'`; rejected FLD operations have no output block and should not show a fabricated one. Support multiple output blocks defensively if the data model returns them.
- Style context-block rows with distinct, accessible background colors by role: user, assistant and tool; unknown/system roles use a neutral style.
- Style operation rows with distinct, accessible colors by operation code (`FLD`, `LOD`, `DRP`, `PRT`, `SRC`, `ERR`, and legacy/unrecognized codes). Use a fixed whitelist for CSS classes and a neutral fallback for legacy/unknown codes. Rejected results must remain clearly marked independently of color. Keep readable text contrast and retain visible code/result labels; selection styling must remain visible over role/op colors.
- Do not change the dashboard's read-only data access or its load/Refresh-only fetch behavior.

## Rules

- Extend `DropOp`/parser, `_parsed(op)` and relevant tool descriptions/system guidance so the model knows the reason syntax and field order.
- Parse `reason=` specially within DRP rather than adding it to the shared generic field names (which would change FLD/LOD free-text handling). Update DRP usage/docs and preserve the reason in rejection-suggestion lines.
- Keep user-supplied DRP reason separate from system validation text, especially for rejected requests; never hide or replace the actual rejection reason.
- Dashboard queries must remain SQLite read-only (`mode=ro`); do not instantiate `Store`. Read FLD summaries from the existing block files and escape them as text.
- Keep old operation rows with no DRP reason, no FLD output match, or legacy op codes renderable.

## Also update

- `ops_parser.py`, `tree_ops.py`, `context_ops_tool.py`, and `engine.py`: DRP grammar/data and model-facing syntax.
- `viewer.py`: operation payload/detail formatting, readable timestamp, FLD output lookup and row styling.
- `hermes_plugin/lynx_blocks/README.md`: document the optional DRP reason syntax and dashboard details/colors.
- Add focused parser, operation, read-only query and UI tests under `hermes_plugin/lynx_blocks/tests/`.

## Tests

- Old DRP forms still parse. `reason=` accepts multiword text to end of line after optional `u=`, is stored as parsed metadata, and appears separately in the dashboard. Empty, malformed, duplicate author fields and over-limit reasons return clear errors. A later `u=...` token remains part of the reason and is not parsed as an author field. DRP rejection suggestions preserve `u=` and `reason=`. A user reason never masks a rejected DRP's machine-generated reason; FLD/LOD free text still behaves exactly as before.
- Regression tests cover representative database findings: stale/folded/non-frontier IDs and transient protected tool-pair rejection; these still reject with their existing explanations.
- Operation details show a readable server-local timestamp with timezone abbreviation where available and preserve the raw epoch in the JSON data.
- Applied FLD detail resolves only `fold` outputs by `block_files.op_id` and shows their IDs and full summaries; rejected FLD shows no output block. Missing/legacy relationships degrade gracefully.
- User, assistant and tool block rows have distinct role classes/colors. Operation codes have stable distinct classes/colors; rejected rows stay visibly marked; unknown and legacy op codes render with a neutral fallback.
- Viewer requests remain read-only and continue to fetch only on load or explicit Refresh.
- Full plugin suite stays green:
  `cd /home/mint/hermes_dev && HERMES_HOME=$(mktemp -d) LYNX_BLOCKS_DB=<tmp> LYNX_BLOCKS_CONFIG=<tmp> scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q`
- `./context.py` exits 0.

## Constraints

- Plugin only. Do not commit; the reviewer does.
- Never touch `~/.hermes` or `/home/mint/hermes_agent`. Do not start Hermes.
- Leave the pre-existing untracked `fable_review.md` and tickets #1150–#1180 untouched.

## Open questions

- The proposed syntax uses `reason=` as a final, unquoted free-text field. If quoted/escaped reasons or a short alias are desired, decide before implementation; default is no quoting and no alias.
- Colors are semantic and accessible, but exact shades are left to the implementation; rejected state must remain visible without relying on color alone.

## Related tickets

- #1013 and #1014 (operation parsing/semantics)
- #1160 (dashboard)
- #1170 (operation statistics and commands)
- #1180 (permanent block protection)
