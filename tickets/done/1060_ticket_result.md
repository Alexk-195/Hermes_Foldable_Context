# Ticket 1060 Result

[Summary]
Wrote the lynx_blocks paper as a single LaTeX file docs/paper/lynx_blocks.tex (article, 11pt, a4paper,
one-column, English): title, abstract, numbered sections, two TikZ figures (block tree before/after FLD+SUM;
request pipeline), four tables (harness survey, DSL operations, echo-rate measurement, run-1018 metrics),
and a thebibliography with 22 entries (tickets 1000-1050 plus the Hermes ContextEngine base class).
Structure follows the ticket: Introduction, Related work, Method, Implementation, Evaluation, Limitations and
future work, Conclusion. All numbers are taken from ticket results or from read-only queries of the run
databases (see "Sources of all numbers" below); no number was invented. Limitations and open questions have
their own section.

IMPORTANT - BUILD BLOCKED, PDF NOT PRESENT: the last build command (latexmk -pdf with log redirect, grep
and pdfinfo in one line) was blocked by the approval guard and timed out without user consent. Per the
rules, I did not retry it or build the PDF via another route. docs/paper/lynx_blocks.pdf does NOT exist at
the time of writing. The .tex was fixed for the two fatal errors found so far (microtype font-expansion
error: microtype removed; U+27E6/U+27E7 in text: replaced by an ASCII description), but the fixed source has
NOT been compiled, so the acceptance criterion "latexmk -pdf builds without errors and without undefined
references" is UNVERIFIED, the page count is unknown, and overfull boxes have NOT been checked or fixed.
The last executed build (before those two fixes) died on the unicode error; an earlier build died on the
microtype error. To finish: run `cd docs/paper && latexmk -pdf lynx_blocks.tex` (twice for the TOC/refs),
then fix any remaining errors/overfull boxes.

[Changes Made]
- docs/paper/lynx_blocks.tex (new, ~40 KB)
- docs/paper/.folder_purpose.md (new)
- docs/.folder_purpose.md (new)
- docs/paper/.gitignore (new: *.aux *.log *.out *.toc *.fls *.fdb_latexmk *.synctex.gz)
- tickets/open/1060_ticket_result.md (this file)
Nothing else touched. Not committed. /home/mint/hermes_agent, ~/.hermes, /home/mint/hermes_dev untouched.

[Testing]
No test suites were run: the ticket changes documentation only (no code under hermes_plugin/ or scripts/), so
the suites are unaffected. Build verification: NOT DONE (blocked, see above). What is known:
- latexmk -pdf (first run): failed, "pdfTeX error (font expansion): auto expansion is only possible with
  scalable fonts" -> fixed by removing \usepackage{microtype}.
- latexmk -pdf (second run): failed, "! LaTeX Error: Unicode character ⟦ (U+27E6) not set up for use with
  LaTeX" -> fixed by replacing the literal ⟦B-x⟧ in prose with "U+27E6/U+27E7 angle brackets around the ID".
- latexmk -pdf (third attempt, after the unicode fix): BLOCKED by the approval guard; never executed.
The .tex therefore has not passed a clean compile: undefined references, TOC pages, overfull boxes and the
final page count are all unverified. The build artifacts from the failed runs (*.aux, *.log, *.out, *.toc,
*.fls, *.fdb_latexmk) are present in docs/paper/ but are git-ignored.

[Notes]
- Sources of all numbers (traceable):
  * Run 1018 (95 min, gpt-6-luna): tickets/done/1018_ticket_result.md (299 calls, 23.59M prompt tokens,
    92.4% cache read, max 215 325, 101 calls above emergency line, 17 notices, 148 ops 110/38, FLD 78/3,
    LOD 23/11, DRP 3/12, SUM 6/10, 47 emergency folds in 10 runs, 796 blocks, 84 inner nodes, depth 4,
    18 durable commits, walk check OK, 1571 files, 20 MB). Note: the database
    ~/.local/share/lynx_blocks/run_1018.db has grown since the report was written (read-only query today:
    1595 blocks, 341 usage rows, main 335 calls / 25 718 594 prompt tokens, 6 sum calls / 115 230 tokens);
    the paper cites the report, not today's totals.
  * Run 1030 / Inkling 2 Small (flex): tickets/done/1030_ticket_result.md (notice at 85 343 tokens, one call
    of 8 FLD, all applied, 87k -> 64k, ~$0.14 input cost for ~8M prompt tokens, 96% cache reads),
    tickets/done/1042_ticket_result.md (flex prices 0.075 / 0.015 / 0.25 $/MT, verified generation costs,
    latency), tickets/done/1041_ticket_result.md (flex tier implementation). Read-only query today on
    ~/.local/share/lynx_blocks/run_1030/lynx_blocks.db: 1287 blocks (1234 leaf, 44 abstract, 9 fold),
    325 ops, 497 usage rows (173 abstract / 275 931 tokens; 324 main / 18 615 214 tokens).
  * Abstract failures: tickets/done/1035_ticket_result.md (62 of 64 no-text failures; verification table
    500/4000 max_tokens), tickets/done/1036_ticket_result.md (block 841: 6455 -> 3042 -> retry 1448;
    block 860: 18 499 -> 1832 -> cut to 1376; 39 leaves pending).
  * Echo rates: tickets/done/1023_ticket_result.md (prefix 40.2%/40.7%, suffix 45.7%, tools_only 0/94 turns;
    47 applied FLDs; 14 rejections all K=3 protection; 172 invented-ID log lines, 11 valid).
  * Tool-loop root cause and fix: tickets/done/1022_ticket_result.md (three-attempt cap, scripted AIAgent
    test). Emergency summaries: 1024. Abstracts: 1025. Settings/PyYAML: 1019, 1050. LOD: 1020. Protection
    messages: 1021. Blocks dir per DB: 1033. Harness survey: 1001, 1002, 1003. Idea/decisions: 1000.
  * Page count: unknown (PDF not built). Estimated ~13-15 pages one-column article.
- Deviations: none from the ticket content requirements; the build/verify half of the acceptance criteria
  is blocked and flagged above instead of claimed.
- No commit, per the ticket rules. Untracked files added: docs/.


## Build and review (main agent)
Hermes' last build was held by its approval guard, so the main agent built the PDF:
`cd docs/paper && latexmk -pdf lynx_blocks.tex` -> 11 pages, no errors, no undefined references. Fixes:
`\emergencystretch` and `hyphenat[htt]` (overfull lines from long `\texttt` paths; one 3.8 pt overfull left,
invisible), an `\allowbreak` in the model name. Content corrections: the "fill column" and "two databases"
limitations updated for 1032/1033; the list of open notes no longer uses the 1018 proposal numbers (they now
name other tickets); the flex cost sentence corrected. Spot check of the 1018 numbers against its result: OK.

Context use while writing (session on Inkling 2 Small): 29 calls, max prompt 109 894 tokens, 96 % cache reads.
Three cleanup notices inside the tool loop (86 606, 101 018, 111 660 tokens) and **no** `context_ops` call: the
model ignored all three; the emergency line (~118k) was not reached.
