# Review of ticket 1000 (idea) and 1010 (implementation plan)

Critical review. Sources: `tickets/open/1000_ticket.md`, `tickets/open/1010_ticket.md`,
`tickets/done/1001_ticket_result.md`, `tickets/done/1002_ticket_result.md`, `README.md`, Hermes source in the
Lynx index (`hermes_agent`), and web sources for prior art.

Labels used throughout:
- **[FACT]** checked in this review against the Hermes source (Lynx UID and line given) or the tickets.
- **[PRIOR ART]** published evidence, with the source.
- **[JUDGEMENT]** the reviewer's opinion or estimate. Not verified.

---

## Verdict: CHANGE DIRECTION

Keep the research question. Stop building the Hermes plugin as specified for now. The plan puts almost all
its effort into Hermes plumbing (6 sub-tickets, an append-only six-table database, an emergency ladder,
gateway hygiene). The things most likely to sink the idea are model behaviour and cache cost, and nothing
in the plan tests them before the plumbing is built. Run a small offline/replay experiment and a small live
experiment with a minimal loop first (section 7). Build Hermes integration only if a model-driven policy
beats a rule-based fold-and-mask policy on success or cost.

### The 3 biggest problems

1. **There is no baseline that separates "the LLM decides" from "lossless stubs".** Prior art shows that a dumb
   policy (hide old tool outputs) matches or beats LLM summarization at half the cost [PRIOR ART: Lindenbauer
   et al., "The Complexity Trap", JetBrains, arXiv 2508.21433]. The emergency ladder in 1010 L130-133 already
   is such a policy (fold oldest unprotected blocks to stubs). The plan compares only plain Hermes,
   `lynx_blocks` FOLD/REPL, and `lynx_blocks` + SUMMARIZE (1010 L184-186). So it can never show that the
   model's decisions add anything over the fallback it ships with.
2. **The cost premise is weak while the cache is warm, and the plan's "no extra cache miss" claim is false in
   Hermes.** Every fold in the middle of the context forces the provider to re-write the whole suffix at
   1.25x (5 min TTL) or 2x (1 h TTL, the Hermes default for human-paced sessions) instead of reading it at
   0.1x or less. A fold pays back only after tens of further calls (section 2). On top of that, every Hermes
   commit rebuilds the system prompt and refreshes the tool schemas (`_rebuild_system_prompt_at_boundary`,
   `agent/conversation_compression.py` L2996-3040, F-2A1SP) and rewrites the trailing user row with a todo
   snapshot (L2919-2993). Hermes' own comment there says "The prompt cache is already broken here". 1010
   L120-122 and the acceptance test at L204 ("byte-identical prompts") rest on an assumption the host does
   not keep.
3. **Protected sets make the core use case impossible.** 1010 L91-94 protects "the running turn
   (`turn_start`), and the last N turns". In agentic work (coding, research) almost all context growth
   happens inside one user turn: one request, then 50-300 tool calls. With the running turn protected, the
   cleanup notice inside a tool loop (1010 L35-36) asks the model to fold blocks it is not allowed to touch.
   Real user messages are never foldable either, and they can be the largest blocks (pasted logs, files).
   That puts the "always shrinks >5 %" guarantee (1010 L126-128, 1002 L224) at risk, and a miss means a
   gateway session reset.

---

## 1. Is the core premise sound?

**What the premise has become.** README L5 and 1000 L17 describe continuous refactoring "by hints the LLM
returns together with each response". The decisions replaced that with something else: a tool call, run
only when an outside trigger fires at 60-70 % fill (1000 L46-50, 1010 L123-125). That is
**model-directed compaction at a threshold**, not continuous context editing. The documents never say this
openly, and the README still describes the old idea. [FACT]

**Prior art.**
- **Rule-based masking is a hard baseline.** On SWE-bench Verified, observation masking cut cost by about 50 %
  against the raw agent, matched or beat LLM summarization, and a hybrid saved another 7-11 % [PRIOR ART:
  arXiv 2508.21433 v3]. In that study, observations made up about 84 % of a turn's tokens. So the shrink
  potential lies almost entirely in old tool outputs, which a rule can find without asking the model.
- **Provider-side context editing is rule-based, not model-based.** Anthropic's `clear_tool_uses_20250919`
  clears the oldest tool results above a token trigger, keeps the last N, and has `clear_at_least` so that
  breaking the cache is worth it. Reported: 84 % fewer tokens on a 100-turn web-search eval, +29 %
  (context editing) and +39 % (with the memory tool) on an internal agentic-search eval [PRIOR ART:
  claude.com/blog/context-management; platform.claude.com/docs/en/build-with-claude/context-editing]. The
  part the model drives there is the **memory tool** (writing notes to files), not editing the transcript.
- **Self-managed context works when the model is trained for it.** AgentFold (multi-scale folding of its
  own history, ICLR 2026, arXiv 2510.24699) and Context-Folding / FoldGRPO (branch and fold, arXiv
  2510.11967) report strong results, but both rely on SFT/RL. Context-Folding attributes +20 pp
  (BrowseComp-Plus) and +8.8 pp (SWE-bench Verified) to RL [PRIOR ART]. This is the closest prior art to
  FOLD, even in name, and the tickets never mention it. A prompt-only frontier model is not that system.
- **MemGPT/Letta** started with the main agent editing its own memory through function calls. Letta later
  moved memory management into a separate background "sleep-time" agent, because memory built up
  incrementally inside the main loop became "messy and disorganized" and slowed responses [PRIOR ART:
  letta.com/blog/sleep-time-compute; docs.letta.com sleeptime guide]. This cuts directly against decision
  1000 L54-55 / 1010 L44-47 ("no separate cleanup model").
- **Sub-agents** (Claude Code, Hermes `delegate`, Context-Folding's branches) keep exploration traces out of
  the main context entirely. Context-Folding's branch/return gets most of its gain this way. [PRIOR ART;
  JUDGEMENT on how much it transfers]

**[JUDGEMENT]** One part of the premise is defensible and new enough to be worth testing: **lossless,
addressable stubs (FOLD + LOAD) instead of lossy summaries**. Whether the *main model* should choose what to
fold is the weak part. The evidence says a rule picks the targets about as well, and a trained model picks
them better. A prompted model has to beat the rule while paying for the decision with output tokens,
attention and an extra round-trip. Expect a null or negative result for "LLM decides" and a possible
positive result for "lossless stubs vs. Hermes' lossy summary at the window limit". The plan should be
built to detect the second.

## 2. Cost model

**Cache prices [PRIOR ART: platform.claude.com prompt-caching docs, fetched 2026-12-08]:** 5 min write
1.25x, 1 h write 2x, read 0.1x (0.05x on Opus 5.5 / Sonnet 5.5, 0.025x on some others). Up to 4 breakpoints.
A change at message position p invalidates everything after the last breakpoint before p.

**Hermes TTL [FACT]:** `prompt_caching.cache_ttl: auto` uses **1 h for human-paced sources** (cli, tui,
messaging) and 5 min for machine-paced ones (subagent, cron, api, batch, ...)
(`agent/prompt_caching.py` L151-169, F-29ZYG). The same comment reports that 63 % of interactive
cache-write tokens were cold re-writes after a 5-60 min idle gap.

**Break-even for one cleanup [JUDGEMENT, simple model].** Context of T tokens, a fold at position p removes
S tokens, the suffix is L = T - p, write multiplier w, read multiplier r. The extra cost of the cleanup is
the re-write of the suffix minus what would have been read anyway, ~(w - r)(L - S), plus the extra
`context_ops` round-trip (~r·T reading plus output tokens at ~5x the input price). The saving is r·S per
later call. Break-even calls N ≈ [(w - r)(L - S) + r·T + 5·ops_out] / (r·S).
- T = 130k, fold of S = 20k at p = 20k, w = 1.25, r = 0.1, 300 output tokens: N ≈ 59 calls.
- The same with S = 60k: N ≈ 12 calls.
- With the 1 h TTL (w = 2): about 1.7x worse. With r = 0.05 (Opus 5.5): the denominator halves, so N
  roughly doubles.
- **Paradox:** the oldest content is the natural thing to fold, but folding it maximises L, which is the
  expensive part. Folding recent content is cheap but removes what the model is using.

**When it is cheaper:**
- the cache is cold anyway (idle gap past the TTL, model switch, after a sanctioned compaction);
- providers or local runtimes without prompt caching, where input tokens are paid at full price every call;
- sessions that would otherwise hit the window and trigger a full Hermes compaction, which costs a full
  miss **plus** a lossy summary call.

**When it is worse:** warm, machine-paced tool loops, which is exactly where most context grows; small
folds; sessions that end within a few dozen calls after the fold; and any REPL/SUMMARIZE whose output
tokens (main model) or full-price input (summariser) exceed what the fold saves.

**Other costs the plan does not count:**
- **IDs on every message** (1010 L115-117): random Base32 IDs tokenise to about 3-6 tokens, plus brackets,
  so about 5-8 tokens per message. Negligible against tool outputs. [JUDGEMENT]
- **SUMMARIZE** reads all `replace` + `ctx` blocks as a fresh prompt. That is a full-price input with no
  shared cache prefix, plus output, and the call blocks inside the tool call (1010 L78-79). With the main
  model as default summariser (L81), this is the expensive path. [FACT for the design; JUDGEMENT for the
  cost]
- **Hermes commit per turn.** `should_compress_preflight()` returns True "when request-only folds exist"
  (1010 L120-121), so every turn after any op runs a full Hermes compaction transaction: system prompt
  rebuild, MCP tool refresh, session DB rewrite with archived `compacted=1` rows (F-2A1SP L4106-4168,
  L2996-3040) [FACT]. A memory-tool write earlier in the session changes the rebuilt system prompt, and then
  the **whole** prompt misses, tools included.
- **Latency** for re-prefilling the suffix, which also matters for local models with a KV cache. [JUDGEMENT]

**Bottom line [JUDGEMENT]:** this is not a cost-saving device in the warm-cache regime. Sell it, and measure
it, as a **quality and continuity** device (staying under the window without a lossy reset), with cost as a
constraint ("no worse than X %").

## 3. Model behaviour

**[JUDGEMENT]** Expected failure modes, roughly in order of likelihood:
1. **Never or minimal folding.** Models put the user's task first and treat housekeeping as a chore: they
   send a token op or ignore the notice. The emergency ladder then does the work, and the run is in effect
   the rule baseline. Measure the share of shrink done by `compress()` versus by `context_ops`.
2. **Valid but wrong IDs.** The Luhn check character (1010 L23-27) catches transcription typos. LLMs rarely
   make those. They make **reference errors**: the ID of the neighbouring block, or an ID remembered from
   an earlier render. A valid ID passes every check and folds the wrong block silently. Fix: each op names
   something checkable (a short quote, the tool name or the file path), and the engine verifies it against
   the block.
3. **Blind sizing.** The rendering shows `[B-7K3Q]` but no size. Models cannot estimate token counts of their
   own context well, so they will fold small, salient blocks and leave large, boring ones. If you fix this
   by listing the largest unprotected blocks with their sizes, you have handed the decision to a rule, which
   supports the "rule proposes, model approves" variant below.
4. **Fold-then-load churn.** LOAD returns the original as a new tool result at the tail (1010 L62). The stub
   stays, so the content now exists twice, and the next cleanup folds it again. Nothing bounds this loop.
   Measure "LOAD of a block folded within the last k turns".
5. **REPL self-poisoning.** REPL lets the model swap a tool observation for its own paraphrase (1010 L61).
   The model then reads its own words later as if they were ground truth. Mark REPL text as
   model-authored in the rendering, or drop REPL.
6. **ID imitation.** If every message, assistant rows included, starts with `[B-xxxx]`, models tend to copy
   the pattern into their own replies, and those reach the user. It needs a strip or a check.
7. **Distraction.** A cleanup notice mid-task pulls attention and output away from the task. The
   prior-art concern that memory management inside the main loop degrades it (Letta, above) applies here.

**Is "the LLM writes the ops itself" right?** **[JUDGEMENT] Not as the only variant, and not before evidence.**
The decision (1000 L54-55) removed the cheaper alternatives without testing them:
- (a) **rule-only** folding with lossless stubs and LOAD: the key ablation;
- (b) **rule proposes, model approves**: the engine lists 5-10 candidates with sizes as `1..10`, and the
  model answers `FOLD 1,3,7` or `KEEP all`. That avoids ID errors and blind sizing and costs fewer output
  tokens;
- (c) a **cheap side model** doing the cleanup when the cache is cold (between human turns, Letta-style),
  which also removes the cost problem.
The main model keeps one job only it can do: saying "I still need B-x" (pin) and "bring back B-x" (LOAD).

## 4. Design flaws, contradictions, unclear points

1. **Concept drift with no record.** README L5 and 1000 L17 ("hints ... with each response", "applied before
   the next turn") conflict with 1000 L39-40 and L46-47 (a tool call, run immediately, triggered from
   outside). Update the README and the ticket text, or keep both modes deliberately.
2. **1000's acceptance criteria are not met, yet the plan moved on.** 1000 L29 asks for "at least two
   candidate encodings compared on token cost and parse safety". No comparison exists. 1000 L31 asks for a
   *minimal* prototype with one applied and one rejected hint, but 1010 is a full product plan (L188-196).
3. **Running turn protected vs. the in-loop notice.** 1010 L94 protects the running turn, while L35-36 injects
   cleanup notices inside the tool loop. In a single-turn agentic task the model can fold nothing. Either
   protect only the last K tool pairs, or say that the design targets multi-turn chat only.
4. **Real user messages are always protected** (1010 L91-94). Users paste large logs and files, so the biggest
   block may be unfoldable. Allow folding a user block to a stub, with LOAD, while keeping its text
   verbatim in the store. That is lossless, so protecting it by forbidding the fold buys nothing.
5. **"Last N turns" is undefined** (1010 L94), and the ladder protects a different set: "the system row, the
   last real user row or tool pairs" (L132). Ladder step 3 says "never touch ... tool pairs", which read
   literally forbids step 2 (most old blocks *are* tool pairs). It presumably means "never split".
6. **Block granularity is not specified.** Is an assistant row with 3 parallel tool calls one block or three?
   Does FOLD on a tool result also fold the call (L95: "folded together")? The call's arguments are JSON
   and the row must keep its `tool_call_id`, so a "stub" for a tool call has no valid shape. Proposed rule:
   FOLD replaces the **result content** only and keeps the call skeleton and IDs. FOLD on an assistant row
   with calls folds its text and all of its results.
7. **"Byte-identical durable commit" is false in Hermes** (1010 L120-122, AC L204). [FACT] The commit
   rebuilds the system prompt and tool schemas (F-2A1SP L2996-3040), folds a todo snapshot into the trailing
   user row (L2919-2993), and runs `_ensure_compressed_keeps_last_assistant_reply` and
   `_ensure_compressed_has_user_turn` (L4111-4126). 1002 listed this as open risk 4 (1002 L309-311), and 1010
   then claimed it away. The equality holds only if nothing in the system prompt changed and no todos
   exist. Also unspecified: is the `[B-x]` prefix written into stored content at commit time? If it is,
   `select_context` must not add it a second time, and the Hermes UI and session search will show the
   prefixes.
8. **Two sources of truth.** The plugin fold map in SQLite and Hermes' stored transcript (after commits) must
   agree across clones, hygiene agents, restarts and the silent fallback to the built-in compressor when
   `clone_for_agent()` raises (1002 L110). This is the most likely source of bugs, and the plan does not
   list it as a risk.
9. **DROP contradicts "nothing is deleted".** 1010 L48-52 and L63 keep dropped content forever. A user who
   says "forget X" means delete it. Hermes also keeps archived `compacted=1` rows. So DROP is a promise the
   system does not keep, and the user message asking to forget is itself protected and stays in context,
   often holding X ("forget my key abc123"). Either make DROP a real erase in both stores (and break
   "append-only" honestly), or remove DROP from the prototype. It has nothing to do with the research
   question.
10. **The FOLD `key` namespace is redundant** (1010 L60, L62). The block ID already addresses the stored
    original. A free-text key adds tokens, a collision case and typo risk without a check character.
    `FOLD B-x stub` plus `LOAD B-x` is enough.
11. **LOAD mixes in Lynx** (`LOAD F-...`, `LOAD C-...`, 1010 L62, L111). That is code search, which the Lynx
    MCP tools already provide. Scope creep. Remove it.
12. **SUMMARIZE ordering.** With a non-contiguous `replace` list, the summary sits "at the position of the
    first `replace` block" (L73), which moves later facts earlier and breaks chronology. Also, "no stubs for
    them" (L76-77) means the model can no longer see that B-d existed unless it reads the source list.
    That is fine, but then LOAD must accept IDs that are not visible.
13. **The fill-level notice is persisted in the user row** (1010 L32-34, L40-42). It becomes part of a
    *protected* real user message forever, so the notices pile up and cannot be folded. Check also that
    `_is_real_user_message` still classifies the row correctly.
14. **Thresholds do not line up.** Cleanup at 60-70 % (L124), the engine threshold at 0.90 (L174-175), and
    Hermes gateway hygiene hard-coded at 0.85 on a rough *stored* estimate after a restart (1002 L304-306).
    After a gateway restart with request-only folds not yet committed, hygiene fires on the unfolded size.
    The ladder must then do in one pass what the model was supposed to do, so the run collapses to the
    rule baseline without anyone noticing.
15. **Provider replay data** (1010 L146-147). If Hermes resends `anthropic_content_blocks` byte for byte,
    then (a) the `[B-x]` prefix may never reach the model for those assistant rows, and (b) editing them
    beside signed thinking blocks needs checking against the provider rules. This is unclear and untested.
16. **The append-only six-table store** (L134-145) duplicates what Hermes' session DB already archives. For
    the research question you need only: fold map, ops log, usage log.
17. **The 5 % guarantee is asserted, not shown** (1002 L224 "always beats the 5 % bar"). It fails when most
    tokens sit in the system prompt, protected user rows and the protected tail, which is plausible after a
    big paste. The failure is a session reset (1002 L209-213).

## 5. Dependency risk on Hermes and platform choice

- **[FACT]** The tickets already document drift: the index revision and the installed revision differ, so
  line numbers can be off (1010 L221-222). Dev is on `origin/main` 9dcc0aec while the install is v0.23.6
  (L225-227). Hermes code comments cite issue numbers above 137,000 and a "maintainer-directed #95681 arc"
  that changed the system-prompt rebuild policy (F-2A1SP L3012-3033). This code is moving fast.
- **[FACT]** The design depends on many host behaviours that are not part of the published plugin contract:
  the once-per-turn preflight (2b), the 5 % progress rule, hygiene at 85 %, the todo fold, the system-prompt
  rebuild at the boundary, the `api_content` sidecar, the private seams `_compression_block_reason` and
  `_automatic_compression_blocked` (1002 L134-137, L314-315), and the prompt-cache clock, which is not on
  the plugin API (1010 L108).
- **[FACT]** One engine only (1001 L41-42). The plugin replaces a 5,000-line, tuned compressor. So the
  "plain Hermes" baseline is a strong, moving target, and the A/B shifts with every `hermes update`.
- **[FACT]** Silent fallback: the engine falls back to the built-in when the plugin is not found, when
  `clone_for_agent()` raises, or in `--safe-mode` (1002 L110). Every evaluation run must assert
  `context_compressor.name == "lynx_blocks"` on every agent and clone, or results are contaminated.
- **[FACT]** The 1001 survey was not checked against a running harness (1001 L48).
- **[JUDGEMENT]** Hermes is a reasonable *product* target: one swappable engine slot, `ctx.llm`, cache
  metrics. It is a poor *research* platform: high variance from its own prompts and scaffolding, hidden
  rewrites at the boundary, long-lived chat sessions with no task set and no ground truth. For the research
  question, use a minimal loop you control (about 300 lines over the provider SDK, or mini-SWE-agent /
  SWE-agent, where published masking and summarization numbers and code exist: arXiv 2508.21433). Port to
  Hermes only once the effect is shown.

## 6. Evaluation plan

The plan (1010 L181-186, AC L206: "one A/B run is documented") **cannot show a real effect**. [JUDGEMENT]
- **Sample size.** One task and one run cannot separate signal from the run-to-run variance of agent runs.
  For pass rate, a paired design detecting a 10 pp difference with about 20 % discordant pairs needs about
  150 tasks (McNemar, alpha 0.05, power 0.8; reviewer estimate). Cost differences have lower variance:
  about 30 tasks x 3 seeds may be enough to see ±15 %.
- **Missing baselines.**
  - B0: raw transcript, no management, up to the window;
  - B1: plain Hermes built-in compaction (planned);
  - B2: **observation masking** (keep the last M tool outputs, placeholders for the rest);
  - B3: **rule-based FOLD with LOAD available**: same stubs, same LOAD tool, no model decisions. This is
    the essential ablation;
  - B4: provider context editing (`clear_tool_uses`) when the model is Claude;
  - B5: rule proposes / model approves (section 3);
  - B6: the planned LLM-ops variants.
- **Missing metrics.**
  - task success;
  - total cost priced with the real cache multipliers and TTL;
  - output tokens spent on ops;
  - latency;
  - ops per cleanup and op rejection rate by reason;
  - **wrong-target rate** (valid ID, wrong block, judged afterwards);
  - **regret**: LOAD of a recently folded block;
  - share of shrink done by the emergency ladder vs. by the model;
  - number of full Hermes compactions and session resets;
  - **recall probes**: questions about facts that sit only in folded or summarized blocks.
- **Missing task set.** There must be **context pressure**, or no policy matters. Options:
  - SWE-bench Verified subset (50-150 tasks) with an artificial budget (32k-64k) to force management;
  - BrowseComp-Plus, the long-horizon research benchmark used by Context-Folding;
  - for the Hermes chat use case: long multi-session conversations with planted facts (LongMemEval-style)
    plus probes.
  Each needs ground truth.
- **Regime split.** Report warm-cache (machine-paced) and cold-cache (human-paced, gaps over the TTL)
  separately. They give opposite cost signs (section 2).
- **Pre-registration.** Write down the primary hypothesis and metric before the runs. Example: "Lossless
  stubs (B3) keep task success within 2 pp of B0 at less than 60 % of its cost, and LLM-ops (B6) beat B3 on
  recall probes."

## 7. Scope and the smallest useful experiment

**[JUDGEMENT]** The plan is too big for a prototype. Sub-tickets 1011-1016 add up to a production plugin:
codec port, DSL, append-only DB, lifecycle and clones, the emergency ladder, gateway hygiene E2E,
SUMMARIZE, Lynx LOAD. None of it answers the main question, which is "do model-chosen, lossless folds beat
simple rules?". About 70 % of the effort is Hermes-specific and is thrown away if the answer is no.

**Smallest experiment (1-2 weeks):**
1. **Offline replay, no harness.** Take about 50-100 long existing trajectories: published SWE-agent
   trajectories (JetBrains-Research releases with 2508.21433), or exported Hermes sessions from
   `~/.hermes` if their content allows it. At a cut point, build the context under B0, B2, B3 and an LLM-ops
   policy (one prompted call that returns FOLD lines over an ID-annotated transcript). Then measure:
   (a) tokens kept; (b) simulated cache cost with the real multipliers; (c) accuracy on 3-5 probe questions
   per trajectory about earlier facts, with and without LOAD allowed; (d) next-action agreement with the
   original trajectory. This takes about 300-500 lines of Python. It tests ID error rates, fold quality,
   LOAD behaviour and cost with zero Hermes work.
2. **Live small run.** In mini-SWE-agent or your own loop: 50 SWE-bench Verified tasks, a 48k budget,
   B2 vs. B3 vs. LLM-ops, 2 seeds. Ops: FOLD, LOAD, nothing else. IDs: short ordinals with a quote check
   first. Add typo-safe IDs only if reference errors show up.
3. **Go/no-go:** continue to Hermes only if LLM-ops beat B3 on success or on recall at equal cost, or if B3
   alone beats Hermes' built-in compaction at the window limit. In the second case, ship B3 as the Hermes
   plugin and keep the model-driven part optional.

---

## Recommended changes (ranked)

1. **Add the rule-based lossless-fold baseline (B3) and observation masking (B2)** as the primary
   comparison. Without them the experiment cannot answer its own question.
2. **Run the offline replay experiment (section 7) before 1011-1016.** Put the Hermes plugin on hold until
   it gives a go.
3. **Rewrite the cost claim.** Drop "costs no extra cache miss" (1010 L120-122) and the byte-identical AC
   (L204), or reduce it to "byte-identical when the system prompt is unchanged and no todos exist". Count
   the Hermes system-prompt and tool rebuild at every commit, and the 1 h TTL write price. Use the
   prototype mainly where the cache is cold, and say so.
4. **Fix the protection rules.** Allow folding inside the running turn, except the last K tool pairs. Make
   user blocks foldable to a lossless stub. Define N and K. Align ladder step 3 with step 2.
5. **Define block granularity and tool-pair semantics.** FOLD replaces result content only, keeps the call
   skeleton and IDs, and covers parallel calls.
6. **Add a reference check to ops** (a quote, tool name or path that must match the block) and render block
   sizes in the cleanup notice. Consider "rule proposes, model approves" as the default interface.
7. **Cut the scope of the first prototype.** Remove DROP, REPL, SUMMARIZE, `LOAD F-/C-` and FOLD keys. Keep
   FOLD, LOAD and optionally PIN. Replace the six-table append-only store with fold map + ops log + usage
   log.
8. **Rebuild the evaluation plan:** 50-150 tasks under context pressure, paired, 2-3 seeds; the metric list
   in section 6; warm and cold regimes reported separately; hypothesis written down before the runs.
9. **Guard against silent fallback.** Assert the engine name in every agent and clone, and log every
   `compress()` trigger and its share of the shrink.
10. **Reconsider the "no separate cleanup model" decision** (1000 L54-55). Test a cheap side model doing
    cleanup at cold-cache moments as one arm.
11. **Close the bounded-loop gap.** Do not refold a recently loaded block for k turns, and measure regret.
12. **Update README L5 and 1000 L17** to the real concept (model-directed, threshold-triggered folding with
    lossless stubs), and record the prior art (AgentFold, Context-Folding, Complexity Trap, Anthropic
    context editing and memory tool, Letta sleep-time) in 1000.
13. **Decide DROP honestly:** a real erase in both stores, or no DROP. Do not keep a "forget" that keeps
    everything.
14. **Write down the remaining Hermes risks in 1010:** two sources of truth, a compaction transaction every
    turn, hygiene after a restart on unfolded size, replay blocks hiding ID prefixes.

## Sources

- Lindenbauer et al., "The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization
  for Agent Context Management", arXiv 2508.21433 (https://arxiv.org/abs/2508.21433)
- Ye et al., "AgentFold: Long-Horizon Web Agents with Proactive Context Management", arXiv 2510.24699
  (https://arxiv.org/pdf/2510.24699), ICLR 2026
- Sun et al., "Scaling Long-Horizon LLM Agent via Context-Folding", arXiv 2510.11967
  (https://arxiv.org/pdf/2510.11967), ICML 2026
- Anthropic, "Managing context on the Claude Developer Platform" (https://claude.com/blog/context-management)
- Anthropic docs, context editing (https://platform.claude.com/docs/en/build-with-claude/context-editing)
- Anthropic docs, prompt caching (https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- Letta, "Sleep-time compute" (https://letta.com/blog/sleep-time-compute) and sleep-time agents guide
  (https://docs.letta.com/guides/agents/architectures/sleeptime/index.md)
- Hermes source (Lynx index `hermes_agent`): `agent/conversation_compression.py` L2919-3040, L4063-4168
  (F-2A1SP); `agent/prompt_caching.py` L151-169 (F-29ZYG); `agent/AGENTS.md` L55-92 (F-29V1F);
  `agent/turn_request_assembly.py` L168-185 (F-29PQ7)
