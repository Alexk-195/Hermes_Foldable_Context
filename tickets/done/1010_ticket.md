# Ticket 1010: Hermes Agent plugin `lynx_blocks`: block-based context editing with `context_ops`

Build the prototype of ticket 1000 as a Hermes Agent plugin. The plugin replaces Hermes' built-in context
compressor with its own `ContextEngine`. It gives every message a short, typo-safe block ID, and lets the LLM
change its own context through one tool, `context_ops`, that takes a string with a sequence of short
operations. All decisions and facts this ticket needs are collected below. The analyses behind them are in
1001 (`1001_ticket_hermes_agent.md`), 1002 (`1002_ticket_result.md`) and ticket 1000 ("Decisions").

**Target use case:** an agent that runs on a cheap model in a session that never ends: the context is not
reset, it is only modified. Usability and a context that stays useful for a long time come first; extra cost
(cache misses, the SUMMARIZE call) is accepted. Saving money is not the goal of this prototype.

**Central concept: a persistent, traceable tree of knowledge blocks.** The context the LLM sees is a cut
through this tree. FLD and SUM build it bottom-up; LOD goes back down; nothing in it is ever deleted.

- **Leaves** are the original blocks: user messages, assistant messages, tool calls with their results.
- **Inner nodes** are made by FLD (a stub written by the LLM) or SUM (a summary from the separate LLM call).
  Their children are the blocks they replace, which can themselves be inner nodes (group folds). So a long
  session grows into a hierarchy: raw messages, then topic stubs, then summaries of topics.
- **Every node** has its block ID, kind, content, author (main LLM, SUM call, emergency `compress()`), the op
  that created it (raw DSL line, turn, time). Edges are immutable: parent to children (`fold`, `summary`), plus
  non-tree references (`context`: blocks SUM read but did not replace; `loaded_from`: a LOD result points to
  what it loaded).
- **The context is the frontier**: the list of nodes currently rendered, in order. FLD and SUM replace a run of
  frontier nodes by their new parent. LOD brings children or originals back as a new block linked by
  `loaded_from`. DRP takes a node off the frontier; the node and its subtree stay in the tree.
- **Persistent and traceable**: the tree lives in SQLite, independent of Hermes' session rows, survives
  restarts, and every node can be explained by walking its edges down to the original messages. It can be
  browsed and exported as a knowledge base of the session.

All Hermes paths are relative to the Lynx source `hermes_agent/` (search with the `Lynx_Search_Agents` MCP
tools, `source="hermes_agent"`). The Lynx UIDs (`F-...`) are valid for that index only.

## Decisions (from 1000-1003)

1. **Hermes plugin, no fork.** A user plugin in `$HERMES_HOME/plugins/lynx_blocks/`, registered as a context
   engine and selected with `context.engine: lynx_blocks`. Zero core changes.
2. **One tool `context_ops`** whose single argument is a string with a sequence of operations (compact DSL,
   one op per line). No text block in the assistant answer, so nothing has to be stripped from stored messages
   or the streaming UI.
3. **Ops are executed immediately**, in the same tool call. No queue across turns: the LLM always sees the real
   state. The tool result reports what was applied, what was rejected and why, and the new fill level.
   Batching comes from the flow itself: cleanup is triggered from outside, and the LLM sends many ops in one
   call, which costs one cache miss.
4. **Typo-safe block IDs like in lynx_index**: `B-<payload><check>`, payload = Crockford Base32, plus one
   Luhn mod 32 check character. Reference implementation: `lynx_index/src/lynxindex/CrockfordBase32Luhn32.java`,
   `lynx_index/src/lynxindex/Uid.java`, lynx_index ticket 2880 (read with the `lynx_index_local` MCP server,
   source `lynx_index`). Port it to Python with the same test vectors. A typo gives "invalid ID (probable
   typo)", an unknown but valid ID gives "unknown ID": two different error messages.
   **IDs are unique for the whole computer**: the payload is the row number of the block in one machine-wide
   database (see "Block ID creation"), so no two blocks on this machine ever share an ID, across sessions,
   Hermes profiles and `HERMES_HOME`s.
5. **FOLD and DROP, the model decides.** FOLD is lossless and leaves a stub; it can fold several blocks into one
   stub, also stubs of earlier folds (group fold). DROP removes any unprotected block from the context without a
   stub, decided by the model itself (user decision, replaces the earlier rule "originals only on user request").
   The block file and all rows stay, and a dropped block stays loadable by its ID. `u=` is optional: `DRP B-x
   u=B-y` records that the user message `B-y` asked to forget it (`authorised_by` edge, checked to be a real
   user message); only such a block is no longer loadable or searchable.
6. **The LLM is told the fill level** only when needed, without breaking the cache:
   - at the start of a turn through the plugin hook `pre_llm_call`: its returned text is appended to the current
     user message and stored with it (`agent/turn_context.py` L912-936, F-29RVX; docs
     `website/docs/developer-guide/prompt-assembly.md` L280-282, F-271WP);
   - inside a tool loop by appending to the newest, not yet persisted tool result, like
     `_maybe_inject_iteration_budget_warning` (`agent/turn_iteration_prep.py` L48-99, F-29Z29);
   - in every `context_ops` result.
   (1017) The tool-loop injection is a `transform_tool_result` hook, not a change inside `select_context`: no engine hook runs between a
   tool's return and the flush that persists its row, and `select_context` only sees rows already stamped durable. `transform_tool_result`
   runs at exactly the moment `_maybe_inject_iteration_budget_warning` uses (after the tool returned, before the row is appended and flushed)
   and appends `"\n\n" + notice` to that new result; nothing sent or persisted is touched. `context_ops` results are not extended (they
   report the fill themselves). Both hooks need `plugin.yaml` (`provides_hooks`) and `plugins.enabled: [lynx_blocks]`.
   (1070) Superseded for the tool loop: the notice is no longer appended to a tool result; `select_context` adds it as a request-only
   `user` message at the end of the request. `transform_tool_result` keeps only the re-read hint (1024).
   Verified: `pre_llm_call` runs **once per turn**, at turn start in `build_turn_context`
   (`agent/turn_context.py` L1362, F-29RVX), before turn-start compaction. It does not run before the later
   API calls of a tool loop, so the tool-result tail is the only injection point inside a loop. The injected
   text is stored as the user row's `api_content` sidecar (`_stamp_api_content_sidecar` L1098-1145), so later
   turns replay the same bytes and the cache prefix stays stable.
7. **Auto-compaction stays on but goes through our engine** (see "Compaction" below).
8. **No separate cleanup model.** The main LLM writes the ops itself when the cleanup notice asks for it. The
   only extra LLM call is the SUMMARIZE operation, which writes a summary text on request of the main LLM
   (through `ctx.llm`, `agent/plugin_llm.py` L467-620, F-2A2MZ; `hermes_cli/plugins_context.py` L185-193,
   F-5B7D4).
9. **Everything is stored, nothing is ever deleted.** Every block is a file of its own (`blocks/<ID>.md`),
   every operation (applied or rejected, with author: main LLM or emergency `compress()`) and every reference
   between blocks is in the SQLite database, which holds no block content. DROP only takes a block off the frontier; the row stays in the database,
   marked `dropped` (for an original also with the authorising user block, see decision 5). This gives a full
   audit trail and lets every context state be rebuilt and replayed.
10. **Every change leaves an exact trace.** The LLM never changes the context without a record of what was done:
    every op (applied or rejected) is in the database with the raw DSL line, the `context_ops` call and its
    result stay in the context as normal blocks, and every stub names the block IDs it stands for. No REPL: an
    op that silently rewrites a block's text without a trace is not offered.

## Operations (DSL in the `context_ops` argument)

One op per line. Each op has a **three-letter code** to save tokens; the rest of the line after the fixed
fields is free text (single line). Field names are one letter too (`c=` context, `r=` replace, `u=` the
authorising user block). The long names (`FOLD`, `LOAD`, ...) are accepted as aliases, because models will
sometimes write them; the database stores the canonical code.

| Code | Op | Syntax | Effect |
|---|---|---|---|
| `FLD` | FOLD | `FLD B-x stub` / `FLD B-a..B-d stub` / `FLD B-a,B-c,B-f stub` | create a new inner node with its own block ID over the given blocks; one stub `[B-n = FLD B-a..B-d] stub` takes the place of the first block, the others vanish from the context |
| `LOD` | LOAD | `LOD B-x`, several at once: `LOD B-a..B-d,B-x`; part of a block: `LOD B-x:<from>-<to>`, `LOD B-x:<from>-` (1020); with `replace=<ids>` | bring back content as the tool result: the children of an inner node, or the original of a folded, summarized or dropped-stub block, or only the given lines of one block |
| `DRP` | DROP | `DRP B-x` / `DRP B-x u=B-y` | remove from the context, no stub, for any unprotected block; the model decides. It stays loadable by its ID. With the optional `u=` (a real user message that asked to forget it) it is no longer loadable or searchable. File and rows always stay, the block is marked `dropped` |
| `SUM` | SUMMARIZE | `SUM c=B-a,B-b r=B-c..B-f focus text` | separate LLM call writes a summary of the `r` blocks, reading the `c` blocks as background; the summary becomes a new block that replaces the `r` blocks; we append the source list |

**FOLD in detail:**
- Several blocks: a range `B-a..B-d` (all blocks from a to d in context order) or a list. The engine creates
  a new inner node with a new block ID; the LLM writes only the stub text. The engine adds the source IDs to
  the stub, so the stub always says what it stands for. No names or keys: block IDs are the only references.
- Group fold: the blocks may themselves be stubs of earlier folds. `LOD` on the new node gives back the member
  stubs (one level), `LOD` on a member the originals. So a long session can fold its history step by step into
  fewer and fewer stubs without losing anything.
- Tool calls and their results are always folded together.

**LOAD in detail:**
- Accepts **only block IDs**, as a list and ranges (`B-a..B-d`). No Lynx `F-`/`C-` UIDs: the two projects stay
  separate. Files are read with the Lynx index's own MCP tools, which the agent uses as normal tools; their
  results become leaf blocks like any other tool result.
- Each reference is validated on its own (check character, exists, not dropped by user request); invalid ones
  are reported in the result.
- **Size check before loading**: the engine adds up the size of all requested items; the LOD is applied only if
  the fill after loading stays below the cleanup line. There is no per-call limit (removed in 1020). If it does
  not fit, nothing is loaded; the result lists each item with its size and line count and the ways out (fold first,
  load fewer, load a line range `LOD B-x:<from>-<to>`, with a hint how many lines fit; 1020).
- **Partial LOD (1020)**: `LOD B-x:<from>-<to>` and `B-x:<from>-` load lines of one block (1-based, inclusive, a `to`
  past the end is clamped, a `from` past the end or `to` < `from` is rejected); items can be mixed with whole IDs.
  Only a single block (leaf or loaded block) takes a range, not a stub with children. The item header shows the range
  (`[LOD B-x:1-200 of 640]`) and the `loaded_from` edge stores it (columns `line_from`, `line_to`, `line_total`;
  NULL = whole block). The size check counts only the selected lines.
- **Repeated LOD (1020)**: lines that an earlier LOD result still carries in the context (the result row is on the
  frontier, not folded or dropped) are not loaded again: "B-x:1-200 is already in the context as B-y"; a partial overlap
  loads only the missing lines (several pieces if needed) and says so. `LOD B-x:300-400 replace=B-y` (alias `r=`) also
  drops the old copy `B-y` with the DRP rules (protection, the tool call together with its result; an invalid
  `replace=` rejects the whole op), and the dropped copy does not count as being in the context.
- The loaded content arrives as the `context_ops` tool result, each item headed by its source reference
  (`[LOD B-7K3Q] ...`), so the result is one new block that can be folded again later. (1015: the tool result row
  itself is that block, a normal leaf; the `loaded` block of the tree is only the record with its `loaded_from` edges
  and is not put on the frontier, so the content is rendered exactly once. The tool returns plain text, not JSON.)

Example of one `context_ops` argument:
```
FLD B-7K3Q..B-2N8P Parser von foo.py analysiert, Bug in parse_args
SUM r=B-8M2X..B-9A4D Tests und Fixes zu parse_args, Dateinamen behalten
LOD B-5H1R,B-6J2S
```

Token note: the op codes save little (a word like `FOLD` is usually one token already); three letters stay readable for the model. Most of the cost is
in the block IDs (about 4-5 tokens each), the stub texts and the free text, so keep stubs and focus texts
short and allow ranges (`..`) wherever several blocks are named.

**SUMMARIZE in detail:**
- `r` (replace) = the blocks that disappear behind the summary; a range `B-c..B-f` (all blocks from c to f in
  context order) or a list. `c` (context) = extra blocks the summariser may read but must not replace (e.g. the task
  statement or a decision it needs to judge what matters); optional. The free text after the fields is the
  focus, e.g. "keep file names and open bugs".
- The summariser's input is the `c` blocks plus the `r` blocks in context order, with their block IDs. Its prompt says what
  to keep (decisions, file paths, error messages, open points) and that it must not invent anything.
- The new block gets its own `B-` ID, kind `summary`, and sits at the position of the first `r` block.
  The engine (not the LLM) appends `[sources: B-c, B-d, B-e, B-f]`, so the source list is always correct and
  every source can be brought back with LOAD.
- The replaced blocks get state `summarized` with a pointer to the summary block; their block files stay
  unchanged. No stubs for them, otherwise nothing is saved.
- (1017) The real summariser is `summariser.LlmSummariser` over `ctx.llm.complete` (prompt in `SUM_SYSTEM_PROMPT`; model default = main model,
  `LYNX_BLOCKS_SUM_MODEL`/`_PROVIDER` need `plugins.entries.lynx_blocks.llm.allow_model_override`; `LYNX_BLOCKS_SUM_TIMEOUT` 120 s enforced
  with a worker thread; `LYNX_BLOCKS_SUM_MAX_TOKENS` 2000). Its usage is a `usage` row with `source='sum'` (input tokens in `prompt_tokens`);
  it never feeds the fill level. The emergency `compress()` and the in-loop emergency fold use the same summariser (1024, see "Emergency `compress()`").
- Executed synchronously inside the `context_ops` call, like every other op; the summariser call itself runs before the database write transaction (no write lock during the LLM call, see 1014). If the LLM call fails or the
  summary is not shorter than its sources, the op is rejected and nothing changes.
- Rules: `r` must not contain protected blocks; a tool call and its result are replaced together or not
  at all; `c` may contain protected blocks (read only). Model: the main model by default, configurable; its
  tokens and cache numbers are logged as their own `usage` rows.
- Differs from a multi-block FOLD: with FOLD the main LLM writes a short stub itself; SUMMARIZE produces a
  real summary through a separate call, so the main LLM need not write it. The emergency `compress()` and the
  in-loop emergency fold use it as well (1024).

Validation per op, independently: ID shape and check character, ID exists, block not protected, size within limits
(LOAD), `u=` (if given) is a real user message (DROP), `r` blocks unprotected and tool pairs complete (FOLD,
SUMMARIZE). A rejected op does not stop the others. Exact syntax, quoting and limits: sub-ticket 1013.

**Protected, never changed:** the system prompt (`messages[0]`), the current user message and the last N
real user messages (1015: the current one plus N before it), and inside the running turn the last K tool pairs
(1015: the `context_ops` call being executed is protected on top and not counted among the K). Older user messages can be folded (the
session never ends, so everything must eventually be foldable), but never dropped without a user request. To
tell real user messages from injected ones use the helpers `session_rules/turns.py::_is_real_user_turn`
L715-722, F-5T33X, and `conversation_compression.py::_is_real_user_message` L2106-2115, F-2A1SP;
`role == "user"` alone is not enough, because skills and `/steer` also inject user rows. Protecting the whole
running turn would block the main use: in agentic work most of the context grows inside one turn (critical
review, `1000_ticket_review.md`). N and K are configurable; start values N = 2, K = 3.
A tool call and its tool result are folded together, never split (strict providers reject split pairs).

## Hermes integration points

| What | Where | Notes |
|---|---|---|
| Engine base class | `agent/context_engine.py` L60-266 (F-29PXV) | `ContextEngine` ABC |
| Plugin registration | `plugins/context_engine/__init__.py` (F-29HQC); `ctx.register_context_engine` (`hermes_cli/plugins_context.py` L552-572, F-5B7D4) | selected in `agent/agent_init.py::_select_context_engine` L1712-1761 (F-2A232) |
| Per-request rendering | `select_context()`, called from `assemble_api_request` (`agent/turn_request_assembly.py` L168-175, F-29PQ7) | request-only, runs before cache breakpoints are set; must be deterministic |
| Durable message ID | `message_uid` (`agent/message_metadata.py` L33-37, F-29SP6) | 32 hex, survives restarts and compaction, never sent to the model; a leaf's `B-` ID comes from the machine-wide allocator (see "Block ID creation"), linked by `blocks.message_uid`, unique per session (1016: a branch copy or review fork of a session keeps the uids and gets blocks of its own) |
| Tool | `get_tool_schemas()` / `handle_tool_call(..., messages=...)` (`agent/agent_init.py` L1940-1966, F-2A232; `agent/tool_executor.py` L1732, F-29V9Z) | needs `context_engine` in `enabled_toolsets` when a platform pins toolsets |
| Durable commit | `should_compress_preflight()` -> one `compress()` at turn start (`agent/turn_context_compaction.py` L486-526, F-29TR1) | host commits in place, archives originals, keeps `message_uid` |
| Usage / cache metrics | `update_from_response(usage)` after every API call (`agent/turn_usage.py` L171-235, F-2A208) | `cache_read_tokens`, `cache_write_tokens`, `prompt_tokens` |
| Cache clock | `agent/prompt_cache_clock.py` (F-5HQVA), `prompt_cache_is_cold` L824-846 | not public plugin API: use carefully or track our own |
| Prompt caching | `agent/prompt_caching.py` (F-29ZYG) | breakpoints are re-derived on the list `select_context` returns |
| Side model | `ctx.llm` (F-5B7D4 L185-193) | `complete` for the SUMMARIZE call |
| File access | Hermes MCP client (`tools/connectors/mcp.py`, F-1X60Y) | the Lynx index MCP tools are attached as normal agent tools; the plugin does not call them |

## How the plugin works

1. **Rendering** (`select_context`, every request): register new Hermes rows as leaf blocks, then render the
   current frontier from the database: each node prefixed with its block ID (`[B-7K3Q] ...`; 1023: by default only user and tool
   messages, stubs and summaries carry the prefix, assistant messages carry none because the model copied it into its own
   output in about 40 % of the tool-call turns; setting `id_style`: `tools_only` (default) / `prefix` / `suffix`; with `tools_only`
   a tool call and its result are folded together when only the result is named, and other assistant text is reached by a
   range `B-a..B-d`), inner nodes as
   their stub or summary (1015: stubs, summaries and loaded blocks are `user` messages; a visible leaf keeps its
   request message, so its structure and replay data stay; the request rows are matched to the stored rows from the end). Pure function of the database state, so the same state gives the same bytes and the
   prompt cache stays valid. IDs are rendered from the first request on.
2. **`context_ops` call**: parse, validate, apply in one database transaction (new nodes, edges, states, new
   frontier version, `ops` rows); the next request already shows the result. Return a short report including
   the fill level.
3. **Durable commit**: `should_compress_preflight()` returns True when request-only folds exist. Hermes then
   calls `compress()` once at turn start. It returns the stored list with the folds written in. Our own
   rendering of the messages must be byte-identical to the request-only rendering. The commit still costs a
   cache miss: Hermes rebuilds the system prompt after every compaction (`_invalidate_system_prompt`,
   `_build_system_prompt`, `agent/conversation_compression.py` L3010, L3034, F-2A1SP) and writes a todo
   snapshot into the last user row (`_fold_todo_snapshot` L2919). This is accepted for the target use case;
   commits are therefore batched (at most one per turn) and preferably done when the cache is cold.
   (1016) The commit writes the frontier into the stored list: a visible leaf stays its original row, an inner
   node becomes a `user` row whose `message_uid` is `stub_uid(session, block)` (32 hex: marker, session hash,
   block number; the host keeps engine-set uids) and whose content is the rendered node, a folded leaf is gone.
   The commit is needed exactly when the blocks of the stored rows differ from the frontier (the newest plain
   assistant reply is ignored if folded: the host re-inserts it at every commit, which costs one more commit when
   it is no longer the newest). Hermes confirms an accepted commit with
   `on_session_start(session, boundary_reason="compression")` (`_notify_context_engine_compression_complete`);
   only then the engine writes the `commits` row. The engine must not count commits in `compression_count`
   (Hermes warns "compressed N times" from it).
4. **Cleanup trigger**: the engine tracks the real size from `update_from_response` and its own fold-aware
   estimate. Above the cleanup line (e.g. 60-70 % of the window) it injects a notice (decision 6) asking the
   LLM to clean up with `context_ops`.
   (1017) Fill level = real `prompt_tokens` (+ characters added since) while no op was written since that request, else own estimate
   (frontier characters / `chars_per_token` + measured overhead = `prompt_tokens` minus the estimated frontier of the same request).
   Once per crossing: table `notices` (append-only): newest row `notice` = given, `rearm` = fill seen below the line since (written by the
   engine after each response and each `context_ops` call, never by the hooks). The notice names the fill, the largest foldable units
   (ID, size, first line; protection approximated from the database) and the `context_ops` syntax. Settings: `LYNX_BLOCKS_CLEANUP_FRACTION`
   (0.65; 0 = no notices), `LYNX_BLOCKS_CHARS_PER_TOKEN` (4). The window comes from the usage rows (`usage.window_tokens`), so a session
   gets its first notice after its first API call.
5. **Emergency `compress()`** (hygiene, overflow, manual `/compress`): must always shrink the stored list by
   more than 5 % while keeping block identity, otherwise Hermes ends the turn with `compression_exhausted` and
   the gateway resets the session (`agent/turn_overflow.py` L433-453, F-2A16X; `gateway/run_turn_persistence.py`
   L432-437, F-27WTZ). Ladder:
   1. commit all request-only folds;
   2. fold the oldest unprotected blocks in sections (one per turn; small turns merged to about 4,000 characters; split so that one
      summary call fits the model) into inner nodes (author `emergency_compress`): (1024) a section becomes a `summary` node written by
      the summariser (same prompt as SUM, `ctx.llm`, run before and outside any database write, in parallel, within a time budget),
      with `summary` edges and sources listed by the engine, plus a deterministic line naming the tools whose results it replaces
      ("use LOD, do not read or run it again"); the first real user message (the task) is background of every call. When no
      summary can be written (no model, budget used up, call failed or timed out, summary not shorter than its sources) the
      section becomes a `fold` node whose stub lists the **headlines** of its children (below), so the ladder still shrinks;
   3. respect the protection rules above and never split a tool pair; (1024) the first real user message of the list (the task)
      is also kept by the emergency folds (`emergency.keep_task`, default on; the model can still fold or drop it itself);
   4. only if still too big, group-fold the oldest stubs and summaries into one inner node (a summary of summaries, or a headline list).

   **Headlines (1024)** are one-line descriptions of a block, computed at render time from the block content and the tool pair edges
   (never stored): a tool result is `<tool> <main argument>: <first meaningful line> (<size>)` (main argument = file path, command or
   query, taken from the call), a message is `<role>: <start of its text>`, an inner node its first line. They are used in the
   fallback stubs, in the cleanup notice and in the result of `DRP` on a stub (it lists what the stub hid and whether it can still be
   loaded). Where the ladder runs: `compress()` (budget `emergency.time_budget`, at most 80 % of Hermes' `context_timeout_seconds`)
   and the in-loop fold before a request (`emergency.loop_budget`, default 30 s: summaries are awaited that long, the sections
   without one get headline stubs at once, so a request is never held longer; a later upgrade of a headline stub to a summary is
   not done). LOD instead of re-reading: the tool description and the notice say so; when a tool call reads a file whose
   earlier read is folded, the `transform_tool_result` hook appends a one-line hint naming the file and the stub.

   (1016) Steps 2 and 4 run only above the emergency line (`emergency_fraction` x window, default 0.90), for
   manual `/compress` (`force`) and for provider-proven overflow (`bypass_cooldown`, the only caller that passes it);
   other callers (hygiene, idle, cache edge) get the commit only. They fold until the fold-aware size is at
   `emergency_target` x window (default 0.50) and the stored list is 10 % smaller (Hermes' rule: fewer rows or
   fewer than 95 % of the rough tokens). A fold whose stub would not be smaller than its sources is skipped; if
   nothing can be folded (everything protected) the list stays and Hermes ends the turn: the one honest exhausted case.
6. **Block files and reference database**: the content of every block is a file of its own; the machine-wide
   SQLite database holds only IDs, references and logs (see "Block storage" and "Database schema" below).
   Both are append-only: a block file is written once and never changed, no row is deleted. **Files and
   database together are the only source of truth; the engine keeps no context state of its own.**
   - Why: Hermes runs several engine instances on the same session at the same time (main agent, subagents
     via `clone_for_agent()`, the gateway hygiene agent, `compress()` on a pooled thread) and creates fresh
     ones after a restart. Hermes' own session rows only hold messages with `message_uid`; block IDs, inner
     nodes, edges, the frontier and folds made since the last durable commit exist only in our database. State
     kept in memory would get out of step between instances.
   - Binding: `bind_session_state` / `on_session_start` only give the instance its session ID. Nothing is
     rebuilt; every `select_context`, op and `compress()` reads what it needs from the database.
   - Speed: an instance may keep a read cache of the rendered frontier, keyed by session and the newest op ID.
     Before each use it checks `MAX(op_id)` for the session (one cheap query) and rebuilds the cache only when
     another instance has written an op. The cache is an optimisation, never the truth.
   - Writes: each `context_ops` call is one transaction (all its ops or none, plus their `ops` rows).
   - Concurrency: WAL mode (`PRAGMA journal_mode=WAL`) so readers do not block the writer and the writer does
     not block readers, plus a `busy_timeout` so a second writer waits instead of failing with
     `database is locked`. Hermes uses WAL for its own databases too.
   - Durable commit to Hermes: our tree does not change on commit; we only record up to which op Hermes'
     stored rows contain our stubs, and only after Hermes has accepted the `compress()` result (a timed-out
     pass is discarded by Hermes).
7. **Provider replay data**: assistant rows can carry `anthropic_content_blocks` or Codex items that are
   resent byte for byte. They must be removed together with folded text, otherwise the fold has no effect.

## Block ID creation

| Item | Definition |
|---|---|
| Scope | unique for the whole computer: all sessions, all Hermes profiles, every `HERMES_HOME`, every agent using the plugin |
| Source | the `INTEGER PRIMARY KEY AUTOINCREMENT` row number of the `blocks` table in one machine-wide SQLite database; AUTOINCREMENT never reuses a number, even after rows were added in a failed transaction |
| Location | database: default `~/.local/share/lynx_blocks/lynx_blocks.db`, overridable with `LYNX_BLOCKS_DB`; block files: `<db stem>.blocks/` next to the database (ticket 1033; first versions used a shared `blocks/`); deliberately not under `HERMES_HOME`, so the live and the dev Hermes share one ID space |
| Format | `B-` + Crockford Base32 of the row number as shortest big-endian bytes + one Luhn mod 32 check character, exactly like lynx_index `Uid` (1012) |
| Length | payload = ceil(bits/5) characters (measured in 1012): up to 31 blocks 1, up to 1 023 2, up to 32 767 3, up to about 1 million 4, up to about 33.5 million 5; plus 1 check character and `B-` |
| Concurrency | allocation happens inside the writing transaction; SQLite serialises writers across processes (WAL + `busy_timeout`), so parallel engines and processes never get the same number |
| Tests | unit tests use a temporary database via `LYNX_BLOCKS_DB` (and so a temporary `blocks/` folder), never the machine-wide ones |

## Block storage

| Item | Definition |
|---|---|
| One file per block | `<db stem>.blocks/<block ID>.md`, e.g. `~/.local/share/lynx_blocks/lynx_blocks.blocks/B-7K3Q.md` (ticket 1033); every node kind (leaf, fold stub, summary, LOD result) |
| Format | plain UTF-8 Markdown, so the folder can later be indexed by lynx_index like any other source |
| No header | the file holds only the block's content; all metadata (kind, session, role, `message_uid`, creating op, sources) is in the database, so nothing is stored twice |
| Immutable | written once (temp file + `fsync` + rename), then read-only (`chmod 444`); a fold or summary never edits a file, it creates a new block |
| Order of writes | (a) the `blocks` row (metadata known up front) is inserted in its own short transaction and committed: this fixes the number for good, because a rolled-back INSERT gives its rowid back (also with AUTOINCREMENT); (b) the file `blocks/<ID>.md` is written (temp + `fsync` + rename, `chmod 444`, never overwriting); (c) one transaction writes size/hash (`block_files`), state, edges, frontier and `ops` rows. A row without file (crash between a and b) is reported as broken and never reused; a number whose op was rejected is marked `unused` |
| Dropped blocks | the file stays; only the database marks the block `dropped` |
| Folder size | flat folder at first; shard into subfolders if it ever slows down (decide when measured) |

## Database schema

| Table | Columns | Purpose |
|---|---|---|
| `blocks` | row number `id` (AUTOINCREMENT, the ID allocator; the `B-` ID is computed from it, never stored), session, `message_uid` (leaves only), role (leaves), kind, created at, `pair_of` (tool result: the block of the assistant message with the call) | metadata known when the number is allocated: no content |
| `block_files` | block ID, size (characters), content hash, creating op | written after the file; one row per finished block. A `blocks` row without it is reserved, `unused` or broken |
| `block_state` | block ID, state, inner node it belongs to, op | state changes per block, append-only; the newest row is the current state |
| `edges` | from, to, kind, position among siblings, op | every reference between blocks; never updated or deleted |
| `frontier` | session, op, position, block ID | the ordered list of rendered nodes, versioned per op |
| `ops` | op ID, session, turn, op code, raw DSL line, parsed op (JSON: code and IDs only), author, result, reason, fill level before, fill level after, created at | every operation, also rejected ones; the free text (stub, focus) is only in the raw line |
| `usage` | session, API call, `prompt_tokens`, `cache_read_tokens`, `cache_write_tokens`, rendered size, created at, `source` (`main`, `sum`; `abstract` from 1025) | per API call metrics |
| `commits` | session, op (frontier version the stored rows now contain), number of stored rows, created at | written when Hermes confirmed a durable commit (1016) |

| Column | Values |
|---|---|
| `blocks.kind` | `leaf`, `fold`, `summary`, `loaded`, `abstract` (1025: model-written abstract of a large leaf; never a frontier node, no `ops` row) |
| `block_state.state` | `visible`, `folded`, `summarized`, `dropped`, `unused` (number reserved for a new node, never used: rejected op or failed call) |
| `ops.author` | `main_llm`, `emergency_compress`, `engine` (leaf registration) |
| `ops.result` | `applied`, `rejected` |
| `ops.code` | `FLD`, `LOD`, `DRP`, `SUM`, `REG` (leaves registered, appended to the frontier), `ERR` (line the parser rejected) |

| Edge kind | From | To | Created by |
|---|---|---|---|
| `fold` | new FLD node | each folded block | `FLD` |
| `summary` | SUM node | each replaced block (`r=`) | `SUM` |
| `context` | SUM node | each block it only read (`c=`) | `SUM` |
| `loaded_from` | LOD result block | each loaded block; a partial LOD also stores the line range on the edge (`line_from`, `line_to`, `line_total`, 1020) | `LOD` |
| `authorised_by` | dropped original | the user block that asked for it (`u=`) | `DRP` |
| `abstract_of` | abstract block (1025) | the large leaf it summarises | abstract worker (`abstracts.py`); at most one per leaf |

The database holds no block content and the block files hold no metadata: the files are the content, the
database is the index of IDs, metadata, references and logs. **Abstracts (1025):** every leaf above `abstract.min_chars` (5000) gets
an `abstract` block (content only, no front matter) with an `abstract_of` edge, written in the background by a worker thread that
derives its work from the database (leaves above the size without such an edge), calls `ctx.llm` outside any write lock and stores
the result with the 1014 write order; headlines (stubs, notices, DRP results), emergency summary inputs and fallback stubs use them. A
database from before 1025 gets its CHECK constraints widened in place (`schema_widen.py`, schema text only). Example: `FLD B-7K3Q..B-2N8P ...` creates node `B-5H1R` and stores one `fold` edge from `B-5H1R` to each block
in the range. The source IDs shown in a stub are rendered from these edges, never from text the LLM wrote.

## Compaction configuration

From 1002. Every Hermes compaction path ends in the active engine's `compress()`; some triggers (gateway hygiene
at a hard-coded 85 %, overflow recovery, cache edge) do not ask `should_compress()`.

```yaml
context:
  engine: lynx_blocks
compression:
  enabled: true                  # keeps the durable commit (preflight) and routes overflow to our compress()
  checkpoint_required: false     # else every compress() needs a checkpoint-capable memory provider
  in_place: true
  micro_compact: false
  prepare_ahead: false
  idle_compact_after_seconds: 0
  codex_responses_native: false
  hygiene_hard_message_limit: 1000000
  max_attempts: 3
  model_thresholds: {}
```

Plugin settings (environment, like the other `LYNX_BLOCKS_*`): `LYNX_BLOCKS_EMERGENCY_FRACTION` (0.90; the emergency
line: `should_compress` and `update_model`'s `threshold_tokens`), `LYNX_BLOCKS_EMERGENCY_TARGET` (0.50; where the
emergency ladder folds down to). The engine sets `protect_first_n = protect_last_n = 0`, because Hermes skips the
turn-start preflight (and so the durable commit) for transcripts of at most `protect_first_n + protect_last_n + 1`
rows. The engine computes its line from the window and not from `threshold_tokens`: the host lowers that attribute
when its (unused) auxiliary summary model has a smaller window.
(1024) Section `emergency` of the config file (env `LYNX_BLOCKS_EMERGENCY_SUMMARIES`, `_TIME_BUDGET`, `_LOOP_BUDGET`, `_CHUNK_TOKENS`, `_PARALLEL`, `_KEEP_TASK`): see CONTRIBUTING.md.

Hard-off variant for debugging: `compression.enabled: false` (an overflow then fails the turn, no reset).
`compression.threshold` and the other tuning keys do not reach a plugin engine. Do not subclass the built-in
`ContextCompressor`: it is not on the published plugin API (`hermes_cli/data/plugin_api.json`, F-5B7AA).

Engine methods to implement: `name`, `update_from_response`, `update_model` (high `threshold_tokens`, e.g.
0.90 x window), `should_compress` (own fold-aware size; True only in an emergency), `should_compress_info`,
`should_compress_preflight`, `compress`, `select_context`, `get_tool_schemas`, `handle_tool_call`,
`has_content_to_compress`, `emit_automatic_compaction_status = False`, `clone_for_agent`, `bind_session_state`,
`on_session_start`, `on_session_reset`, `on_turn_complete`. Leave `prune_tool_results_only` as the no-op: its
result is not stored durably for plugins.

## Measurement

Log per API call: `prompt_tokens`, `cache_read_tokens`, `cache_write_tokens`, rendered size, number of folded
blocks, and the position of the first changed block (predicted cache break). The log is for observing and
debugging the plugin's own behaviour (fill level over time, cache hits and misses per op).

A/B comparison later, not part of this ticket: the same task with and without the plugin, comparing tokens
and context size over the run.

## Sub-tickets

| Ticket | Title | Blocked by |
|---|---|---|
| 1011 | Plugin skeleton, dev `HERMES_HOME` and starting Hermes from the worktree | - |
| 1012 | Block ID codec (`B-` + Crockford Base32 + Luhn mod 32) | - |
| 1013 | `context_ops` DSL: parser and validation | 1012 |
| 1014 | Knowledge tree database and op semantics | 1012, 1013 |
| 1015 | Context engine: rendering, `context_ops` tool, protection rules, usage log | 1011, 1014 |
| 1016 | Compaction: `compress()` ladder, durable commit, overflow and hygiene | 1015 |
| 1017 | Fill-level notices, cleanup trigger and SUM via `ctx.llm` | 1015 |
| 1018 | End-to-end test in tmux session `hermes` and measurement log | 1016, 1017 |
| 1019 | Config file for lynx_blocks settings | - |
| 1020 | LOD of large blocks: no per-call limit, only the cleanup line; partial LOD | 1019 |
| 1021 | Rejection messages for protected blocks name the rule and the way out | 1020 |
| 1022 | Emergency brake inside a tool loop and repeated cleanup notices | 1018 |
| 1023 | Block ID rendering that the model does not imitate | 1018 |
| 1024 | Emergency folds as summaries; headlines for leaves; LOD instead of re-reading; DRP lists hidden headlines | 1018, 1022 |
| 1025 | LLM abstracts for large leaves as abstract_of blocks | 1024 |
| 1026 | DRP always allowed, u= optional | 1021 |

## Acceptance Criteria
- [x] Plugin loads in Hermes with `context.engine: lynx_blocks`; IDs are rendered from the first request
- [x] `context_ops` applies FLD (one and several blocks, group fold), LOD (several references), DRP, SUM immediately; typo and unknown IDs are rejected with distinct
      messages; protected blocks cannot be changed
- [x] Every block is a read-only file `blocks/<ID>.md`; every operation (also rejected ones) is in SQLite;
      DROP keeps file and row, marked `dropped`; no code path deletes or rewrites a file or row (test)
- [x] Durable commit and request-only rendering give byte-identical message rendering (test; the system prompt
      rebuilt by Hermes is excluded)
- [x] Every stub names its source block IDs; every op is traceable from the database and the context (test)
- [x] The knowledge tree is complete: every inner node can be walked down to its original leaves, every
      frontier state can be rebuilt from the database, and the tree survives a restart (test)
- [x] Overflow and gateway hygiene go through our `compress()` and never end in `compression_exhausted` (test)
- [x] Cache read/write tokens are logged per call

## Notes
- Run Hermes' own tests with `scripts/run_tests.sh`, not bare pytest (Hermes `AGENTS.md` L144-146).
- Plugin layout (docs `website/docs/developer-guide/context-engine-plugin.md` L281-305, F-2711D): a directory
  `$HERMES_HOME/plugins/<name>/` whose `__init__.py` exports a `ContextEngine` subclass or `register(ctx)`;
  `context.engine: <name>` activates it. Only one engine can be registered. `clone_for_agent()` must be
  overridden: the clone opens its own SQLite connection and shares nothing else (no context state in memory). Answered in 1011: selecting the engine via `context.engine` needs no
  `plugins.enabled` entry (`plugins/context_engine/__init__.py` loads `$HERMES_HOME/plugins/<name>/` directly). But that
  loader hands `register(ctx)` a collector whose `register_hook` is a no-op, so a `pre_llm_call` hook registered there
  never fires. Hooks only work through the general plugin system (`hermes_cli/plugins.py`, `gate_manifest` in
  `plugins_discovery.py`): it needs `plugin.yaml` and `plugins.enabled: [lynx_blocks]` for a user plugin (opt-in).
  With both set, `register(ctx)` runs in the real context (hooks and `register_context_engine` work). Not needed as long
  as we use `select_context()` and the tool instead of hooks; add `plugins.enabled` only if a hook is wanted.
- (1017) `ctx.llm` and hooks: Hermes calls `register(ctx)` twice. The context-engine loader (`context.engine`) passes a collector (no `llm`,
  `register_hook` no-op) and its engine is the one agents use; the general plugin system (`plugins.enabled: [lynx_blocks]`) passes the real
  context and registers a second engine that holds `ctx.llm`. `LynxBlocksEngine.llm_handle()` finds that one with
  `hermes_cli.plugins.get_plugin_context_engine()`. Without the `plugins.enabled` entry there are no hooks and SUM is rejected
  ("no ctx.llm available"). Dev config has the entry.
- Source location in this repo: `hermes_plugin/lynx_blocks/`, linked into `/home/mint/.hermes_dev/plugins/`.
  Pure-logic modules (ID codec, DSL parser, knowledge tree database) import nothing from Hermes and are tested
  with pytest here; the engine module imports `agent.context_engine` and is tested inside the Hermes worktree.
- The Lynx index (rev a84aa75be) and the dev worktree (9dcc0aec) are different Hermes revisions: line numbers
  cited here can be off in the worktree. Check them there before relying on them.

## Delegation rule (decided by the user)
- Only very simple tickets are handed to the dev Hermes agent itself (as real work on this repo): 1019 (already
  in progress), 1021 and 1026.
- All other tickets are done by separate Sonnet subagents of the main agent: 1020, 1022, 1023, 1024, 1025.
- The main agent reviews every result, runs the tests and closes the ticket.

## Dev environment (set up 2026-12-08)
- Installed Hermes: `/home/mint/hermes_agent` (live install, gateway runs from it, `HERMES_HOME=~/.hermes`),
  updated to v0.23.6 (release commit a6d60eda, detached HEAD set by `hermes update`), full clone now.
- Dev worktree: `/home/mint/hermes_dev`, branch `lynx-blocks` from `origin/main` (9dcc0aec). Update with
  `git fetch origin && git rebase origin/main`. Never switch branches in `/home/mint/hermes_agent`.
- Dev home: `HERMES_HOME=/home/mint/.hermes_dev` (2.2 GB test environment provisioned there by
  `scripts/run_tests.sh`; keeps `~/.hermes/tools` untouched). No `config.yaml` or provider credentials yet.
- Run tests: `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh <path> -q`
  (first run: `tests/agent/test_context_engine.py`, 4 passed).
- Repositories and testing rules (including the tmux session `hermes` for interactive tests): see
  `CONTRIBUTING.md`, section "Hermes Agent: repositories and testing". How to start Hermes from the
  worktree is settled in 1011.

## Related Tickets
- Blocks: none
- Blocked by: none
- Related: 1000 (idea and decisions), 1001 (harness survey), 1002 (Hermes compaction), 1003 (opencode compaction),
  sub-tickets 1011-1026
