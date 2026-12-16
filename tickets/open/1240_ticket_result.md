# Ticket 1240 Result

Protected (PRT) blocks now show `PRT` in their ID tag (`[B-x PRT]`, `⟦B-x PRT⟧`, stub `[B-n PRT = FLD B-a..B-d]`), echoed tags are stripped, and the op parser reads every tolerant spelling of an ID like the plain ID. The ticket is not closed and nothing is committed.

## Changes Made
- `tree_store.py`: `Rendered.protected`; `render_block(bid, label, protected)` writes `PRT` after the ID (cache key includes the flag); `render()` reads `protected_ids` once per request.
- `message_blocks.py`: `render_leaf(..., protected)` for `prefix`, `suffix`, `tools_only` (anthropic content blocks too); `build_request` passes `node.protected`; `_TAG` accepts `[B-x PRT]` / `⟦B-x PRT⟧` (blank-tolerant, any case) so echoes are stripped, invented IDs still tolerated. Unprotected blocks render byte for byte as before.
- `ops_parser.py` (tolerant parsing): `_take_ids` accepts `B-x`, `[B-x]`, `[B-x PRT]`, `⟦B-x PRT⟧`, `B-x PRT`, `[B-x] PRT`, any case, in single IDs, lists and ranges (`..`, `...`, `…`, blanks around separators, line ranges and `r=` fields); a `PRT` word right after an ID is part of the tag (never text, never an ID); `:` `;` `,` `.` `-` between IDs and text is dropped; `FLD:` colon after the code and list markers (`- `, `1. `, `> `) are accepted. Glued garbage still falls back to the old strict path (errors unchanged, wrong check character still reported as probable typo). The `_ID_LIKE` guard (ticket 1220) now also strips a leading `[`/`⟦` and is applied to FLD stubs too (`FLD B-a B-b stub` is no longer swallowed). Rejections for missing/invalid IDs, missing stub, ID in text position and unknown op append `; example: <corrected line>`.
- `context_ops_tool.py`: PRT line now says "A block tagged [B-x PRT] is permanently protected: it stays and cannot be folded or dropped" (description 1775 chars, test limit 1800). `engine.py`: same sentence in the system prompt block (593 chars, limit 600; a few words shortened).
- `notices.py`: cleanup notice says "N permanently protected blocks (tag PRT) left out of this list." when N > 0.
- Skill `~/.hermes_dev/skills/productivity/context-cleanup/SKILL.md` (outside the repo) item 4 mentions the tag. READMEs (root, plugin) updated. Dashboard unchanged.
- New tests `hermes_plugin/lynx_blocks/tests/test_prt_tag.py` (render per style, stub/loaded, echo strip, mixed-frontier request for all three styles, table of ~40 ID forms x 7 op shapes x 3 code spellings, rejections with example, notice count).

## Testing
Full suite with Hermes on PYTHONPATH: 1447 passed, 23 skipped (counts differ from the 575 baseline given in the task; no failures). Without Hermes: all pass, Hermes-dependent skipped.

## Cache effect (measured as far as the data allows)
Data: `~/.local/share/lynx_blocks/lynx_blocks.db` holds exactly one PRT (session 20261210_234309_19114cda, block 4046, op 1802), recorded with the OLD rendering (no tag), so the usage table cannot show the effect of the new tag; it only shows the baseline:
- call 411 (before PRT): prompt 254183, cache read 249674 (98.2%), write 4506
- call 412 (after PRT, tag not rendered): prompt 254426, cache read 254180 (99.9%), write 243
Reasoned from the code: the tag change happens once, when the block is protected; the prompt prefix changes from that block on, so everything after it is cache-written once instead of read. Block 4046 is a fold stub at frontier position 0 of 422, i.e. the worst case: the next request would have rewritten about 254k tokens (about 1.25x write price instead of 0.1x read) once. A block protected near the end (typical: a fresh tool result) costs only the tokens after it. For scale: of 1372 recorded main calls above 20k prompt tokens, 150 (11%) already read less than half from cache (folds and emergency folds change the prefix the same way). So the cost is one extra partial cache miss per PRT, comparable to a fold, large only when a block near the start is protected. Not large enough on average to switch to the fallback (`protected: ...` line in the notice), which remains an option if the owner prefers a stable prefix.

## Notes
- `fill_chars`/`_fill` estimate counts the unprotected form (4 characters less per PRT block); an estimate only.
- Not run: gateway or tmux Hermes (not restarted), hermes_dev untouched, viewer.host untouched.
