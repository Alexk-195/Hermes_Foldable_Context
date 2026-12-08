# Ticket 1026: DRP always allowed, u= optional

Sub-ticket of 1010. User decision: the model decides itself when to drop; DRP is allowed for every unprotected
block, also originals, without a user request. `u=` becomes optional. See 1010 decision 5 and the DRP row of the
operations table.

## Tasks
- `tree_ops.py`: remove the rule that an original (leaf) can only be dropped with `u=`. Protection rules and
  tool-pair completeness stay.
- Without `u=`: the block leaves the frontier, state `dropped`, still loadable by its ID (LOD).
- With `u=`: as today, `u=` must be a real user message, `authorised_by` edge, and the block is no longer loadable
  or searchable.
- LOD of a block dropped without `u=` works; LOD of a block dropped with `u=` is rejected with a clear message.
- Update the tool description and notice text (DRP is a normal way to remove what is no longer needed; FLD keeps a
  stub, DRP does not) and the tests.

## Acceptance Criteria
- [ ] DRP of an unprotected original without `u=` is applied and the block stays loadable (test)
- [ ] DRP with `u=` makes the block unloadable; an invalid `u=` is rejected (tests)
- [ ] Protected blocks and incomplete tool pairs are still rejected (tests)
- [ ] All existing tests still pass

## Notes
- Simple ticket: handed to the dev Hermes agent (delegation rule in 1010), after 1021.

## Related Tickets
- Blocks: none
- Blocked by: 1021 (same files)
- Related: 1010 (parent), 1020 (LOD of copies)
