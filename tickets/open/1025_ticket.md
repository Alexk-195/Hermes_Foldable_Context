# Ticket 1025: LLM abstracts for large leaves as abstract_of blocks

Sub-ticket of 1010. Decided with the user: every larger piece of content should always have a summary available. Inner nodes already
have one (FLD stub, SUM text, and emergency summaries from 1024). This ticket adds abstracts for large leaves.

## Tasks
- For every leaf above a size (setting, e.g. 5 000 characters) create an abstract through the summariser in the
  background after registration (outside the write lock, never blocking a request).
- Store it as its own block (`blocks/<B-ID>.md`, kind `abstract`) with an edge `abstract_of` to the leaf: read-only,
  traceable, indexable with lynx_index like any block. No front matter in block files (decided earlier).
- Use abstracts in stubs, emergency summaries (1024) and notices when available; headlines remain the fallback.
- Log usage of every abstract call; make the feature switchable in the settings (1019).

## Acceptance Criteria
- [ ] Large leaves get an abstract block with an `abstract_of` edge; small ones do not (tests)
- [ ] Abstract creation never blocks a request or holds the write lock (test)
- [ ] Stubs and emergency summaries use abstracts when present (test)
- [ ] All existing tests still pass

## Related Tickets
- Blocks: -
- Blocked by: 1024
- Related: 1010 (parent), 1018 (run where it was found)
