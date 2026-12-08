# Ticket 1060: Paper on the lynx_blocks method (LaTeX, PDF)

Write a description of the method we implemented (tickets 1000-1050) as a scientific paper in LaTeX and build the
PDF. Done by the dev Hermes.

## Output
- Folder `docs/paper/` (new; add `docs/.folder_purpose.md` and `docs/paper/.folder_purpose.md` per CONTRIBUTING.md).
- `docs/paper/lynx_blocks.tex` (single file is fine; figures in TikZ inside the file), built PDF
  `docs/paper/lynx_blocks.pdf` (commit both; add LaTeX build artefacts `*.aux *.log *.out *.toc *.fls
  *.fdb_latexmk *.synctex.gz` to a `.gitignore` in `docs/paper/`).
- Build: `cd docs/paper && latexmk -pdf lynx_blocks.tex` (pdflatex, latexmk, `article`, `booktabs`, `tikz`,
  `listings` are installed; no other packages beyond a standard TeX Live, no network). The build must finish without
  errors and without undefined references; fix overfull boxes that are visible in the PDF.

## Style and language
- English, paper style: title, abstract, numbered sections, related work, figures and tables with captions, a
  bibliography (`thebibliography` is enough), about 8-12 pages two-column or 12-18 one-column (`article`).
- Factual and honest: claims only what the code and the measurements show; limits and open questions get their own
  section. Do not invent numbers: every number must come from a ticket result or the database (cite the ticket).
- Authors: "AlexK" and "with AI agents (Claude, Hermes)"; no e-mail addresses, no personal paths in the text
  (write `~/.local/share/lynx_blocks/` style or generic paths).

## Content (suggested structure)
1. **Introduction**: the problem (long-running agent sessions with a cheap model, context windows, lossy automatic
   compaction); the idea: the model edits its own context with short operations on a persistent, traceable tree of
   knowledge blocks; nothing is ever deleted.
2. **Related work**: how other harnesses compact context (survey in tickets 1001-1003: Hermes Agent, OpenCode,
   Codex, Cline, Crush), summarisation-based compaction in general.
3. **Method**:
   - knowledge blocks and the tree (leaves, fold stubs, summaries, LOD results, abstracts; edge kinds fold, summary,
     context, loaded_from, authorised_by, abstract_of), the frontier versioned per op;
   - the `context_ops` tool and its DSL: `FLD`, `LOD` (also line ranges), `DRP`, `SUM`, one op per line, executed
     immediately, exact rejection messages;
   - typo-safe block IDs (`B-` + Crockford Base32 + Luhn mod 32, from the SQLite rowid, machine-wide);
   - storage: read-only block files, append-only SQLite (triggers), write order, the DB as the only truth;
   - protection rules (system prompt, current and last N user messages, last K tool pairs, tool pairs never split);
   - rendering (`id_style tools_only`, echo stripping) and why (echo-rate measurement of 1023);
   - fill level, cleanup notices, notice steps, emergency folds as summaries (also inside tool loops), abstracts of
     large leaves, budgets for reasoning models.
   - include a TikZ figure of a small tree before and after a FLD and a SUM, and a figure of the request pipeline
     (Hermes request -> select_context -> rendering; context_ops -> tree; notices).
4. **Implementation**: Hermes Agent ContextEngine plugin (`select_context`, `compress`, hooks, `ctx.llm`), the flex
   tier on OpenRouter (1041), settings (1019, 1050).
5. **Evaluation**: the live runs: 1018 (gpt-6-luna; read its result for numbers and findings), the 1030 run on
   Inkling 2 Small (cleanup notice at 85 343 tokens, 8 FLD in one call, 87k -> 64k tokens), cost with Prime Intellect
   flex (prices and the verified generation costs in 1042, input cost of 1032-1034 in 1030), abstract failures and
   fixes (1035, 1036). You may query the run databases read-only
   (`~/.local/share/lynx_blocks/run_1018.db`, `~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`, `report.py`,
   `scripts/watch_ops.py`) for tables or plots (pgfplots is fine if installed; check with `kpsewhich pgfplots.sty`).
6. **Limitations and future work**: no A/B comparison yet (with and without the plugin), cache misses after front
   folds, model quality differences, review forks, DRP of stubs, etc. (see the open notes in the tickets).
7. **Conclusion**.

## Sources to read
`tickets/done/1000_ticket*.md` (idea, decisions, critical review), `tickets/done/1010_ticket.md` (full spec),
the results of 1011-1026, 1030-1036, 1040-1042, 1050, `hermes_plugin/lynx_blocks/` (code, `config.example.yaml`),
`CONTRIBUTING.md`. Read the large files in parts (`scripts/outline.py` helps).

## Rules
Same as 1030: work only in this repo, never touch `/home/mint/hermes_agent`, `~/.hermes`, `/home/mint/hermes_dev`;
do not commit; fill in `tickets/open/1060_ticket_result.md` (what was written, build command and its outcome, page
count, sources of all numbers).

## Acceptance Criteria
- [ ] `docs/paper/lynx_blocks.tex` and `docs/paper/lynx_blocks.pdf` exist; `latexmk -pdf` builds without errors
- [ ] Paper structure as above, with at least two figures and two tables
- [ ] Every number traceable to a ticket or the database; limits stated honestly
