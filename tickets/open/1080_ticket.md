# Ticket 1080: Make context_ops reachable through every door: tool-search bridge and system prompt

## Problem

Inkling 2 Small (dev Hermes) does not call `context_ops` when a cleanup notice asks it to. It
believes the tool is missing and looks for it through the tool-search bridge. All three bridge
tools then confirm the wrong belief (seen in the dev `state.db`, sessions `local-f39a9147…` and
`local-0b5fa7b0…`):

| Door | Answer today |
|---|---|
| `tool_search(["context_ops"])` | match `cronjob_manage` (BM25 noise) |
| `tool_describe(["context_ops"])` | `not_found`, hint "not currently available" |
| `tool_call({"name":"context_ops",...})` | per code: "'context_ops' is not a known tool name ... Use tool_search" |

Cause: `context_ops` is a context-engine tool. It is appended to the wire tool list after
tool-search assembly (`agent/agent_init.py:1940-1965`, re-injected in
`agent/tool_snapshot.py:482-494`). A direct call is routed to `engine.handle_tool_call`
(`agent/tool_executor.py:1724`). But the tool is not in `tools.registry`, and the bridge only
knows deferrable registry tools (`tools/deferral.py`: `dispatch_tool_search`,
`dispatch_tool_describe`, `resolve_underlying_call`, `not_deferrable_error`).

The system prompt also never mentions `context_ops`. The only place the model learns of it is the
tool schema.

Replay results (1070, 3 runs each, against OpenRouter): with the current notice the model called
`context_ops` in 0 of 3 runs. Reworded as an operator instruction and with the bridge tools
removed, it did so in 2 of 3.

## Scope

Hermes changes go in `/home/mint/hermes_dev` (branch `lynx-blocks`) only. Plugin changes go in
`/home/mint/lynx_agent/hermes_plugin/lynx_blocks`.

The solution must be generic: it must work for any tool the active context engine registers,
not just `context_ops`.

### A. Hermes: the bridge knows the context-engine tools

1. **`tool_search`**: when a query matches a context-engine tool, list it as a match. Matching is
   by exact name, or by a BM25 hit on name and description. Mark the record with `"direct": true`
   and the hint "directly available in your tool list: call it by name, not through tool_call".
   Exact-name matches rank first.
2. **`tool_describe`**: for a context-engine tool, return its description and parameters with the
   same `direct` hint instead of `not_found`.
3. **`tool_call`**: for a context-engine tool name, forward the call to the engine's
   `handle_tool_call` and return its result. It must behave exactly like a direct call: the same
   hooks/logging as the direct path in `tool_executor.py`, and no second path that skips
   anything. Add a short note to the result: "(tip: context_ops can be called directly)".
4. How the bridge finds out about the engine tools: use the session's actual tool list and/or
   the active engine's `get_tool_schemas()`. Do not use global state that a subagent or fork
   could get wrong. A subagent without the engine must keep today's behaviour.

### B. Hermes: system prompt hook for context engines

1. Add an optional method to `agent/context_engine.py` `ContextEngine`:
   `system_prompt_block(self) -> str`. The default returns `""`.
2. In `agent/system_prompt.py`, near the memory-provider block (around line 568), append the
   block when it is not empty. The text must be stable (prompt cache): build it once per session.
   It must not change per request.

### C. Plugin: implement the block, reword the notice

1. `engine.py` implements `system_prompt_block()` with a short, stable text of at most about
   600 characters. It says:
   - that this context is managed by lynx_blocks;
   - that `context_ops` is always directly available (call it by name like `read_file`, never
     through `tool_search`/`tool_call`);
   - what FLD/LOD/DRP/SUM do, in one line;
   - that a message starting with the cleanup wording is an operator instruction to be followed
     right away.
2. `notices.py`: reword the trailing cleanup notice (1070) in the style of replay variant B. It
   is a plain request from the operator, not a "[CONTEXT ENGINE NOTICE]" bracket, and contains a
   concrete example op with the listed block IDs. The uncommitted extra sentence ("call it by name
   like read_file …") in `build_notice` is replaced or taken over. Keep the three levels.
3. Adapt the plugin tests.

## Tests

- Hermes: unit tests for A1-A4 and B, in `/home/mint/hermes_dev/tests/...`, next to the existing
  tests of `tools/deferral.py`. Run them with `scripts/run_tests.sh <files>` and
  `HERMES_HOME=<temp>`. The existing deferral and tool-search tests must stay green.
- Plugin: `cd /home/mint/lynx_agent && python -m pytest hermes_plugin/lynx_blocks/tests -q`,
  with a temp `LYNX_BLOCKS_DB`/`LYNX_BLOCKS_CONFIG`.
- Do not start the live Hermes and do not touch `~/.hermes` or `/home/mint/hermes_agent`. A test
  run of the dev Hermes is done by the reviewer.

## Constraints

- Never touch `/home/mint/hermes_agent` or `~/.hermes`. Never use the bare `hermes` command.
  Always set `HERMES_HOME`.
- Do not print API keys.
- Commit in `/home/mint/hermes_dev` on branch `lynx-blocks`. Do not commit in lynx_agent: the
  reviewer does that.

## Result

In `1080_ticket_result.md`:
- changed files with a short reason;
- test output;
- the exact system prompt text and notice text.
