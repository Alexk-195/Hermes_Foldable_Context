# Hermes Foldable Context (HFC): persistent context trees for Hermes agents

The agent is in charge of its own memory. By default no outside process rewrites its history (an emergency fold by the engine at 90 % fill is the fallback, and a background worker only adds abstracts): Hermes Foldable Context (HFC) lets the model itself run long tasks — hours, thousands of messages, tool-loop after tool-loop — without uncontrolled automatic compaction firing from the outside in the normal case. Compaction becomes a deliberate, stepwise act performed by the very mind that needs the knowledge: fold what is cold, keep what is hot, restore anything on demand. Every cut is precise (block by block, line by line), every cut is recorded, and nothing is deleted from the store — originals are kept and reachable by ID or `SRC`; loading them back with `LOD` is limited by the fill level.

The idea of a model managing its own context is not new: MemGPT/Letta, AgentFold, Context-Folding and Anthropic's context editing go in similar directions (see the related-work section of the paper). HFC's part is a lossless, addressable and searchable block store behind model-driven folding, integrated into the Hermes Agent harness. The results so far are observations from live runs with one small model, not a controlled evaluation.

HFC is a Hermes Agent `ContextEngine` plugin (implemented as `hermes_plugin/lynx_blocks/`) that keeps conversation knowledge in a persistent, traceable tree. The active context is the tree frontier: `FLD` folds blocks into stubs, `LOD` restores blocks, `DRP` removes them from active context without deleting them, and `PRT` protects blocks permanently.

The main model applies operations immediately through the `context_ops` tool. Block content is stored in read-only Markdown files; SQLite stores IDs, metadata, references, and the operation log.

> **Requirement:** HFC currently needs the `lynx-blocks` branch of the Hermes fork [Alexk-195/hermes-agent](https://github.com/Alexk-195/hermes-agent/tree/lynx-blocks); upstream Hermes lacks the required host hooks.

**Demo:** a recorded session with Inkling 2 Mini driving HFC: [cortexit.de/projekte/hermes-demo](https://cortexit.de/projekte/hermes-demo)

Tooling: `./context.py` prints the project overview for agents (see `CLAUDE.md`). The `Lynx_Search_Agents` MCP server can search open-source agent implementations for implementation details.

## Overview

A long-running agent session accumulates tool results, file reads and reasoning until the context window is full. The standard remedy — automatic compaction by a separate model call — is lossy and untraceable: the summary is written without knowing what the next turn needs, and the original facts are gone afterwards.

HFC takes the opposite approach: the model edits its own context. The context sent at every request is the frontier of a persistent, append-only tree of *knowledge blocks*. Leaves are the original messages (user, assistant, tool). Inner nodes are fold stubs over their children. The model moves the frontier with short line-based operations on a `context_ops` tool:

- `FLD <ids> <stub>` — fold blocks into a short stub (at most 500 chars; shorter is preferred)
- `LOD <ids>` — load folded content back (whole blocks or line ranges)
- `DRP <ids> [<reason>]` — drop blocks from the context; nothing is erased, dropped blocks stay loadable
- `PRT <ids> [<note>]` — protect blocks permanently: they can never be folded or dropped (no undo); the model sees them as `[B-x PRT]`
- `SRC <query>` — full-text search (SQLite FTS5) over all blocks, with optional time range

Every op line has one shape: `CODE <ids> [fields] [<text>]`. The text is the stub of `FLD` (required), the reason of `DRP`, a note on `LOD` and `PRT`.

![The block tree and one request rendered from it](docs/figures/fig1_block_tree.svg)

![The operations of context_ops](docs/figures/fig2_ops.svg)

Nothing is ever deleted: folds move the frontier up the tree, loads bring content back down, and every operation, applied or rejected, is recorded. The tree lives in SQLite with read-only content files; block IDs are typo-safe (Crockford Base32 with a Luhn mod-32 check). Because rendering is deterministic, the prompt cache keeps working across turns.

Fill-level machinery keeps a session alive inside tool loops: a cleanup request (appended to the user message at turn start, or as a trailing request-only message in a tool loop) asks the model to fold when fill ≥ 50 %, and an emergency fold folds the oldest unprotected blocks when fill > 90 %, back to a 50 % target.

![Fill level, cleanup requests and the emergency fold](docs/figures/fig3_fill_thresholds.svg)

![Request flow in Hermes, with the tool loop and the trailing cleanup request](docs/figures/fig4_request_flow.svg)

## Achievements

- Working Hermes `ContextEngine` plugin: `context_ops` DSL, block store (SQLite + read-only block files), frontier rendering, protection rules, emergency fold ladder, fill-level notices, usage log.
- Long tool loops: in-loop emergency folds and stepped cleanup notices handle fill without Hermes compression attempts. Not always successful: one long run went well above the emergency line (see the paper).
- Large blocks are first-class: LOD without per-call size caps, partial line-range LOD, LLM-written abstracts with budget handling for reasoning models.
- Prompt-cache aware: deterministic rendering and tool-call-only ops. Cache-read rates of 92 %+ were measured on live runs, but an append-only session reaches that too, and calls right after folds near the front drop to 20–55 %.
- `SRC`: full-text search over all blocks (bm25, OR retry, `now:` line, optional time range).
- `PRT`: permanent protection of chosen blocks, honoured by the model's ops, the cleanup notices and the emergency fold (also under a manual `/compress`).
- Optional read-only browser dashboard (off by default, standard library only): current context blocks, the newest operations with DRP reasons and fold outputs, per-session URLs (`?session=`) and a search view by block ID or text. It binds to `127.0.0.1`; `viewer.host: 0.0.0.0` exposes it to the network without any authentication. `/blocks` prints statistics and `/blocks dashboard_on` / `dashboard_off` control it.
- A paper describing the method, implementation, related work, live observations and limitations: `docs/paper/lynx_blocks.tex` (built to `lynx_blocks.pdf`).

Limits, stated in the paper: no A/B comparison against plain Hermes compaction yet, no benchmark, one small model (Inkling 2 Small), mixed notice-following, and a high op rejection rate (38 % of model ops in one run, mostly wrong IDs).

HFC needs small host-side hooks in Hermes (engine tools in tool search, a system-prompt block, an engine-provided status bar figure); they live on the `lynx-blocks` branch of [Alexk-195/hermes-agent](https://github.com/Alexk-195/hermes-agent/tree/lynx-blocks).

## Layout

- `hermes_plugin/lynx_blocks/` — the plugin (engine, DSL, store, search, settings, dashboard); its own `README.md` has the details
- `docs/figures/` — hand-written SVG figures of the method (see `docs/figures/README.md`)
- `docs/paper/` — the HFC paper (LaTeX)
- `tickets/` — ticket history (open and done), the project's working log
- `scripts/` — helper scripts (context build, echo-rate analysis, live op watcher)
- `context.py` — prints the project overview for AI agents (see `CLAUDE.md`)

## License

MIT — see [LICENSE](LICENSE).
