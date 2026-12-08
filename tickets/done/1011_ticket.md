# Ticket 1011: Plugin skeleton, dev HERMES_HOME and starting Hermes from the worktree

Sub-ticket of 1010. Create the plugin folder in this repo, make Hermes load it from the dev worktree, and find out how to start
and drive the dev Hermes in the tmux session `hermes`. Rules: `CONTRIBUTING.md`, section "Hermes Agent:
repositories and testing"; facts: ticket 1010, "Notes" and "Dev environment".

## Tasks
- Create `hermes_plugin/` with `.folder_purpose.md` and the package `hermes_plugin/lynx_blocks/`:
  `plugin.yaml` if Hermes needs one, `__init__.py` with `register(ctx)` that registers a minimal engine
  (`name = "lynx_blocks"`, all methods delegating to the `ContextEngine` defaults). Every source file gets
  `@file_purpose` and `@keywords` lines.
- Link it: `ln -s /home/mint/lynx_agent/hermes_plugin/lynx_blocks /home/mint/.hermes_dev/plugins/lynx_blocks`.
- Write `/home/mint/.hermes_dev/config.yaml` with the compaction configuration from ticket 1010. Provider
  credentials are set up together with the user; do not copy anything from `~/.hermes` without asking.
- Find how to start Hermes from `/home/mint/hermes_dev` (not `~/.local/bin/hermes`, which runs the live
  install) with `HERMES_HOME=/home/mint/.hermes_dev`, and document the exact command in `CONTRIBUTING.md`.
- Check whether a user plugin's `pre_llm_call` hook needs a `plugins.enabled` entry (open question in 1010).
- Set up pytest for the pure-logic modules in this repo (`hermes_plugin/lynx_blocks/tests/`); tests set
  `LYNX_BLOCKS_DB` to a temporary file, never the machine-wide database.

## Acceptance Criteria
- [x] Dev Hermes started in tmux session `hermes` uses `lynx_blocks` (setup copied from the live install on user request; a chat turn ran; engine selection verified with the same `HERMES_HOME`; the "Using context engine" log line is suppressed for gateway agents in quiet mode)
- [x] The live install and `~/.hermes` are unchanged (gateway still running on its own version)
- [x] Start command and plugin link documented in `CONTRIBUTING.md`
- [x] Answer to the `plugins.enabled` question recorded in 1010

## Related Tickets
- Blocks: 1015
- Blocked by: -
- Related: 1010 (parent)
