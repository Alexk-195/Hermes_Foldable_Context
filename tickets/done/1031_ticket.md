# Ticket 1031: Regression test for echoed IDs after a non-text part (review finding 1)

Sub-ticket of 1030. Finding 1 of `hermes_plugin/lynx_blocks/review_notes_hermes.md`: `_strip_echo_content()`
in `message_blocks.py` used to rewrite only a text part at list index 0, so with content like
`[image_url, text("[B-1Y] answer")]` the echoed ID survived. The current code strips the first and the last
text part regardless of index, so the bug looks fixed, but there is no test for it.

## Tasks
- Add tests in `tests/test_message_blocks.py` for `_strip_echo_content` / `strip_echo` with:
  - `[image_url part, text "[B-1Y] answer"]` -> leading ID removed, image part unchanged;
  - an ID at the end of the last text part after an image part;
  - a plain string; `None`; a list without text parts (returned unchanged).
  Use real typo-safe IDs (create them with `block_id.encode`) as well as invalid ID-shaped tags, as the
  1023 stripping covers both.
- If a test fails, fix `_strip_echo_content`.
- Mark finding 1 in `review_notes_hermes.md` as resolved (one line: "Resolved: fixed in 1023, test in 1031").

## Acceptance Criteria
- [x] New tests pass in both suites
- [x] Review note updated
