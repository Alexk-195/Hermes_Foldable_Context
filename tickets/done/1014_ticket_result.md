# Ticket 1014 Result

The knowledge tree is implemented as pure Python (no Hermes import): a store module (SQLite database in WAL mode,
read-only block files, leaf registration, rendering, tree walks, frontier history) and an op module (`apply_ops`
with FLD, LOD, DRP and SUM semantics). Ranges are now kept as endpoints by the parser and resolved in frontier order.
The block write order was changed as instructed by the main agent (see Notes, decision 1).

## Changes Made
- `hermes_plugin/lynx_blocks/block_id.py`: `parse_id_list` replaced by `parse_id_items(text, max_items)`; ranges stay `IdRange(start, end)`
  items next to plain `int` IDs (not expanded, `end` < `start` is allowed here); new `format_item`; `DEFAULT_MAX_ITEMS`.
- `hermes_plugin/lynx_blocks/ops_parser.py`: op `ids`/`r`/`c` are lists of `int | IdRange`; `OpsLimits.max_ids` counts items; the
  "range end smaller than start" check is gone (moved to resolution); the c/r overlap check covers plain IDs only (resolved overlap is checked in 1014); `u=` must be one plain ID.
- `hermes_plugin/lynx_blocks/tree_store.py` (new): `Store`, `Leaf`, `Rendered`, `open_store`, `StoreError`, `span`, `db_path_from_env`.
  - `Store(db_path=None)` opens/initialises (path from `LYNX_BLOCKS_DB`, default `~/.local/share/lynx_blocks/lynx_blocks.db`, `blocks/` next to it), WAL, `busy_timeout` 30 s.
  - `register_leaves(session, [Leaf(role, content, message_uid, pair_uid)], turn)`, `register_leaf(...)` (idempotent per `message_uid`).
  - `frontier(session)`, `frontier_at(session, op_id)`, `render(session, op_id=None) -> [Rendered(block_id, kind, role, text)]`, `render_block(id, label="")`,
    `fill_chars(session, op_id=None)`, `latest_op_id(session)`, `content(id)`, `info(id)`, `children(id)`, `targets(id, edge_kind)`, `authorised_by(id)`,
    `pair_group(id)`, `walk_leaves(id)`, `op_log(session)`, `log_usage(...)`, `find_broken()`, plus the write primitives `reserve`, `write_file`, `transaction`, `mark_unused`.
- `hermes_plugin/lynx_blocks/tree_ops.py` (new): `apply_ops(store, session, ops, *, author, turn, protected, is_real_user, summariser, max_ids, max_load_chars, room_chars) -> [OpResult]`, `format_results`.
- Tests: `tests/test_tree_store.py`, `tests/test_tree_ops.py` (new), `tests/test_block_id.py` and `tests/test_ops_parser.py` updated for ranges.
- `tickets/open/1010_ticket.md`: "Order of writes" row of "Block storage" updated.
- `tickets/open/1014_ticket.md`: criteria ticked.

## Testing
`cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
gives `117 passed in 4.60s`.
Covered: every op applied and rejected (group fold, LOD of inner nodes and originals, user-requested DRP), ranges across other sessions' blocks,
tool pairs, protection, size limits, append-only triggers on every table plus a source scan, files unchanged and mode 444, no content in the database
(rows and raw bytes incl. WAL), walk to leaves, rebuild of every past frontier, 8 threads writing in parallel (no `database is locked`), 4 processes
allocating in parallel (100 distinct IDs), write order a/b/c, broken-block detection, failed call rollback.

## Notes
### Decisions
1. **Write order** (binding instruction): (a) `blocks` row inserted and committed in its own short transaction (`Store.reserve`), which fixes the number; (b) file written
   (temp, `fsync`, chmod 444 *before* the rename so the final name is never writable, rename; an existing file is never overwritten, `StoreError`); (c) one transaction for `block_files`,
   state, edges, frontier and `ops`. `apply_ops` reserves one number per FLD/SUM/LOD op up front (before its transaction); numbers of rejected ops, or of a failed call, get state `unused`
   and are never used again (cost: a rejected FLD/SUM/LOD burns one ID). Files of new nodes are written inside the call's transaction, after their row is committed and before their rows in step c.
   Broken = row without `block_files` row and not `unused`, or file missing: `Store.find_broken()`.
2. Because size and hash are only known with the content, and rows cannot be updated, `size`, `content_hash` and the creating op moved from `blocks` to a new table `block_files` (written in step c).
   A number without a `block_files` row is "unknown ID" (reserved, unused or broken).
3. The B-ID is never stored; it is `block_id.encode(rowid)`.
4. Tool-pair link: column `blocks.pair_of` (block of the assistant message with the call) set on the tool result; `Leaf.pair_uid` names the call by `message_uid` (works inside one batch). The pair is the call plus all results pointing to it; FLD, SUM `r=` and DRP must contain all members that are in the context.
5. Frontier history: a full snapshot per op that changes the frontier (`frontier.op_id`); registering leaves writes an op row with code `REG` (author `engine`), so the frontier is versioned per op. `frontier_at(session, op)` takes the newest snapshot at or before `op`.
6. Ranges: resolved in frontier order for every op; both ends must be in the context, end must not come before start; result in context order for FLD/SUM/DRP, in written order for LOD. `max_ids` (default 200, `OpsLimits.max_ids`) applies after resolution. Plain IDs of FLD/SUM `r=`/DRP must be in the context ("unknown ID" vs "not in the current context (folded into B-n)"); LOD and SUM `c=` need only exist. A range in LOD also needs both ends in the context.
7. FLD/SUM/DRP are all-or-nothing per op; LOD validates each reference alone (bad ones listed in `reason`, valid ones loaded; rejected if none left). Parse errors (`LineError`) are logged as rejected ops with code `ERR`.
8. Stub placement: new node at the position of the first source in context order (lists are sorted by context position). Single-block FLD allowed. Stub source list rendered from `fold` edges: up to 4 IDs listed, more as `B-first..B-last` (informational; sources need not be consecutive in number). Summary: `[B-n] text [sources: B-a, B-b]` (all listed, from `summary` edges). Files hold the stub/summary text only; the suffix is rendered.
9. DRP: stubs, summaries and `loaded` blocks drop freely (state `dropped`, no `authorised_by` edge unless `u=` given); a `leaf` needs `u=` that is a `leaf` with role `user`, passes `is_real_user`, is not itself dropped by the op; `authorised_by` edge from every dropped block. DRP acts only on blocks in the context and obeys protection and tool-pair rules. A user-dropped block is not loadable and not readable as SUM `c=`.
10. LOD: an inner node (fold/summary) loads its children one level (also when it is not in the context, e.g. dropped stub); a leaf/loaded block not in the context loads itself; a leaf already in the context is skipped. Items are rendered `[LOD B-x] content` (inner children keep their stub form `[LOD B-c = FLD ...] stub`), joined by a blank line into one `loaded` block with `loaded_from` edges to the items (not to the requested node) appended to the frontier. `OpResult.content` has the text. Size = rendered characters. `max_load_chars` (default 20000) and `room_chars` (None = no limit) are cumulative over all LOD ops of one call; the rejection lists every item with its size. Nothing is loaded if too large.
11. SUM: (review fix) the summariser runs *before* the write transaction. `apply_ops` resolves and validates each SUM read only against the frontier at the start of the call, calls the summariser only if valid (invalid SUMs never trigger a call), and keeps the text with the blocks it used. In the transaction the text is used only if `r`/`c` resolve to the same blocks; otherwise the op is rejected with "r=/c= blocks changed by an earlier op in this call; send SUM in a separate call". Tests: a summariser that writes through a second connection (0.2 s timeout) succeeds, no call for invalid SUM, rejection after an earlier op. `summariser(context_texts, replace_texts, focus) -> str` gets rendered texts with `[B-x]` prefixes; exceptions, empty text, no summariser, or `len(text + sources suffix) >= total rendered size of the r nodes` reject the op. `c` and `r` must not overlap after resolution.
12. Protection inputs: `protected` is a set of block numbers, `is_real_user` a callable or set. A protected block also protects its tool pair (the pair rule then rejects partial ops).
13. The `ops` table stores the raw DSL line as ticket 1010 requires, so FLD stub text and SUM focus appear there; `parsed` holds codes and IDs only. Block content (messages, loaded text, summaries) is never in the database.
14. Stale temp files (`*.tmp-<pid>-<x>`) from a crash during step b are never deleted (no code path deletes files); they are harmless.
15. One `Store` = one connection, one thread. Caches (file content, rendered text) are safe because numbers are never reused.
16. `usage` has a small `log_usage` helper; no logic beyond the insert.

### Final schema
| Table | Columns |
|---|---|
| `blocks` | `id` INTEGER PRIMARY KEY AUTOINCREMENT (the B-ID is computed from it), `session`, `message_uid` (unique when not null), `role`, `kind`, `created_at`, `pair_of` |
| `block_files` | `block_id` PK, `size` (characters), `content_hash` (sha256 of the file), `op_id` (creating op) |
| `block_state` | `id` AUTOINCREMENT, `block_id`, `state`, `node` (inner node it belongs to), `op_id` |
| `edges` | `id` AUTOINCREMENT, `from_block`, `to_block`, `kind`, `position`, `op_id` |
| `frontier` | `session`, `op_id`, `position`, `block_id`, PK (`session`, `op_id`, `position`) |
| `ops` | `op_id` (assigned before the row is written, from the sequence), `session`, `turn`, `code` (`FLD LOD DRP SUM REG ERR`), `raw`, `parsed` (JSON), `author`, `result`, `reason`, `fill_before`, `fill_after`, `created_at` |
| `usage` | `id`, `session`, `api_call`, `prompt_tokens`, `cache_read_tokens`, `cache_write_tokens`, `rendered_size`, `created_at` |

| Column | Values |
|---|---|
| `blocks.kind` | `leaf`, `fold`, `summary`, `loaded` |
| `block_state.state` | `visible`, `folded`, `summarized`, `dropped`, `unused` (new: reserved number never used) |
| `ops.author` | `main_llm`, `emergency_compress`, `engine` (leaf registration) |
| `ops.result` | `applied`, `rejected` |
| edge `kind` | `fold`, `summary`, `context`, `loaded_from`, `authorised_by` |

Every table has `BEFORE UPDATE` and `BEFORE DELETE` triggers that abort (`lynx_blocks: append-only`).

### Not done / for later tickets
- The `loaded` block is created by LOD itself; 1015 decides how the `context_ops` tool result and that block relate in the rendered context.
- The 1010 "Database schema" tables and the "Order of writes" row now match the code.
