# Ticket 1034: Script to watch the ops of a session live

Sub-ticket of 1030. To watch the context ops while Hermes works, the user currently runs a long
`watch -n 2 "sqlite3 ..."` command by hand. Make it a small script.

## Tasks
- `scripts/watch_ops.py` (Python stdlib only, opens the DB read-only with `file:...?mode=ro` URI):
  - `--db` (default: `LYNX_BLOCKS_DB` or the plugin default `~/.local/share/lynx_blocks/lynx_blocks.db`;
    reuse the default from the plugin instead of repeating it if the import is easy),
  - `--session` (default: the latest session), `-n` rows (default 20), `--interval` seconds (default 2),
    `--once` (print once and exit, used by tests),
  - columns: op_id, local time, author, code, result, raw (cut to 80 chars), reason (cut to 60 chars),
    fill_before -> fill_after; skip `REG` rows like the current command; newest first.
  - Clears the screen between refreshes; exits cleanly on Ctrl-C.
- `@file_purpose`/`@keywords` header; mention the script in `CONTRIBUTING.md` where the plugin test setup
  is described.
- Test with `--once` against a temp DB with a few ops rows.

## Acceptance Criteria
- [ ] `scripts/watch_ops.py --once` prints the latest ops of a session
- [ ] Documented in `CONTRIBUTING.md`
- [ ] Test green
