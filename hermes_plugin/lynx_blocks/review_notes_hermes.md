# Review notes: `message_blocks.py`

1. Resolved: fixed in 1023, test in 1031

2. **Alignment check may accept mismatched same-shape rows** — `message_blocks.py:265–275`, with positional mapping at 295–310. `_aligned()` checks only role, `tool_call_id`, and tool-call IDs; two same-role rows with no calls can be reordered or have different content and still pass. `build_request()` then associates API rows with block IDs by index. If callers can supply such divergent rows, a block ID can be attached to the wrong message; if this cannot happen by contract, document that invariant. Otherwise, add a stable correspondence check or fail open.
