# Ticket 1012: Block ID codec: B- prefix, Crockford Base32, Luhn mod 32

Sub-ticket of 1010. Port the typo-safe UID scheme of lynx_index to Python for block IDs. Decision 4 in ticket 1010.

## Tasks
- Read the reference implementation with the `lynx_index_local` MCP server (source `lynx_index`):
  `lynx_index/src/lynxindex/CrockfordBase32Luhn32.java`, `lynx_index/src/lynxindex/Uid.java`, their tests
  (`lynx_index/src/test/CrockfordBase32Luhn32Test.java`) and lynx_index ticket 2880. (Reading timed out once;
  retry, or read the files on disk if the server allows.)
- Implement `hermes_plugin/lynx_blocks/block_id.py`: encode a block row number (machine-wide, see 1010
  "Block ID creation"; allocation itself is in 1014) to `B-<payload><check>`,
  decode with validation. Accept lower case and the Crockford lookalikes (`I`, `L`, `O`), like lynx_index.
- Two distinct errors: wrong shape or check character -> "invalid ID (probable typo)"; this module cannot know
  existence, so "unknown ID" is raised by the database layer (1014).
- Parse ranges `B-a..B-d` and lists `B-a,B-b` into ID lists (used by 1013).

## Acceptance Criteria
- [x] Same test vectors as the Java tests give the same strings (payload and check character)
- [x] Every single-character typo and every swap of two neighbouring characters is detected (test over many IDs)
- [x] No import from Hermes; tests run with pytest in this repo

## Related Tickets
- Blocks: 1013, 1014
- Blocked by: -
- Related: 1010 (parent)
