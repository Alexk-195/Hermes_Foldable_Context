# Ticket 1023 Result

Block IDs are now rendered so that the model does not imitate them. Three renderings are switchable by the setting `id_style`
(`LYNX_BLOCKS_ID_STYLE`) and were measured in scripted dev Hermes sessions (gpt-6-luna, reasoning medium). The current rendering
(`prefix`) makes the model write a block-ID marker in about 40 % of its tool-call turns; `suffix` does not help (46 %, and the
echoes are stored); `tools_only` (no ID on assistant messages) gave 0 echoes in 94 tool-call turns over two sessions while the
model addressed every block it needed. `tools_only` is the new default.

## Measurement setup
- Dev Hermes in tmux `hermes`, model `openai/gpt-6-luna`, `agent.reasoning_effort: medium`, one fresh session per variant (second run for
  `tools_only`), same prompt every time (described below), `LYNX_BLOCKS_ID_STYLE=<variant>`, a database of its own
  per variant in a directory of its own: `~/.local/share/lynx_blocks/run_1023/<variant>/lynx_blocks.db` (see Problems 1: `blocks/` sits next
  to the database, so two databases in one directory collide).
  Settings as in 1018 so that cleanup notices and folds happen: `LYNX_BLOCKS_CLEANUP_FRACTION=0.025 LYNX_BLOCKS_EMERGENCY_FRACTION=0.07
  LYNX_BLOCKS_EMERGENCY_TARGET=0.045`, protection N=2, K=3. The dev gateway was killed and Hermes restarted for every variant
  (it carries the environment).
- Prompt (identical): read the first 150 lines of 12 files of `hermes_plugin/lynx_blocks` one call at a time, count the `def ` lines of each
  with a search call, fold the read and the search call of each file into one line with one `context_ops` FLD (naming blocks by the IDs
  seen), follow cleanup notices, answer with 12 lines. This gives about 45-50 tool-call turns, 12-15 `context_ops` calls and a growing set of IDs and stubs.
- Instrument: new `scripts/echo_rate.py --since "<time>"`. Echo = an assistant output that starts with or contains an ID-shaped marker
  (`[B-xxx]` or `⟦B-xxx⟧`; the check character is **not** verified, see finding 2). Sources: assistant rows of the session in Hermes'
  `state.db` that contain a marker (the lynx DB cannot be used: leaf text is stripped of echoes on registration), plus the
  `Discarding bare tool-call marker` lines of `agent.log` for the session (Hermes drops a bare `[x]` beside a tool call before storing
  the row, so it only shows in the log). Denominators: assistant outputs (stored rows + discarded markers) and tool-call turns.
- Pilots: five short sessions (6-26 tool-call turns, `prefix`, the last two with the low cleanup line) in which the model made no real `context_ops` call (0-2 failed ones): 0 echoes. In 1018 the
  first discarded marker also came right after the first `context_ops` call. The echo needs the model to work with IDs, so the measured
  task folds after every file.

## Numbers
| Variant | Rendering | Session | Assistant outputs | Tool-call turns | Echoes | Echo rate | FLD applied / rejected |
|---|---|---|---:|---:|---:|---:|---|
| a `prefix` (previous default) | `[B-x] text` on every message | 1 | 82 | 81 | 33 (all bare `[B-x]` beside a tool call, discarded by Hermes, in the log only) | 40.2 % of outputs, 40.7 % of tool-call turns | 13 / 5 (2 pair errors, 3 protection) |
| b `suffix` | text, then a line `⟦B-x⟧` on every message | 1 | 46 | 45 | 21 (all stored by Hermes, start of the content) | 45.7 % of outputs | 12 / 5 (1 pair error, 4 protection) |
| c `tools_only` | `[B-x]` on user and tool messages, stubs, summaries; none on assistant messages | 1 | 44 | 43 | 0 | 0 % | 26 / 3 (all protection) |
| c `tools_only` | same | 2 | 52 | 51 | 0 | 0 % | 21 / 11 (all protection) |

One session per `prefix`/`suffix`, two for `tools_only` (cost; the gap 40-46 % against 0 of 94 turns is far outside noise).
Variant d (compact index in the notice) was not built: without inline IDs the model would see no ID before the first notice
(65 % of the window by default), so it cannot fold anything earlier, and the notice would carry the index of every block each time.

## Findings
1. The `suffix` form is worse than `prefix`: the echo is `⟦B-x⟧`, which Hermes does not recognise as a bare marker, so it is stored
   in the session and shown (21 of 46 rows). The plugin strips it from the leaf text and from the rendering, so the model is not
   shown its own echo.
2. The echoed IDs are mostly **invented**: `[B-ZZ5]`, `[B-ZY4]`, `[B-ZWB]`, ... (in 1018: 172 log lines, only 11 of them with a valid check character:
   the model guesses the next ID). `strip_echo` only removed IDs with a valid check character, so invented ones stayed
   in leaf text and rendering. Now every ID-shaped tag (`B-` plus 1-8 characters) at the very start or end of an assistant text is stripped.
3. Why `tools_only` works: the model copies the pattern it sees at the start of its own previous messages. If its own messages carry no
   ID, there is nothing to copy; the IDs it sees (tool results, stubs, user messages) are not its own output.
4. Addressing: a tool call (assistant row) has no ID in `tools_only`. The model names the result (`FLD B-5P B-7J stub` = two results);
   with `complete_pairs` the call joins the op automatically. Over the two sessions 47 FLD ops were applied, none was rejected for a pair
   problem or an unknown ID (all 14 rejections were the K=3 protection of the newest pairs, which the prompt invites). In `prefix` 2 of 18 FLD ops and in `suffix` 1
   of 17 failed because the model named only one half of a pair. Text of an assistant row without a call is reached by a range `B-a..B-d` over
   the IDs around it (unit test; the tool description says so).

## Changes Made
- `message_blocks.py`: `ID_STYLES`, `render_leaf(api_msg, bid, style)` and `build_request(..., id_style=)` (prefix / suffix / tools_only, also for Anthropic
  replay blocks), `suffix_content`, `_suffix_anthropic_blocks`; `strip_echo` strips ID-shaped tags (real or invented, `[B-x]` and `⟦B-x⟧`) at the start and
  at the end of an assistant text, in the first and last text part of a part list and in the first and last Anthropic text block.
  The pure-function default of `build_request`/`render_leaf` stays `prefix`; the engine always passes the configured style.
- `settings.py`, `config.example.yaml`, `CONTRIBUTING.md`: setting `id_style` (`LYNX_BLOCKS_ID_STYLE`, choices checked, **default `tools_only`**).
- `context_ops_tool.py`: `tool_description(style)`, `tool_schema(style)` (only the sentence about IDs differs; `prefix` text unchanged), `EngineConfig.id_style`;
  `engine.py`: passes the style to `build_request`, `get_tool_schemas` returns the schema of the style; `notices.py`: syntax reminder wording per style.
- `tree_ops.py`: `apply_ops(..., complete_pairs=)` / `check_removable` returns the blocks to remove; with `tools_only` a call and its result are removed
  together when only one is named (protection is checked on the completed set).
- `hooks.py`, `__init__.py`: new hook `transform_llm_output` strips an echoed ID from the final reply before Hermes shows or stores it (see Proposal 1032).
- `scripts/echo_rate.py` (new): the echo-rate instrument.
- `tickets/open/1010_ticket.md`: "How the plugin works" 1 updated.

## Proposal 1032 (strip bare-ID assistant content before Hermes shows or stores it)
- **Final replies: done** through the `transform_llm_output` hook (called before the row is persisted; an echoed ID at the start or end is removed).
  Limits: Hermes ignores an empty replacement, so a reply that is nothing but an ID is left alone; it is rare because the model writes the bare marker beside tool calls.
- **Tool-call turns: not possible from the plugin.** No hook sees or changes the assistant message of a tool-call turn before it is stored/shown:
  `transform_llm_output` only runs on the final reply, `on_stream_delta` / `on_interim_message` are immutable observers, `pre_api_request` /
  `post_api_request` are observers. Hermes itself already drops a bare `[x]` marker beside a tool call before storing (`stage_tool_call_message`,
  `Discarding bare tool-call marker`, row stored with empty content), so the stored row is clean for `[B-x]`; only the streamed display and the log line remain.
  A non-bare echo beside a call (`[B-x] Let me read`) or the `⟦B-x⟧` form is stored by Hermes, but never rendered back to the model (stripped in leaf text and rendering).
  The real fix is not to give the model a pattern to copy (`tools_only`): the log lines are gone (0 in both sessions).

## Testing
- New `tests/test_id_style.py` (21 tests): rendering of the three styles incl. Anthropic blocks and determinism, tool description per style, setting file/env/invalid,
  `strip_echo` both ends and both forms, invented IDs, the `transform_llm_output` hook, addressing in every style (single result ID with pair completion under
  `tools_only`, ranges over assistant text), protection still honoured with completed pairs. `test_engine.py` gets a host-level test of the default style.
  Existing tests that assume the `prefix` rendering now set `id_style="prefix"`; `test_notices.py` expects invented IDs to be stripped; `test_notices_hermes.py` expects the third hook.
- Pure-logic suite: `cd /home/mint/lynx_agent && .../venv/bin/python -m pytest -q` -> `285 passed, 7 skipped`.
- Hermes suite: `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh /home/mint/lynx_agent/hermes_plugin/lynx_blocks/tests -q` -> `Summary: 21 files, 346 tests passed, 0 failed`.
- Live: the measurement sessions above (real model, real engine and hooks); the dev gateway was killed afterwards, Hermes exited, the pane cleared.

## Problems and notes
1. `blocks/` is stored next to the database file. Two databases in one directory (as in `~/.local/share/lynx_blocks/run_1023_<variant>.db`) share block files, and the second
   run's first fold failed with `block file ... B-8G.md exists already`. The measurement uses a directory per database (`run_1023/<variant>/`). Worth a ticket: block files could live in a
   directory named after the database file.
2. The Hermes background review forks patched the skill `codebase-inspection` in the dev home during the runs (side effect of dev Hermes, not of the plugin).
3. Existing sessions of the dev home rendered with `prefix` change their bytes once when `id_style` is switched (one cache miss); within a style rendering is deterministic.
4. K=3 protection rejects a fold of the newest pair, which the prompt asks for in the measured task; that is why `FLD rejected` is not zero.
5. Changing the default to `tools_only` changes the tool description: a running session keeps the schema it started with until it is restarted (`/new`).
