# Ticket 1018 Result

The plugin was run for about 1 h 35 min (15:19 to 16:54) in a real dev Hermes session (tmux `hermes`, model `openai/gpt-6-luna`, reasoning effort `medium`, checked with `/reasoning` at 16:21, 16:47, 16:52): research and file reading, recall questions, two explicit DRP requests, small repo tasks and then three tickets implemented by Hermes itself (1019, 1021, 1026). The session produced 299 provider calls in the main session (plus 36 in 11 background review forks), 17 cleanup notices, 148 non-registration ops, 6 real SUM calls, 47 emergency folds and a tree of 796 blocks with 84 inner nodes, depth 4. `report.py` prints the report and the tree and every stub walks down to original leaves with files (walk check OK). The run found one big problem (the context is not controlled inside a long tool loop: it grew to 215k tokens, 3x the emergency line, with no fold and no new notice), several smaller ones, and gave concrete evidence for tickets 1020, 1021, 1022-1026.

## Changes Made
- `hermes_plugin/lynx_blocks/report.py` (new; `python report.py [--db P] [--session ID|latest|biggest] [--list] [--no-tree] [--leaf-width N]`; read-only access, sections: sessions, fill level + cache + first changed block per call with notices marked, ops per cleanup, tree size/depth, walk check, the tree) and `tests/test_report.py` (2 tests, temp store). `biggest` was added because `latest` picks a small background review fork (see Problems). Reserved numbers of rejected ops (state `unused`, no file) are reported separately; they are not tree nodes.
- Engine code was not changed by me. Hermes changed the repository (below), uncommitted, reviewed by me.
- `CONTRIBUTING.md`: resume command (`... python hermes -c`) next to the start command.
- Not part of the repository: run database `/home/mint/.local/share/lynx_blocks/run_1018.db` (+ `blocks/`, 1 571 files, 20 MB), `/home/mint/.local/share/lynx_blocks/` also holds the 1017 test blocks.

## Run setup
- Dev Hermes in tmux `hermes`, started with the documented command plus `LYNX_BLOCKS_DB=/home/mint/.local/share/lynx_blocks/run_1018.db LYNX_BLOCKS_CLEANUP_FRACTION=0.035 LYNX_BLOCKS_EMERGENCY_FRACTION=0.07 LYNX_BLOCKS_EMERGENCY_TARGET=0.045` (window 1.05 M tokens: cleanup line 36 750, emergency line 73 500, target 47 250; system prompt + tools about 14.9k tokens). Protection N=2, K=3 (defaults). Config `context.engine: lynx_blocks`, `plugins.enabled` with `lynx_blocks`.
- Restarts (always: `/exit`, kill only the dev gateway after checking `HERMES_HOME=/home/mint/.hermes_dev` in `/proc/<pid>/environ`, start again with `-c`; the same session `local-ebafd063...` and the same database continued, verified by ops and usage rows of that session; reasoning effort checked `medium` after each start):
  | time | last op before | new code live from op | brings in |
  |---|---|---|---|
  | 15:41 | 262 | 263 | stub/focus limit (`target_text` 500, `max_text` 1500, c962b49) |
  | 16:21 | 426 | 427 | ticket 1019 by Hermes (settings.py, config file) after both suites passed |
  | 16:47 | 490 | 491 | ticket 1021 (protection messages), live use seen in op 508 |
  | 16:53 | 531 | 532 | ticket 1026 (DRP always allowed, `u=` optional); checked live: ops 535-544 |
- Tasks given to Hermes, in order: read and explain 5 files; read tree_store/tree_ops/engine; research the builtin ContextCompressor with the lynx_index MCP tools (21 tool calls in one turn); recall questions; DRP request with `u=`; ContextEngine research (14 tool calls); repo review of `message_blocks.py` -> `review_notes_hermes.md`; README update; extra tests for `block_id` and `summariser`; docstrings in `notices.py`; ticket 1019 (27 min, 22 files), ticket 1021 (23 min), ticket 1026 (3.5 min). Ticket 1020 was not given to Hermes (decision of the user: only simple tickets go to the dev Hermes).

## Cost facts
- Main session: 299 provider calls, 23.59 M prompt tokens, cache read 21.79 M (92.4 %), cache write 1.80 M. Maximum prompt 215 325 tokens. 101 of the 299 calls were above the emergency line (73.5k).
- 6 SUM calls (input tokens 16 156, 16 232, 1 831, 43 746, 20 381, 16 884+; one of 43 746 input tokens).
- Background review forks of Hermes: 11 sessions, 36 calls, 2.13 M prompt tokens, 1.29 M read, 0.84 M written (first request of a fork writes the whole prompt to cache: 49.8k tokens in one case).
- Output tokens are not in the plugin database. Time: about 95 minutes wall clock.
- Performance of the plugin itself: 1 571 block files, database 20 MB with all runs; `report.py` on 820 blocks / 299 calls runs in 0.14 s; no slowdown noticed in the TUI; the first registration of a resumed history is quick. Compaction commits: 18.

## Testing
- `report.py` test: `tests/test_report.py` 2 passed. Pure suite after Hermes' three tickets: 216 passed, 5 skipped; Hermes-importing suite: 264 passed (run by me after each ticket, not only by Hermes). Hermes worktree stays clean.

## Report output (trimmed; full output: `python hermes_plugin/lynx_blocks/report.py --db /home/mint/.local/share/lynx_blocks/run_1018.db --session biggest`, 1 250 lines)
```
lynx_blocks report, database /home/mint/.local/share/lynx_blocks/run_1018.db
session local-ebafd063a83fe7b517196aa1058845df3b7196f39b940650d4a92afa9780e132   (299 calls, 6 SUM calls)

== Fill level, cache and first changed block per API call (only notices, predicted cache breaks and the first and last calls) ==
== Fill level, cache and first changed block per API call (299 calls, 6 SUM calls) ==
call     time   prompt  fill% cache_rd cache_wr   hit%    op  first changed block
   1 15:19:49    14971    1.4        0    14968    0.0     1  (first request)
   2 15:19:52    15421    1.5    14968      450   97.1     2  none (append only, 2 new)
   3 15:21:40    15646    1.5        0    15643    0.0     4  none (append only, 2 new)
   4 15:21:41    17291    1.6    15643     1645   90.5     5  none (append only, 2 new)
   5 15:21:42    17451    1.7    17288      160   99.1     6  none (append only, 2 new)
   6 15:21:46    20797    2.0    17448     3346   83.9     7  none (append only, 2 new)
   7 15:21:50    25256    2.4    20794     4459   82.3     8  none (append only, 2 new)
   8 15:22:10    25600    2.4    25253      344   98.6    10  none (append only, 2 new)
   9 15:22:12    34654    3.3    25597     9054   73.9    11  none (append only, 2 new)
     15:22:12  -- cleanup NOTICE (tool_loop): fill 40214 tokens, line 36750
  10 15:22:18    41442    3.9    34651     6788   83.6    12  none (append only, 2 new)
     15:22:18  -- re-armed (fill below the line again)
  11 15:22:20    32234    3.1    14869    17362   46.1    20  position 1 B-SD (~360 chars of 90511 kept)
     15:22:20  -- cleanup NOTICE (tool_loop): fill 38274 tokens, line 36750
  13 15:22:30    38879    3.7    14869    24007   38.2    24  position 1 B-Z1 (~360 chars of 85096 kept)
  38 15:24:38    42019    4.0    14869    27147   35.4    60  position 4 B-3E1 (~1216 chars of 192038 kept)
  46 15:26:25    54416    5.2    14869    39544   27.3    99  position 1 B-5P (~360 chars of 113715 kept)
  49 15:26:42    50471    4.8    14869    35599   29.5   109  position 47 B-5EZ (~89886 chars of 114650 kept)
  58 15:27:57    33972    3.2    14869    19100   43.8   125  position 0 B-888 (~0 chars of 174615 kept)
     15:27:57  -- re-armed (fill below the line again)
     15:28:11  -- cleanup NOTICE (tool_loop): fill 46969 tokens, line 36750
     15:28:40  -- re-armed (fill below the line again)
  69 15:28:47    34530    3.3    14869    19658   43.1   153  position 20 B-96B (~9533 chars of 122934 kept)
     15:29:37  -- cleanup NOTICE (tool_loop): fill 37955 tokens, line 36750
     15:29:40  -- re-armed (fill below the line again)
  72 15:29:42    32720    3.1    14869    17848   45.4   160  position 29 B-ADW (~39957 chars of 84069 kept)
     15:30:01  -- cleanup NOTICE (tool_loop): fill 41388 tokens, line 36750
  81 15:30:09    39412    3.8    14869    24540   37.7   171  position 27 B-B0N (~26321 chars of 87875 kept)
 102 15:33:19    32523    3.1    14869    17651   45.7   199  position 18 B-EN7 (~5246 chars of 150048 kept)
     15:33:19  -- re-armed (fill below the line again)
     15:33:44  -- cleanup NOTICE (tool_loop): fill 37420 tokens, line 36750
     15:34:06  -- re-armed (fill below the line again)
     15:34:06  -- cleanup NOTICE (tool_loop): fill 39309 tokens, line 36750
     15:34:09  -- re-armed (fill below the line again)
 109 15:34:13    27684    2.6    14869    12812   53.7   217  position 28 B-G56 (~13538 chars of 63262 kept)
     15:34:25  -- cleanup NOTICE (tool_loop): fill 44047 tokens, line 36750
 130 15:40:53    34327    3.3        0    34324    0.0   268  position 33 B-NK4 (~13658 chars of 142130 kept)
     15:40:53  -- re-armed (fill below the line again)
     15:40:53  -- cleanup NOTICE (tool_loop): fill 37526 tokens, line 36750
     15:41:10  -- re-armed (fill below the line again)
 132 15:41:29    25972    2.5    14886    11083   57.3   274  position 42 B-NWJ (~16081 chars of 53312 kept)
     15:42:03  -- cleanup NOTICE (tool_loop): fill 41201 tokens, line 36750
     15:43:59  -- re-armed (fill below the line again)
 141 15:44:28    30166    2.9    25969     4194   86.1   288  position 51 B-PH7 (~34184 chars of 97011 kept)
 150 15:47:44    38380    3.7    14886    23491   38.8   303  position 19 B-Q5Z (~5484 chars of 50037 kept)
     15:47:44  -- cleanup NOTICE (tool_loop): fill 38949 tokens, line 36750
     15:47:57  -- re-armed (fill below the line again)
 152 15:48:16    34045    3.2    14886    19156   43.7   308  position 47 B-QAN (~15526 chars of 50339 kept)
     15:48:32  -- cleanup NOTICE (tool_loop): fill 37649 tokens, line 36750
 155 15:49:17    32871    3.1    14886    17982   45.3   314  position 51 B-QJ4 (~18376 chars of 44004 kept)
     15:49:17  -- re-armed (fill below the line again)
     15:50:25  -- cleanup NOTICE (tool_loop): fill 37386 tokens, line 36750
     15:50:46  -- re-armed (fill below the line again)
 160 15:51:01    32900    3.1    14886    18011   45.2   324  position 67 B-R08 (~22740 chars of 53876 kept)
 163 15:52:14    30160    2.9    14886    15271   49.4   333  position 74 B-TF8 (~24486 chars of 40994 kept)
     15:52:55  -- cleanup NOTICE (tool_loop): fill 37551 tokens, line 36750
 167 15:53:42    44448    4.2    14886    29559   33.5   340  position 74 B-V05 (~24486 chars of 73584 kept)
 168 15:54:06    70260    6.7    14886    55371   21.2   354  position 7 B-VQP (~2027 chars of 73998 kept)
 169 15:54:34    74345    7.1    14886    59456   20.0   357  position 25 B-W4W (~9621 chars of 184824 kept)
 170 15:55:11    77017    7.3    14886    62128   19.3   360  position 25 B-WBE (~9621 chars of 195700 kept)
 224 16:18:38   172131   16.4    14886   157242    8.6   419  position 26 B-ZZ2 (~9771 chars of 510713 kept)
 226 16:22:32    18337    1.7    14886     3448   81.2   432  position 25 B-150S (~9621 chars of 364657 kept)
     16:22:32  -- re-armed (fill below the line again)
     16:22:56  -- cleanup NOTICE (tool_loop): fill 46899 tokens, line 36750
 252 16:34:28   111474   10.6    14886    96585   13.4   461  position 29 B-17FS (~24281 chars of 337189 kept)
 276 16:47:41    18795    1.8        0    18792    0.0   497  position 27 B-1DR0 (~11231 chars of 325381 kept)
     16:47:41  -- re-armed (fill below the line again)
     16:47:48  -- cleanup NOTICE (tool_loop): fill 42332 tokens, line 36750
 282 16:48:28    32777    3.1    14914    17860   45.5   504  position 29 B-1EK9 (~12487 chars of 179804 kept)
     16:48:28  -- re-armed (fill below the line again)
     16:48:30  -- cleanup NOTICE (tool_loop): fill 39423 tokens, line 36750
 291 16:49:17    41140    3.9    33759     7378   82.1   518  position 39 B-1F8Z (~51399 chars of 121494 kept)
 303 16:53:54    53824    5.1    14910    38911   27.7   539  position 35 B-1EM7 (~43628 chars of 93158 kept)
 305 16:53:59    55945    5.3    55512      430   99.2   545  none (append only, 2 new)
total prompt tokens 23590236, cache read 21786394 (92.4%), cache write 1802945
SUM calls: 16156 input tokens (60260 chars), 16232 input tokens (60962 chars), 1831 input tokens (8018 chars), 43746 input tokens (155838 chars), 20381 input tokens (72491 chars), 16884 input tokens (57869 chars)
notices given: 17, durable commits: 18

total prompt tokens 23590236, cache read 21786394 (92.4%), cache write 1802945
notices given: 17, durable commits: 18

== Ops per cleanup (148 ops: 110 applied, 38 rejected), groups and the rejected ops (trimmed) ==
-- after notice 1 at 15:22:12 (fill 40214, line 36750): 6 applied, 0 rejected
-- after notice 2 at 15:22:20 (fill 38274, line 36750): 19 applied, 13 rejected
-- after notice 3 at 15:28:11 (fill 46969, line 36750): 1 applied, 4 rejected
-- after notice 4 at 15:29:37 (fill 37955, line 36750): 1 applied, 0 rejected
-- after notice 5 at 15:30:01 (fill 41388, line 36750): 1 applied, 0 rejected
-- after notice 7 at 15:34:06 (fill 39309, line 36750): 8 applied, 0 rejected
-- after notice 8 at 15:34:25 (fill 44047, line 36750): 5 applied, 8 rejected
-- after notice 9 at 15:40:53 (fill 37526, line 36750): 3 applied, 0 rejected
-- after notice 10 at 15:42:03 (fill 41201, line 36750): 3 applied, 4 rejected
-- after notice 11 at 15:47:44 (fill 38949, line 36750): 2 applied, 0 rejected
-- after notice 12 at 15:48:32 (fill 37649, line 36750): 2 applied, 0 rejected
-- after notice 13 at 15:50:25 (fill 37386, line 36750): 6 applied, 1 rejected
-- after notice 14 at 15:52:55 (fill 37551, line 36750): 2 applied, 3 rejected
-- after notice 15 at 16:22:56 (fill 46899, line 36750): 1 applied, 1 rejected
-- after notice 17 at 16:48:30 (fill 39423, line 36750): 3 applied, 4 rejected
-- emergency ladder (compress): 47 applied, 0 rejected
(plus 369 REG rows: the engine registering new messages, not cleanup ops)
  ...
  op 65   LOD rejected main_llm           LOD B-Z1,B-3E1 fill 89686->89686  reason: too large to load: 85433 characters (0 already loaded in this call) exceed the per-call limit 20000; sizes: B-SD 160, B-TB 100, B-QH 136, B-RF 162, B-PK 160, B-NN 158, B-GZ 105, B-HX 32723, B-JV 10...
  op 68   LOD rejected main_llm           LOD B-3E1 fill 90253->90253  reason: too large to load: 84545 characters (0 already loaded in this call) exceed the per-call limit 20000; sizes: B-GZ 105, B-HX 32723, B-JV 103, B-KS 23766, B-MQ 853, B-V9 407, B-W7 101, B-X5 25507, B-Y...
  op 76   LOD rejected main_llm           LOD B-NN fill 90891->90891  reason: too large to load: 14117 characters (18980 already loaded in this call) exceed the per-call limit 20000; sizes: B-C8 105, B-D6 14010; ask for fewer blocks
  op 79   LOD rejected main_llm           LOD B-MQ fill 90891->90891  reason: too large to load: 853 characters (19188 already loaded in this call) exceed the per-call limit 20000; sizes: B-MQ 853; ask for fewer blocks
  op 82   LOD rejected main_llm           LOD B-Y3 fill 90891->90891  reason: too large to load: 390 characters (19696 already loaded in this call) exceed the per-call limit 20000; sizes: B-Y3 390; ask for fewer blocks
  op 84   LOD rejected main_llm           LOD B-1V8 fill 90891->90891  reason: too large to load: 342 characters (19924 already loaded in this call) exceed the per-call limit 20000; sizes: B-1V8 342; ask for fewer blocks
  op 95   DRP rejected main_llm           DRP B-7J u=B-5NG fill 114403->114403  reason: B-7J: not in the current context (folded into B-QH)
  op 96   DRP rejected main_llm           DRP B-E4 u=B-5NG fill 114403->114403  reason: B-E4: not in the current context (folded into B-TB)
  op 98   DRP rejected main_llm           DRP B-6M u=B-5NG fill 114068->114068  reason: B-6M: not in the current context (folded into B-QH)
  op 101  DRP rejected main_llm           DRP B-QH u=B-5NG fill 114571->114571  reason: B-QH: not in the current context (folded into B-Z1)
  op 102  DRP rejected main_llm           DRP B-TB u=B-5NG fill 114571->114571  reason: B-TB: not in the current context (folded into B-Z1)
  op 105  DRP rejected main_llm           DRP B-5D1 u=B-5NG fill 114965->114965  reason: B-5D1: tool call and result must be handled together, B-4YZ missing in DRP
  op 127  LOD rejected main_llm           LOD B-8C0 fill 68982->68982  reason: too large to load: 28523 characters (0 already loaded in this call) exceed the per-call limit 20000; sizes: B-7R8 65, B-7S6 6584, B-7T4 194, B-7V2 4110, B-7W0 132, B-7XY 3877, B-7YW 155, B-7ZT 1339...
  op 140  ERR rejected main_llm           SUM r=B-83J,B-85E,B-87A,B-8T3 guide fully read context-engine-plugi... fill 120909->120909  reason: line 1: focus has 896 characters, limit 500; shorten it

== Knowledge tree ==
blocks 796 (fold 78, leaf 689, loaded 23, summary 6); 24 reserved numbers of rejected ops are not blocks
states: dropped 5, folded 644, summarized 45, visible 102
block files: 796, 2114687 bytes in total
inner nodes 84, roots 17, max depth 4, widest node 50 children, largest subtree 159 leaves
walk check: 84 inner nodes, every one reaches original leaves with files: OK


== Tree (first part; the full tree has 17 roots) ==
== Tree (inner nodes with children down to the leaves; [state] if not visible) ==
B-Z1 FLD 311c, 12 leaves [dropped]: Previously read project files: README describes the conte...
  B-SD FLD 133c, 2 leaves [folded]: README.md read output: project explores modifying agent c...
    B-2W leaf assistant 64c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/READ...
    B-3T leaf tool 620c [folded]: {"content": "1|# Lynx agent: new context generation for a...
  B-TB FLD 73c, 2 leaves [folded]: prior summaries: concise summaries of README, CONTRIBUTIN...
    B-4R leaf assistant 281c [folded]: README.md describes Lynx as an exploration of continuousl...
    B-E4 leaf assistant 975c [folded]: CONTRIBUTING.md sets conventions for adding folders, sour...
  B-QH FLD 109c, 2 leaves [folded]: CONTRIBUTING.md read output: contribution conventions, de...
    B-6M leaf assistant 70c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/CONT...
    B-7J leaf tool 5528c [folded]: {"content": "1|# Guide for contributing to the project. R...
  B-RF FLD 135c, 2 leaves [folded]: MEMORIES.md read output: says durable cross-cutting notes...
    B-8G leaf assistant 66c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/MEMO...
    B-9E leaf tool 360c [folded]: {"content": "1|# Project Memory - Important Cross-Cutting...
  B-PK FLD 133c, 2 leaves [folded]: block_id.py read output: block ID codec encodes/decodes C...
    B-AC leaf assistant 92c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/herm...
    B-BA leaf tool 10804c [folded]: {"content": "1|# @file_purpose Block ID codec: B- prefix,...
  B-NN FLD 131c, 2 leaves [folded]: ops_parser.py read output: parser defines FLD, LOD, DRP, ...
    B-C8 leaf assistant 94c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/herm...
    B-D6 leaf tool 13999c [folded]: {"content": "1|# @file_purpose Parser and syntax validati...
B-3E1 FLD 316c, 11 leaves: emergency compaction of 11 blocks (assistant 6, tool 5). ...
  B-GZ leaf assistant 94c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/herm...
  B-HX leaf tool 32712c [folded]: {"content": "1|# @file_purpose Knowledge tree storage: ma...
  B-JV leaf assistant 92c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/herm...
  B-KS leaf tool 23755c [folded]: {"content": "1|# @file_purpose Semantics of the context_o...
  B-MQ leaf assistant 842c [folded]: [tool call context_ops] {"ops":"FLD B-C8,B-D6 ops_parser....
  B-V9 leaf tool 396c [folded]: context_ops: 6 applied, 0 rejected line 1 FLD applied (ne...
  B-W7 leaf assistant 90c [folded]: [tool call read_file] {"path":"/home/mint/lynx_agent/herm...
  B-X5 leaf tool 25496c [folded]: {"content": "1|# @file_purpose LynxBlocksEngine: Hermes C...
  B-Y3 leaf assistant 379c [folded]: [tool call context_ops] {"ops":"FLD B-RF,B-SD,B-PK,B-NN,B...
  B-10Z leaf tool 216c [folded]: context_ops: 1 applied, 0 rejected line 1 FLD applied (ne...
  B-1V8 leaf assistant 330c [folded]: tree_store.py defines nine tables: blocks, block_files, b...
B-3FZ FLD 309c, 3 leaves: emergency compaction of 3 blocks (assistant 2, tool 1). S...
  B-1X4 leaf assistant 57c [folded]: [tool call context_ops] {"ops":"LOD B-AC,B-BA,B-8G,B-9E"}
  B-1Z0 leaf tool 11573c [folded]: context_ops: 1 applied, 0 rejected line 1 LOD applied fil...
  B-20Y leaf assistant 718c [folded]: The Luhn mod 32 check character uses the payload symbols’...
B-888 FLD 148c, 1 leaves: emergency compaction of 1 blocks (user 1). Start: user: I...
  B-1Y leaf user 360c [folded]: I am studying the lynx_agent project in /home/mint/lynx_a...
B-8A4 FLD 280c, 9 leaves: emergency compaction of 9 blocks (assistant 5, tool 4). S...
  B-4RB leaf assistant 48c [folded]: [tool call context_ops] {"ops":"LOD B-Z1,B-3E1"}
  B-4T7 leaf tool 508c [folded]: context_ops: 0 applied, 1 rejected line 1 LOD rejected: t...
  B-4V5 leaf assistant 43c [folded]: [tool call context_ops] {"ops":"LOD B-3E1"}
  B-4X1 leaf tool 448c [folded]: context_ops: 0 applied, 1 rejected line 1 LOD rejected: t...
  B-5EZ leaf assistant 42c [folded]: [tool call context_ops] {"ops":"LOD B-MQ"}
  B-5GT leaf tool 1055c [folded]: context_ops: 1 applied, 0 rejected line 1 LOD applied fil...
  B-5HR leaf assistant 43c [folded]: [tool call context_ops] {"ops":"LOD B-1V8"}
  B-5KM leaf tool 544c [folded]: context_ops: 1 applied, 0 rejected line 1 LOD applied fil...
  B-5MJ leaf assistant 382c [folded]: The tool-result deduplication was fact 3: `_prune_old_too...
B-8B2 FLD 315c, 9 leaves: emergency compaction of 9 blocks (assistant 5, tool 4). S...
  B-5PE leaf assistant 104c [folded]: [tool call context_ops] {"ops":"DRP B-7J u=B-5NG\nDRP B-E...
  B-5QC leaf tool 419c [folded]: context_ops: 1 applied, 3 rejected line 1 DRP rejected: B...
  B-5RA leaf assistant 68c [folded]: [tool call context_ops] {"ops":"DRP B-QH u=B-5NG\nDRP B-T...
  B-5S8 leaf tool 327c [folded]: context_ops: 0 applied, 2 rejected line 1 DRP rejected: B...
  B-5T6 leaf assistant 51c [folded]: [tool call context_ops] {"ops":"DRP B-5D1 u=B-5NG"}
  B-5V4 leaf tool 277c [folded]: context_ops: 0 applied, 1 rejected line 1 DRP rejected: B...
  B-5W2 leaf assistant 57c [folded]: [tool call context_ops] {"ops":"DRP B-4YZ,B-5D1 u=B-5NG"}
  B-5X0 leaf tool 199c [folded]: context_ops: 1 applied, 0 rejected line 1 DRP applied fil...
  B-7PC leaf assistant 349c [folded]: Dropped `B-Z1`, which contained the folded `CONTRIBUTING....
B-ER1 FLD 311c, 47 leaves: emergency compaction of 47 blocks (assistant 24, tool 23)...
  B-AA2 leaf assistant 56c [folded]: [tool call skill_view] {"name":"requesting-code-review"}
```
Reading the report: the predicted first changed block matches the observed cache read in every checked case (call 11: position 1, cache read fell to 14 869 = system prompt; call 303: position 35, read 14 910, write 38 911). 30 of the calls had a predicted break; folds at the front of the context (positions 0-4) cost 17-40k tokens of cache write each; ladder folds near the end of the context are cheap. The fill column is the real prompt size; the first request after a restart is a full cache miss (call 301: read 0, write 53 667).

## Notes

### How the notices went
- 17 notices, all `tool_loop` (none at turn start). 15 of 17 were followed by `context_ops` ops of the model within the same turn (notice 6 and 16 had no ops; the fill came down anyway after 6, after 16 the emergency ladder). Typical reaction: 1-8 FLD ops, one per read result, with a good one-line stub ("ops_parser.py read output: parser defines FLD, LOD, DRP, ..."). Rounds with rejected ops are mostly LOD attempts (notice 2: 19 applied, 13 rejected; notice 8: 5/8; notice 17: 3/4).
- A notice fires once per crossing and is re-armed only when the fill goes below the line. After a round the fill mostly stays slightly above the line (system prompt 15k + protected tail), so the next notice comes only after a re-arm; in long tool loops no further notice was ever given (see Problem 1).
- The model reacts correctly to the notice text and mostly picks the largest tool pairs; it also folded pairs that were in the protected tail (op 339 and others, rejected).

### Ops statistics (real session, no REG)
| code | applied | rejected |
|---|---|---|
| FLD | 78 (47 emergency ladder, 31 model) | 3 |
| LOD | 23 | 11 |
| DRP | 3 | 12 |
| SUM | 6 | 10 |
| ERR (parse) | - | 2 |
Rejection reasons: LOD too large (10; per-call limit 20 000, ops 65, 68, 76, 79, 82, 84, 127, 232-234, 294); DRP/SUM not in the current context or tool pair incomplete (ops 95-108, 253-256, 149); protected (ops 146, 221, 339 ...); SUM focus longer than 500 (ops 140, 143, before the limit change).

### Emergency folds
47 `emergency_compress` folds in 10 ladder runs (ops 55-60, 121-125, 195-199, 264-267, 492-496, 504, 529-531 ...). Each run takes 100-150k down to about 40-50k tokens. The generated stubs are listings (`emergency compaction of 11 blocks (assistant 6, tool 5). Start: ...`), the model must LOD to learn anything, and a big stub cannot be loaded (see LOD). Op 121 / block B-888 folded a real user message (the first task description of the session).

### LOD
- Op 294 `LOD B-ADW` rejected (25 906 characters, per-call limit 20 000, `ask for fewer blocks` although B-8T3 is one block of 25 802 characters): dead end, confirmed by ops 65/68 (a stub with 85k subtree) and 127, 232-234. The model then loaded blocks one by one (ops 71-90). Ticket 1020.
- LOD of a stub loads its whole subtree and counts it fully; LOD results do not raise the fill column (`fill 86099->86099`), the content comes in the tool result row of that call.
- Recall after folds and restart was correct (answers quoted the earlier two-sentence summaries, fact lists 5-8 of the ContextCompressor research, the review findings) using LOD and also Hermes' own `session_search`.

### DRP
- Ops 95-108 (`u=B-5NG`): applied `DRP B-Z1` and the pair `B-4YZ,B-5D1`; 6 rejected. B-Z1 was a stub of 12 leaves that held the other files' facts too: collateral drop (the model told the user, but the user had asked for CONTRIBUTING.md only). Second request (ops 253-256): stubs were inside B-EQ3; the model asked the user (Hermes clarify) instead of dropping the aggregate.
- With 1026 (live from op 532): ops 535 (rejected, pair incomplete), 538 `DRP B-1EHD,B-1EJB` without `u=` applied, 541 `LOD B-1EJB` applied and returned the content, 544 `DRP B-1HJ8` (current user message) rejected with the new text.

### Protection rejections
Op 339 `FLD B-TKZ,B-TMX` -> `protected, cannot be changed: B-TKZ, B-TMX` (old text, no rule, no way out; ticket 1021). With 1021 live (op 508): `B-1EQ1, B-1ERZ, B-1ESX, B-1ETV: protected as one of the last 3 tool pairs of the running turn; fold them after more tool calls or in a later turn`; the model then waited and the next SUM (op 517) was applied.

### SUM
6 applied, 10 rejected (long focus x2 old limit, protected, pair incomplete, covered ranges already summarized: "not in the current context (summarized into B-96B)", op 299). Real SUM calls cost 1.8k to 43.7k input tokens, 8k to 156k characters (the 43k one summarised a whole research phase).

### Echoed IDs, empty replies
Between tool calls the model writes just `[B-xxx]` as its text (e.g. `[B-P3G]`, `[B-PDJ]`, `[B-X7S]`); Hermes logs `Discarding bare tool-call marker from assistant content: [B-X7S]` (agent.log, 16:01-16:02, every call). The tool description tells the model not to do this; it does it on nearly every tool call in coding turns. `strip_echo` keeps the stored text clean, the TUI shows the IDs.

### Hermes work on the repository (all uncommitted)
- **Review + README + tests + docstrings (before 1019):** `hermes_plugin/lynx_blocks/review_notes_hermes.md` (2 findings: `_strip_echo_content` leaves a leading ID in later text after a non-text part, lines ~101-115, reproduced by Hermes; and a conditional row-alignment risk ~265-275); README rewritten to the current concept (good, short); `tests/test_block_id_extra.py`, `tests/test_summariser_extra.py` (4 tests, pass); docstrings in `notices.py` (no logic change, 22 tests pass). Task took 11 min because of a reload loop (Problem 4). Quality: usable; the review notes are modest but the first finding is real and worth a ticket.
- **1019 (config file), 27 min, 22 files touched incl. results:** new `settings.py` (defaults, env map, validation, mtime+size reload, own tiny YAML fallback when PyYAML is missing), `config.example.yaml`, `tests/test_settings.py` (7 tests), `CONTRIBUTING.md` section, `EngineConfig.from_env/refresh`, `OpsLimits`/`notices`/`tree_store.db_path_from_env` take their defaults from `DEFAULTS`, engine refreshes before every operation and re-opens the store if the `db` setting changes. Suites after Hermes: pure 213 passed 5 skipped; Hermes-importing 261 passed (I re-ran both: same). Criteria 1-5 are met by tests; points: `max_load_chars` stays env-only as instructed (1020 removes it); `tests/conftest.py` did not set `LYNX_BLOCKS_CONFIG` (a test could read the user's real config file) - fixed in the next task. Over-engineering: the stdlib YAML fallback (150 lines) is only used when PyYAML is absent; consider requiring PyYAML. Duplicate settings loader per `EngineConfig`/hooks (each hook thread refreshes: cheap stat, fine).
- **1021 (protection messages), 23 min:** `protected_blocks` returns a dict block -> reason (system prompt, last N real user messages, last K tool pairs, context_ops call in progress), `tree_ops` groups blocks per reason (one line per rule), notices wording adjusted, `conftest.py` sets `LYNX_BLOCKS_CONFIG`. Tests for all four rules, grouped output, parallel results = one pair, op 339 case. Suites: pure 216 passed 5 skipped, Hermes 264 passed (my re-run). Criteria met. Minor: "the tool call in progress" (non-context_ops) is a fifth message not required by the ticket; fine.
- **1026 (DRP always allowed), 3.5 min:** original leaves droppable without `u=`; `u=` optional (invalid `u=` still rejected, unloadable only with `u=`), tool description/notice/DSL help updated, tests. Suites 216 / 264 passed (my re-run). Live check ops 535-544 (above). Criteria met.
- Not touched by Hermes: tickets other than its own files (checked with git status).

## Problems found (with evidence) and proposed follow-ups
1. **No control inside a long tool loop (most serious).** During the 1019 work the context grew from 54k to 215k real prompt tokens in one turn (calls from 15:55 to 16:21; 86 blocks / 365k characters in the frontier, mostly unfolded 20-30k character file reads), with no emergency fold (last ladder 15:54:43 at turn start) and no notice (last notice 15:52:55, no re-arm because the fill never fell below the line). The ladder is only entered at turn start/overflow, the notice only once per crossing. 101 of 299 calls were above the emergency line. Evidence: usage rows 178-185 (130k-145k), ops 372-378 (none), agent.log 16:01-16:02. Already ticketed as 1022 (emergency brake in tool loop); consider re-notify every X tokens above the line.
2. **LOD dead end for big blocks / stubs** (op 294, ops 65/68/127/232-234): ticket 1020 (partial LOD, no per-call limit).
3. **Protection rejection without rule** (op 339): ticket 1021 (done by Hermes).
4. **Reload loop:** after folding files it had read, the model read them again (Task E: `notices.py` three times, `engine.py` twice, stopped by Hermes' repeated-read guard; 11 min for a docstring task); folds of 20k-char reads with a one-line stub force a re-read. Idea: leaf abstracts in stubs (1025 covers it) and LOD for partial reads.
5. **Echoed/bare IDs on every tool call** (log: `Discarding bare tool-call marker ... [B-X7S]`): ticket 1023 (ID rendering) should remove the need for the model to see IDs in assistant text; also strip bare-ID assistant content before it reaches the TUI.
6. **Emergency stubs are generated listings:** recall needs LOD of an 85k subtree (impossible with the limit) or `session_search`; the first user task was folded away (op 121). Ticket 1024 (emergency summaries); protect the first real user message? (idea).
7. **DRP of a stub drops unrelated facts** (op 97, B-Z1: README, CONTRIBUTING, MEMORIES facts gone with the requested one): drop should warn about the subtree (list sources) or drop only the requested leaves; with 1026 a DRP without `u=` stays loadable, which lowers the damage.
8. **Real session id is `local-<64 hex>`**, not Hermes' session id; `report.py` `latest` selects a background review fork (11 forks, each registers 26-151 blocks and costs 3-5 calls with 15-65k prompt tokens, first request writes the whole prompt to cache): idea - skip or mark fork sessions in the plugin (they share `message_uid`s) and in the report.
9. **Cache cost of folding at the front:** 30 predicted breaks; folds at position 0-4 cost 17-40k cache-write tokens each (calls 11, 13, 38, 46, 49, 58). Idea: prefer folding in the middle/old-end blocks in batches rather than many small rounds; measure the A/B with and without the plugin (not part of this run).
10. **First request after a restart is a cache miss** (call 301: read 0, write 53 667); expected, noted.
11. **Fill column of ops (`fill_before/after`)** does not include LOD content (LOD result is in the tool row), so `LOD ... fill 86099->86099` hides the real growth; report the loaded size in the op row.
12. Model sometimes stops after the first of several requested steps (first turn, Hermes/model issue, not the plugin).
13. Report/tooling: `report.py` reads only the database; the block files are read for the tree (leaf abbreviations). Added tests; no engine change was needed. No code of the engine had to be changed for the run to continue.

## Proposed follow-up tickets (titles; 1020-1026 already exist)
- 1027: Re-notify and ladder inside a tool loop when the fill stays far above the line (extends 1022: repeat the notice every +X tokens, escalate to the ladder)
- 1028: Mark and skip Hermes background review forks (session naming, report default, no blocks for forks)
- 1029: Report the size loaded by a LOD op in the ops row and in the fill figures
- 1030: DRP of a stub: show what is inside (sources and sizes) and allow dropping selected children only
- 1031: Protect the first real user message of a session (and the task description) from the emergency ladder
- 1032: Strip bare block-ID assistant content before Hermes shows or stores it (until 1023 lands)
- 1033: Fix `_strip_echo_content` (leading ID after a non-text part), finding 1 of `review_notes_hermes.md`
- 1034: A/B measurement with and without the plugin on the same scripted task (cache write cost of front folds)
- 1035: Require PyYAML for the settings file or drop the stdlib YAML fallback in `settings.py`
