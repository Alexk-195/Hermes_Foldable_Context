# Context-Folding: persistent context trees for Hermes agents

The agent is in charge of its own memory. No outside process silently rewrites its history: Lynx Blocks lets the model itself run long tasks — hours, thousands of messages, tool-loop after tool-loop — without uncontrolled automatic compaction firing from the outside. Compaction becomes a deliberate, stepwise act performed by the very mind that needs the knowledge: fold what is cold, keep what is hot, restore anything on demand. Every cut is precise (block by block, line by line), every cut is recorded, and nothing is ever lost — folded content stays one `LOD` away.

As far as we know, this is new: agents have never before edited their own context live, inside a production harness, as part of ordinary tool use — measuring fill levels, receiving step-by-step nudges, and compacting their own window exactly as much as the moment requires. No separate summariser guessing what the next turn needs, no 90 % cliff where the harness panics and rewrites everything. The model simply keeps its own house in order, continuously, while the work proceeds.

Lynx Blocks is a Hermes Agent `ContextEngine` plugin that keeps conversation knowledge in a persistent, traceable tree. The active context is the tree frontier: `FLD` folds blocks into stubs, `SUM` creates summaries, `LOD` restores blocks, and `DRP` removes them from active context without deleting them.

The main model applies operations immediately through the `context_ops` tool. Block content is stored in read-only Markdown files; SQLite stores IDs, metadata, references, and the operation log.

Tooling: `./context.py` prints the project overview for agents (see `CLAUDE.md`). The `Lynx_Search_Agents` MCP server can search open-source agent implementations for implementation details.

## Overview

A long-running agent session accumulates tool results, file reads and reasoning until the context window is full. The standard remedy — automatic compaction by a separate model call — is lossy and untraceable: the summary is written without knowing what the next turn needs, and the original facts are gone afterwards.

Lynx Blocks takes the opposite approach: the model edits its own context. The context sent at every request is the frontier of a persistent, append-only tree of *knowledge blocks*. Leaves are the original messages (user, assistant, tool). Inner nodes are fold stubs and summaries over their children. The model moves the frontier with short line-based operations on a `context_ops` tool:

- `FLD <ids> <stub>` — fold blocks into a short stub (about 500 chars)
- `LOD <ids>` — load folded content back (whole blocks or line ranges)
- `DRP <ids> [u=<user ID>]` — drop blocks from the context; nothing is erased, dropped blocks stay loadable
- `SUM [c=<ids>] r=<ids> [focus]` — summarise blocks with an LLM call
- `SRC <query>` — full-text search (SQLite FTS5) over all blocks, with optional time range

![The block tree and one request rendered from it](docs/figures/fig1_block_tree.svg)

![The operations of context_ops](docs/figures/fig2_four_ops.svg)

Nothing is ever deleted: folds and summaries move the frontier up the tree, loads bring content back down, and every operation, applied or rejected, is recorded. The tree lives in SQLite with read-only content files; block IDs are typo-safe (Crockford Base32 with a Luhn mod-32 check). Because rendering is deterministic, the prompt cache keeps working across turns.

Fill-level machinery keeps a session alive inside tool loops: a cleanup request (appended to the user message at turn start, or as a trailing request-only message in a tool loop) asks the model to fold when fill ≥ 50 %, and an emergency fold folds the oldest unprotected blocks when fill > 90 %, back to a 50 % target.

![Fill level, cleanup requests and the emergency fold](docs/figures/fig3_fill_thresholds.svg)

![Request flow in Hermes, with the tool loop and the trailing cleanup request](docs/figures/fig4_request_flow.svg)

## Achievements

- Working Hermes `ContextEngine` plugin: `context_ops` DSL, block store (SQLite + read-only block files), frontier rendering, protection rules, emergency fold ladder, fill-level notices, usage log.
- Survives long tool loops: in-loop emergency folds and stepped cleanup notices keep the fill under the emergency line without using Hermes compression attempts.
- Large blocks are first-class: LOD without per-call size caps, partial line-range LOD, LLM-written abstracts with budget handling for reasoning models.
- Prompt-cache friendly: deterministic rendering, tool-call-only ops, 92 %+ cache-read rates measured on live runs.
- `SRC`: full-text search over all blocks (bm25, OR retry, `now:` line, optional time range).
- A paper describing the method, implementation and achievements: `docs/paper/lynx_blocks.tex` (built to `lynx_blocks.pdf`).

Limits, stated honestly in the paper: no A/B comparison against the unmodified harness yet, and no synthetic benchmark.

## Layout

- `hermes_plugin/lynx_blocks/` — the plugin (engine, DSL, store, search, settings)
- `docs/figures/` — hand-written SVG figures of the method (see `docs/figures/README.md`)
- `docs/paper/` — the lynx_blocks paper (LaTeX)
- `tickets/` — ticket history (open and done), the project's working log
- `scripts/` — helper scripts (context build, echo-rate analysis, live op watcher)
- `context.py` — prints the project overview for AI agents (see `CLAUDE.md`)

## License

MIT — see [LICENSE](LICENSE).
