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
- **Start the dev Hermes** (in tmux session `hermes`; never the bare `hermes`):
  `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run-in-hermes-env python hermes`
  (`run-in-hermes-env` applies the worktree's own environment; the first call may sync it, about 1 minute).
  **Resume the last session** (after a restart, same session and same database): append `-c` to the command above
  (`... python hermes -c`; `hermes --resume <session id>` or `/resume` also work). Exit with `/exit`, kill only the dev gateway
  (check `HERMES_HOME=/home/mint/.hermes_dev` in `/proc/<pid>/environ`) when `LYNX_BLOCKS_*` variables or plugin code changed.
  Dev `config.yaml` (`/home/mint/.hermes_dev/config.yaml`): `context.engine: lynx_blocks` plus the compaction
  settings from ticket 1010. Without provider credentials in `/home/mint/.hermes_dev` Hermes offers `hermes setup`
  and does not start a chat; answer `n` and set credentials up together with the user.
- **Plugin link:** `ln -s /home/mint/lynx_agent/hermes_plugin/lynx_blocks /home/mint/.hermes_dev/plugins/lynx_blocks`.
  Selecting the engine needs no `plugins.enabled` entry; a `pre_llm_call` hook would (see ticket 1010, Notes).
- **Check the engine loads without credentials:**
  `cd /home/mint/hermes_dev && HERMES_HOME=/home/mint/.hermes_dev scripts/run-in-hermes-env python -c "from hermes_cli.config import load_config; from agent.agent_init import _select_context_engine; print(_select_context_engine(load_config()).name)"`
  prints `lynx_blocks`.
- **Tests of the pure-logic modules in this repo** (need pytest, which only the Hermes test environment has):
  `cd /home/mint/lynx_agent && /home/mint/.hermes_dev/installs/*/test-environment/gen-*/venv/bin/python -m pytest -q`
  (`pytest.ini` points at `hermes_plugin/lynx_blocks/tests/`; `conftest.py` sets `LYNX_BLOCKS_DB` to a temp file).

## lynx_blocks settings

The plugin reads the machine-wide `~/.local/share/lynx_blocks/config.yaml` file. The settings file is read with
PyYAML only (no fallback parser); PyYAML is required for the file, while a missing file needs no PyYAML. Without
PyYAML and with a file present, one error is logged and defaults plus environment are used. Set `LYNX_BLOCKS_CONFIG` to use a
different config path; the file location is independent of `LYNX_BLOCKS_DB`. Environment values override file values,
which override the defaults below. A missing file uses defaults; unknown keys, invalid values, and malformed files are
logged and ignored. The running engine checks the file's modification time at session binding, before `select_context`
and before each `context_ops` call, so edits take effect without a gateway restart.

| File key | Environment override | Default | Purpose |
|---|---|---:|---|
| `db` | `LYNX_BLOCKS_DB` | `~/.local/share/lynx_blocks/lynx_blocks.db` | Database path; block files live in `<db stem>.blocks/` next to it (e.g. `lynx_blocks.blocks/`). |
| `cleanup_fraction` | `LYNX_BLOCKS_CLEANUP_FRACTION` | `0.50` | Cleanup-notice threshold; `0` disables notices. |
| `emergency_fraction` | `LYNX_BLOCKS_EMERGENCY_FRACTION` | `0.90` | Emergency-folding threshold. |
| `emergency_target` | `LYNX_BLOCKS_EMERGENCY_TARGET` | `0.50` | Target fill after emergency folding. |
| `notice_step` | `LYNX_BLOCKS_NOTICE_STEP` | `0.10` | Above the cleanup line the notice repeats after every further share of the window (once per step, more urgent each time); `0` = one notice per crossing. |
| `emergency_in_loop` | `LYNX_BLOCKS_EMERGENCY_IN_LOOP` | `true` | `select_context` folds above the emergency line before each request, also inside a tool loop. |
| `protect_users` | `LYNX_BLOCKS_PROTECT_USERS` | `2` | Previous real user messages protected from edits. |
| `protect_pairs` | `LYNX_BLOCKS_PROTECT_PAIRS` | `3` | Newest tool pairs of the running turn protected from edits. |
| `chars_per_token` | `LYNX_BLOCKS_CHARS_PER_TOKEN` | `4` | Characters per token in the engine's own fill estimate. |
| `id_style` | `LYNX_BLOCKS_ID_STYLE` | `tools_only` | Where block IDs are rendered (ticket 1023): `tools_only` (user and tool messages, stubs, summaries; none on assistant messages), `prefix` (start of every message), `suffix` (line `⟦B-x⟧` after every message). |
| `sum.model` | `LYNX_BLOCKS_SUM_MODEL` | main model | Model used by the emergency ladder's summariser; an override requires `allow_model_override`. |
| `sum.provider` | `LYNX_BLOCKS_SUM_PROVIDER` | main provider | Provider used by the emergency-ladder summariser. |
| `sum.timeout` | `LYNX_BLOCKS_SUM_TIMEOUT` | `120` seconds | Timeout of one summariser call. |
| `sum.max_tokens` | `LYNX_BLOCKS_SUM_MAX_TOKENS` | `8000` | Maximum output tokens of one summariser call (reasoning included; sized for mandatory-reasoning models, ticket 1035). |
| `sum.stub` | `LYNX_BLOCKS_SUM_STUB` | `false` | Use the development placeholder summariser instead of a real model call. |
| `emergency.summaries` | `LYNX_BLOCKS_EMERGENCY_SUMMARIES` | `true` | Emergency folds are fold nodes written by the summariser model; `false` = headline stubs only. |
| `emergency.time_budget` | `LYNX_BLOCKS_EMERGENCY_TIME_BUDGET` | `90` seconds | All summary calls of one `compress()` (also capped at 80 % of Hermes' `compression.context_timeout_seconds`); sections without a summary get headline stubs. |
| `emergency.loop_budget` | `LYNX_BLOCKS_EMERGENCY_LOOP_BUDGET` | `30` seconds | Longest a fold inside a tool loop waits for summaries before a request; `0` = headline stubs at once. |
| `emergency.chunk_tokens` | `LYNX_BLOCKS_EMERGENCY_CHUNK_TOKENS` | `30000` | Largest input of one summary call (also at most 40 % of the window); bigger sections are split. |
| `emergency.parallel` | `LYNX_BLOCKS_EMERGENCY_PARALLEL` | `3` | Summary calls at the same time. |
| `emergency.keep_task` | `LYNX_BLOCKS_EMERGENCY_KEEP_TASK` | `true` | The emergency folds leave the first real user message (the task) alone. |
| `abstract.enabled` | `LYNX_BLOCKS_ABSTRACT_ENABLED` | `true` | Background abstracts of large leaves (ticket 1025): own blocks (kind `abstract`, edge `abstract_of`); `false` = none are written, existing ones are still used. |
| `abstract.min_chars` | `LYNX_BLOCKS_ABSTRACT_MIN_CHARS` | `5000` | Leaves above this size get an abstract. |
| `abstract.model` | `LYNX_BLOCKS_ABSTRACT_MODEL` | main model | Model of the abstract calls; an override requires `allow_model_override`. |
| `abstract.provider` | `LYNX_BLOCKS_ABSTRACT_PROVIDER` | main provider | Provider of the abstract calls. |
| `abstract.timeout` | `LYNX_BLOCKS_ABSTRACT_TIMEOUT` | `60` seconds | Abstract call timeout. |
| `abstract.max_tokens` | `LYNX_BLOCKS_ABSTRACT_MAX_TOKENS` | `4000` | Maximum abstract output tokens (reasoning included; sized for mandatory-reasoning models, ticket 1035). After a no-text failure the next try doubles the budget, capped at 16000 (ticket 1036). |
| `abstract.max_chars` | `LYNX_BLOCKS_ABSTRACT_MAX_CHARS` | `1500` | Hard limit of an abstract in characters (same limit as stub texts); the target of 1000 stays in the prompt. Longer answers are shortened once by the model (the too-long abstract alone is sent, target 1000), then cut at a sentence or line boundary with ` [...]` appended (ticket 1036). |
| `abstract.parallel` | `LYNX_BLOCKS_ABSTRACT_PARALLEL` | `2` | Abstract calls at the same time. |
| `search.max_hits` | `LYNX_BLOCKS_SEARCH_MAX_HITS` | `10` | Hits returned by one `SRC` (full-text search over the stored blocks, tickets 1110, 1120); also the cap of the listing mode (`SRC` with time bounds but no query). |
| `search.summary_chars` | `LYNX_BLOCKS_SEARCH_SUMMARY_CHARS` | `300` | Characters of the summary shown per `SRC` hit (abstract, stub/summary text or headline; the match snippet is added). |
| `viewer.enabled` | `LYNX_BLOCKS_VIEWER_ENABLED` | `false` | Start the read-only browser dashboard (ticket 1160) at plugin startup; `/blocks dashboard_on` / `dashboard_off` change only the running process, never the config file. |
| `viewer.port` | `LYNX_BLOCKS_VIEWER_PORT` | `8765` | Dashboard TCP port (1-65535), bound to `127.0.0.1` only; read when the server starts. |
| `ops.max_ops` | — | `50` | Operations accepted per `context_ops` call. |
| `ops.max_ids` | — | `200` | IDs or ranges accepted per field. |
| `ops.target_text` | — | `500` | Recommended stub/focus length in characters. |
| `ops.max_text` | — | `1500` | Hard stub/focus length limit in characters. |
| `ops.list_rows` | — | `100` | Rows of one `LST` (block list) result; more are counted, not shown (ticket 1250). |

`SRC` syntax (ticket 1120): `SRC [s=here|all] [since=<when>] [until=<when>] [<query>]`. `<when>` is an absolute local date `YYYY-MM-DD` (day bounds cover the whole local day), `today`, `yesterday`, or `<n>h` / `<n>d` / `<n>w` (back from now). Fields come first, in any order, each at most once; a word without `=` is the query. An empty query with at least one bound lists the newest blocks in the range (newest first, via `ORDER BY id`, capped by `search.max_hits`, summary-only lines). `since`/`until` filter on the block's creation time (`blocks.created_at`); an abstract hit is filtered, ranked and shown by its leaf's time. A fold carries the fold time, not the age of the lines it folded. Every `SRC` result starts with a `now:` line (and `range:` when bounds were given), so the model sees the current local date and the resolved bounds.

Abstract calls write `usage` rows with `source = 'abstract'` and purpose `lynx_blocks.abstract`.

Measure the block-ID echo rate of a dev Hermes session with `scripts/echo_rate.py --since "YYYY-MM-DD HH:MM:SS"` (ticket 1023).
Watch the context ops of a session live with `scripts/watch_ops.py [--db PATH] [--session ID|latest] [-n 20] [--interval 2] [--once]` (ticket 1034); `--once` prints once and exits.
Each database stores its block files in its own `<db stem>.blocks/` directory next to the file (ticket 1033), so two
databases in one directory no longer share block files. On first open after the upgrade, files of this database's blocks
are copied (never moved) from a legacy shared `blocks/` folder if it exists.

`LYNX_BLOCKS_DB` only selects the database path; it does not relocate the config file. The same keys and defaults are
shown in `hermes_plugin/lynx_blocks/config.example.yaml`.
