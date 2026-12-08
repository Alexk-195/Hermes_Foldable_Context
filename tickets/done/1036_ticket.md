# Ticket 1036: Abstracts too long with Inkling 2 Small; some still exhaust 4000 tokens

Sub-ticket of 1030, found right after 1035 in the live run (DB `~/.local/share/lynx_blocks/run_1030/lynx_blocks.db`,
log `/home/mint/.hermes_dev/logs/agent.log`, lines `lynx_blocks.abstracts` after 21:54):

- 7 abstracts written, but much longer than asked: the prompt (`ABSTRACT_SYSTEM_PROMPT` in `summariser.py`) says
  "at most about 1000 characters"; Inkling wrote 2270-4436 characters, on average 37 % of the source
  (e.g. 8855 -> 4436, 12905 -> 4148). An abstract that long does not save much and makes stubs, cleanup notices and
  DRP results that show it large.
- Block 637 (8630 characters) failed twice with "the model returned no text (budget 4000 tokens ...)": reasoning
  still used the whole budget.

## Tasks
- Length: keep the abstract within a hard limit (setting `abstract.max_chars`, default 1500, the same hard limit as
  stub texts; target 1000 stays in the prompt):
  - make the prompt stricter and state the limit in the user message too, with the block's size;
  - if the answer is longer than the hard limit, do one retry asking to shorten the given abstract to the target
    (send the too-long abstract, not the whole block again); if it is still too long, cut it at a sentence or line
    boundary below the limit and append ` [...]`. Log which path was taken.
- Budget: on a no-text failure, the next try of the same block uses twice the budget (cap 16000), so a block like
  637 gets through on try 2 or 3. Keep `MAX_FAILURES` as is.
- Usage rows for every call, also the shorten retry (source `abstract`).
- Tests with a fake LLM: too long -> shorten retry succeeds; still too long -> cut with ` [...]`; no text -> next try
  with doubled budget.
- Do not rewrite existing abstract blocks (append-only); only new abstracts follow the new rules.

## Acceptance Criteria
- [x] New abstracts are at most `abstract.max_chars` characters
- [x] A block that exhausts the budget gets a larger budget on the next try
- [x] Tests green in both suites; `config.example.yaml` and `CONTRIBUTING.md` document `abstract.max_chars`
