# lynx_blocks — Hermes ContextEngine plugin

Persistent, traceable context trees for long-running Hermes agent sessions. The model edits its own context through a `context_ops` tool; nothing is ever deleted from the store (DRP, also with `u=`, removes blocks only from the context, not from the store), and every operation, applied or rejected, is logged.

## What it does

- Renders each request from the frontier of an append-only tree of knowledge blocks (leaves = original messages; inner nodes = fold stubs and summaries).
- `context_ops` DSL: `FLD` (fold into a stub), `LOD` (load back, whole blocks or line ranges), `DRP` (drop from context, keep loadable), `SUM` (LLM summary), `SRC` (FTS5 full-text search over all blocks).
- Storage: SQLite for IDs, metadata, edges and the op log; read-only Markdown files per block; typo-safe block IDs (Crockford Base32 + Luhn mod 32).
- Fill-level machinery: cleanup request at ≥ 50 % fill (turn start via `pre_llm_call`, or a trailing request-only message in a tool loop), emergency fold at > 90 % back to a 50 % target, in-loop folds inside `select_context`.
- Background LLM abstracts of large leaves, used as headlines and fold summaries; deterministic rendering keeps the prompt cache stable.

## Achievements

- Complete plugin: DSL parser/validation, block store, frontier rendering, protection rules, emergency fold ladder, stepped notices, usage log, abstract worker.
- Survives long tool loops: in-loop emergency folds keep the fill under the emergency line without consuming Hermes compression attempts.
- Large blocks first-class: no per-call LOD size cap, partial line-range LOD, abstract budget handling for reasoning models.
- Prompt-cache friendly rendering with tool-call-only ops; high cache-read rates measured on live runs.
- `SRC` full-text search with bm25 ranking, OR retry, `now:` line and an optional time range.

See docs/paper/lynx_blocks.tex (repo root) for the method, implementation and achievements. Numbers from live runs are in the paper, not repeated here.

License: MIT, see LICENSE at the repository root.
