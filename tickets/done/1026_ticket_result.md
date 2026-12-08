# Ticket 1026 Result

DRP now drops unprotected originals with or without `u=`. Optional real-user authorization still records the edge and prevents later loading.

## Changes Made

- Removed the original-leaf-only `u=` rejection; protection and complete tool-pair checks remain unchanged.
- Kept validation of supplied `u=` and its `authorised_by` edge; tests verify plain DRP is LOD-readable and authorized DRP is not.
- Updated DRP/FLD documentation and notice wording; added coverage for invalid `u=`.

## Testing

- Pure suite: 216 passed, 5 skipped.
- Hermes-importing suite: 264 passed.

## Notes

No changes to `max_load_chars`; ticket 1020 remains out of scope. No processes restarted; no commit or push performed.
