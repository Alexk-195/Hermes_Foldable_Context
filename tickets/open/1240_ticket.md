# Ticket 1240: Show the PRT protection flag to the model in the block tag

Today a permanently protected (PRT, ticket 1180) block is rendered like any other: `[B-x] text`. The model only
learns of the protection from its own PRT result or from a rejected FLD/DRP line ("permanently protected (PRT); it
cannot be folded or dropped"), and a rejected op fails the whole line (all-or-nothing). After a long session, or after
the PRT result was itself folded away, the model has no cue which blocks it protected. The cleanup notice skips PRT
blocks (`notices.py`) but does not say so.

Decision (owner): mark protected blocks in the ID tag with plain ASCII, `[B-x PRT] text`. No emoji (token cost,
tokenizer and model compatibility). Same word as the op, so the model needs no extra explanation.

## Scope
1. **Render.** Every place that renders an ID tag for a block in `store.protected_ids(session)` writes `[B-x PRT]`:
   `render_leaf` (styles `prefix`, `suffix` `⟦B-x PRT⟧`, `tools_only` for user and tool messages) and stub, loaded and
   summary nodes (`render_node` / the node text). `build_request` already has the store and the session; pass the
   protected set once per request (one query, not one per block).
2. **Echo stripping.** `_TAG` in `message_blocks.py` accepts only `[B-x]`. Extend it to `[B-x PRT]` / `⟦B-x PRT⟧` so an
   echoed protected tag (also a model that writes `[B-x PRT]` for a block it just protected) is stripped like an echoed ID.
   Keep the invented-ID tolerance (wrong check character).
3. **Op parser.** `FLD`, `LOD`, `DRP`, `PRT` accept `B-x` only; make sure `B-x PRT` copied from the context is not
   misread (the `_ID_LIKE` guard of ticket 1220, the id list parser, `PRT` as a word after an id). Add tests.
4. **Texts.** One sentence in the `context_ops` tool description and the system prompt block: "A block tagged
   `[B-x PRT]` is permanently protected: it stays and cannot be folded or dropped". Keep the tool schema under the
   length test (< 1800 chars) and the skill `context-cleanup/SKILL.md` in step.
5. **Notices.** The cleanup candidate list may say how many PRT blocks it left out (optional, one number).
6. **Dashboard.** No change needed (it already shows PRT); only keep it consistent.

## Cache note (check, do not guess)
The tag of a block changes from `[B-x]` to `[B-x PRT]` once, when it is protected. The prompt-cache prefix changes from that
block on, for blocks already sent. Measure on a recorded session (cache read tokens before and after a PRT) and write the
number into the result. If it is large, rendering the protection only in a notice line instead is the fallback (one line
`protected: B-a, B-b` in the cleanup notice, which sits at the end of the request and keeps the prefix).

## Acceptance Criteria
- [ ] A protected leaf, stub and loaded block render with `PRT` in the tag in all three id styles; unprotected blocks are unchanged byte for byte.
- [ ] An assistant text echoing `[B-x PRT]` or `⟦B-x PRT⟧` is stripped like `[B-x]`.
- [ ] `FLD`/`DRP`/`LOD`/`PRT` lines still parse with ids copied from the context; `B-x PRT` is never read as a text or as two ids.
- [ ] Tool description, system prompt block and skill mention the tag; length test passes.
- [ ] Tests in `hermes_plugin/lynx_blocks/tests` (render per style, echo strip, parser, one request with a mixed frontier); full suite green.
- [ ] Cache effect measured and written into `1240_ticket_result.md`.

## Notes
- Related code: `message_blocks.py` (`render_leaf`, `render_node`, `_TAG`, `build_request`), `tree_store.py`
  (`protected_ids`), `ops_parser.py`, `notices.py`, `context_ops_tool.py`, `engine.py` (system text).
- Why not an emoji: other models may not read it and tokenizers can spend 2-4 tokens on it.

## Related Tickets
- Related: #1180 (PRT), #1220 (uniform syntax)
