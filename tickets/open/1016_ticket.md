# Ticket 1016: Compaction: compress() ladder, durable commit, overflow and hygiene

Sub-ticket of 1010. Make every Hermes compaction path work with our engine. Ticket 1010: "How the plugin works" points 3 and
5, "Compaction configuration", "Engine methods to implement"; analysis in `tickets/done/1002_ticket_result.md`.

## Tasks
- `should_compress` / `should_compress_info` on our own fold-aware size; True only above the emergency line.
- `should_compress_preflight` True when the frontier differs from Hermes' stored rows; `compress()` writes
  the stubs into the stored list (at most one commit per turn); record the committed op only after Hermes
  accepted the result.
- Emergency ladder in `compress()`: always shrink by more than 5 % while keeping block IDs.
- `update_model` (high `threshold_tokens`), `has_content_to_compress`, `emit_automatic_compaction_status = False`.
- Tests from the E2E plan in 1002 section 7: preflight commit, overflow error, gateway hygiene with a
  5,001-row transcript, `enabled: false` negative case.

## Acceptance Criteria
- [x] Overflow and gateway hygiene go through our `compress()` and never end in `compression_exhausted` (tests)
- [x] After a durable commit our rendering of the messages is unchanged (test; Hermes' rebuilt system prompt excluded)
- [x] The built-in `ContextCompressor` is never used while `context.engine: lynx_blocks` (assert in tests)

## Related Tickets
- Blocks: 1018
- Blocked by: 1015
- Related: 1010 (parent)
