# Guide for contributing to the project. Read this before modifying or creating new files and folders

## Creating new folders
If you create a new folder add also a file named `.folder_purpose.md` to the folder.
In the first line add a meaningful title what the folder is for, start the line with "#".
Optionally add more description below.

## Creating new files
If you create a source code file or a script and the language supports comments, add a comment line with `@file_purpose` tag following file purpose. Put this line as first or second line if possible or somewhere in first 20 lines.

Right below the `@file_purpose` line, add a second comment line with a `@keywords` tag followed by keywords that are **unique to this file**: the identifiers, domain terms and concepts someone would search for to land exactly here.

```python
# @file_purpose Script for printing context of the project for AI coding agents
# @keywords context list titles generate sources tickets md git branch important files agent session scope
```

The point is retrieval: full-text search and plain `grep` match a dense line of distinctive terms far better than prose. Prefer specific spellings, symbol names and the vocabulary a caller would use. Leave out words that half the repository shares (`file`, `helper`, `util`, `script`).

**When to write it:** on creation, and on modification when the file has no keyword line yet or has outgrown the one it has.

If you create a markdown documentation file, put a meaningful title in the first line starting with `#`.

## File naming conventions

- Python files: `snake_case.py`
- Shell scripts: `snake_case.sh`
- Markdown docs: `snake_case.md`

## Code styling

- Python: follow PEP 8, 4-space indent, document non-trivial functions with docstrings.

## Outline tool (read big files cheaply)
Before reading a large file, print its outline: `scripts/outline.py [--all] [--no-lines] [--undocumented] FILE_OR_DIR...`
(directories are walked recursively). It lists types/functions with line range, signature and the summary comment
(or `[no comment]`), typically 10-30 % of the file size; then read only the needed part with offset/limit.
- Uses universal-ctags (`sudo apt install universal-ctags`) plus comment extraction (docstring, `#`/`//` block above).
- `--undocumented` prints only symbols flagged `[no comment]`; `--no-lines` drops the line column; `--all` adds fields/locals.

## Hermes Agent: repositories and testing
- **Development:** only in the worktree `/home/mint/hermes_dev` (branch `lynx-blocks`, from `origin/main`;
  update with `git fetch origin && git rebase origin/main`), always with `HERMES_HOME=/home/mint/.hermes_dev`.
- **Do not touch** `/home/mint/hermes_agent` or `~/.hermes`: that is the user's live Hermes, a running gateway
  uses it, and `hermes update` manages it. Never switch branches there. `~/.local/bin/hermes` starts this live
  install, so do not use the bare `hermes` command for tests.
- **Read-only:** `/home/mint/evo970/agents/repos/*` are shallow clones for the Lynx index, pulled every night.
- **Automated tests:** `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run_tests.sh <path> -q`
  (never bare pytest; the script provisions its own test environment in the dev home).
- **Interactive tests:** in the tmux session `hermes`, which the user watches. Start and drive the dev Hermes
  there: send input with `tmux send-keys -t hermes '<text>' Enter`, read the screen with
  `tmux capture-pane -p -t hermes` (`-S -200` for scrollback).
- The plugin source lives in this repo and is linked into `/home/mint/.hermes_dev/plugins/`.
