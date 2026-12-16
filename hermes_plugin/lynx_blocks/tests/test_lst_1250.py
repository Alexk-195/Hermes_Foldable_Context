# @file_purpose Tests of ticket 1250: LST block list op, resolved ranges in op results, protection summary in the cleanup notice, rejection rules named in the texts and the code (consistency), stub warning
# @keywords test_lst_1250 LST LIST list blocks resolved range rejection rules RULES rule_list protection_summary cache prefix tag stub warning consistency system prompt block tool description README skill
import re
from pathlib import Path

import pytest

import block_id
import message_blocks as mb
import notices
import tree_ops
from block_id import encode as E
from context_ops_tool import EngineConfig, tool_description
from conv_helpers import real_user
from ops_parser import RULES, LineError, ListOp, parse_ops
from test_context_ops_tool import Session, big
from tree_ops import apply_ops, format_results
from tree_store import Leaf, Store

PLUGIN = Path(__file__).resolve().parent.parent


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def leaves(store, n, session="S", role="user", size=40):
    return store.register_leaves(session, [Leaf(role, "line one of %d\nsecond %s" % (i, "x" * size), "%s-%d" % (session, i))
                                           for i in range(n)])


def run(store, text, session="S", **kw):
    return apply_ops(store, session, parse_ops(text), **kw)


# ------------------------------------------------------------------ parser

@pytest.mark.parametrize("line", ["LST", "lst", "LIST", "list:", "- LST", "1. LST"])
def test_lst_without_ids(line):
    [op] = parse_ops(line)
    assert isinstance(op, ListOp) and op.ids == [] and op.code == "LST"


@pytest.mark.parametrize("line", ["LST B-1Y", "LST [B-1Y]", "LST ⟦B-1Y PRT⟧", "LST: B-1Y", "lst b-1y", "LST B-1Y PRT",
                                  "LIST B-1Y some note"])
def test_lst_tolerant_id_spellings(line):
    [op] = parse_ops(line)
    assert isinstance(op, ListOp) and op.ids == [block_id.decode("B-1Y")], line


def test_lst_ranges_lists_blanks_and_words():
    [a, b, c, d] = parse_ops("LST %s..%s\nLST %s %s\nLST %s, %s\nLST all of it please" % (E(1), E(5), E(1), E(2), E(1), E(2)))
    assert len(a.ids) == 1 and isinstance(a.ids[0], block_id.IdRange)
    assert b.ids == [1, 2] and c.ids == [1, 2]  # blanks instead of commas are read as a list, no error
    assert isinstance(d, ListOp) and d.ids == [] and d.note == "all of it please"  # words that are no ID are text


def test_lst_bad_id_is_still_reported_and_limit_is_tagged():
    [bad] = parse_ops("LST B-1Z2")
    assert isinstance(bad, LineError) and "probable typo" in bad.message
    [many] = parse_ops("LST " + ",".join(E(i) for i in range(1, 260)))
    assert isinstance(many, LineError) and "(rule: limit)" in many.message


# ------------------------------------------------------------------ LST semantics

def test_lst_frontier_in_context_order_and_read_only(store):
    ids = leaves(store, 4)
    before = (store.frontier("S"), store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0])
    [r] = run(store, "LST")
    assert r.status == "applied" and r.reason == "listed 4"
    rows = r.content.splitlines()
    assert rows[0] == "LST: 4 blocks in context order"
    assert [row.split()[0] for row in rows[1:]] == [E(i) for i in ids]
    first = rows[1]
    assert " leaf " in first and " user " in first and "chars" in first and first.endswith("line one of 0")
    assert (store.frontier("S"), store.conn.execute("SELECT COUNT(*) FROM frontier").fetchone()[0]) == before
    op = store.conn.execute("SELECT code, result FROM ops ORDER BY op_id DESC LIMIT 1").fetchone()
    assert tuple(op) == ("LST", "applied")  # logged like SRC


def test_lst_ids_range_and_list_in_context_order(store):
    ids = leaves(store, 6)
    [r] = run(store, "LST %s..%s" % (E(ids[1]), E(ids[3])))
    assert [x.split()[0] for x in r.content.splitlines()[1:]] == [E(i) for i in ids[1:4]]
    assert r.resolved.startswith("%s..%s = 3 blocks" % (E(ids[1]), E(ids[3])))
    [r] = run(store, "LST %s,%s" % (E(ids[4]), E(ids[0])))  # written order is not kept: context order
    assert [x.split()[0] for x in r.content.splitlines()[1:]] == [E(ids[0]), E(ids[4])]


def test_lst_cap_says_how_many_are_left_out(store):
    ids = leaves(store, 12)
    [r] = apply_ops(store, "S", parse_ops("LST"), list_rows=5)
    lines = r.content.splitlines()
    assert lines[0] == "LST: 5 of 12 blocks in context order" and len(lines) == 1 + 5 + 1
    assert "7 more not shown (row cap 5)" in lines[-1] and "LST %s..%s" % (E(ids[5]), E(ids[-1])) in lines[-1]
    assert r.reason == "listed 5 of 12 blocks"


def test_lst_protection_flags(store):
    ids = leaves(store, 4)
    run(store, "PRT %s" % E(ids[0]))
    [r] = run(store, "LST", protected={ids[1]: "protected as the current or one of the last 2 real user messages; fold it later",
                                       ids[2]: "the system prompt is never changed"})
    rows = {x.split()[0]: x for x in r.content.splitlines()[1:]}
    assert "  PRT  " in rows[E(ids[0])]
    assert "protected: user" in rows[E(ids[1])] and "protected: system" in rows[E(ids[2])]
    assert "PRT" not in rows[E(ids[3])] and "protected" not in rows[E(ids[3])]


def test_lst_folded_blocks_stub_kind_and_not_in_context_marked(store):
    ids = leaves(store, 5)
    [f] = run(store, "FLD %s..%s early work" % (E(ids[0]), E(ids[2])))
    [r] = run(store, "LST")
    rows = r.content.splitlines()[1:]
    assert " fold " in rows[0] and rows[0].endswith("early work") and len(rows) == 3
    [r] = run(store, "LST %s,%s,%s" % (E(ids[1]), E(ids[3]), E(99999)))  # a folded block, a visible one, an unknown one
    rows = r.content.splitlines()[1:]
    assert [x.split()[0] for x in rows] == [E(ids[3]), E(ids[1])]  # in-context rows first
    assert "[not in the current context (folded into %s)]" % E(f.new_block) in rows[1]
    assert r.status == "applied" and "skipped: %s: unknown ID" % E(99999) in r.reason  # no rejection for a clear intent


def test_lst_row_shows_only_first_line_cut(store):
    store.register_leaves("S", [Leaf("tool", "A" * 300 + "\nnext", "t0")])
    [r] = run(store, "LST")
    assert r.content.splitlines()[1].endswith("A" * 77 + "...")


def test_lst_in_run_context_ops_goes_to_the_tool_result(store):
    s = Session(store)
    big(s, n=3)
    out = s.ops("LST")
    assert out.startswith("context_ops: 1 applied, 0 rejected") and "line 1 LST applied: listed" in out
    assert "LST: " in out
    assert out.count("protected: user") == 3  # the current and the last 2 real user messages


# ------------------------------------------------------------------ resolved ranges

def test_applied_range_names_the_blocks(store):
    ids = leaves(store, 6)
    [r] = run(store, "FLD %s..%s done" % (E(ids[0]), E(ids[3])))
    assert r.resolved == "%s..%s = 4 blocks (%s)" % (E(ids[0]), E(ids[3]), ", ".join(E(i) for i in ids[:4]))
    assert "line 1 FLD applied: " + r.resolved in format_results([r])


def test_long_range_names_first_and_last_three_and_the_count(store):
    ids = leaves(store, 20)
    [r] = run(store, "DRP %s..%s" % (E(ids[0]), E(ids[17])))
    assert r.resolved == "%s..%s = 18 blocks (%s, %s, %s, ... %s, %s, %s)" % (
        E(ids[0]), E(ids[17]), E(ids[0]), E(ids[1]), E(ids[2]), E(ids[15]), E(ids[16]), E(ids[17]))
    assert r.status == "applied"


def test_range_in_lod_prt_and_rejected_lines(store):
    ids = leaves(store, 6)
    run(store, "FLD %s..%s x" % (E(ids[0]), E(ids[1])))
    [r] = run(store, "PRT %s..%s" % (E(ids[3]), E(ids[4])))
    assert r.resolved.startswith("%s..%s = 2 blocks" % (E(ids[3]), E(ids[4])))
    [r] = run(store, "DRP %s..%s" % (E(ids[2]), E(ids[5])))  # holds PRT blocks: rejected, still says what the range hit
    assert r.status == "rejected" and r.resolved.startswith("%s..%s = 4 blocks" % (E(ids[2]), E(ids[5])))
    assert "%s, %s: permanently protected" % (E(ids[3]), E(ids[4])) in r.reason and "(rule: PRT)" in r.reason
    lod = run(store, "LOD %s..%s replace=%s..%s" % (E(ids[2]), E(ids[3]), E(ids[4]), E(ids[5])))[0]
    assert lod.status == "rejected" and lod.resolved.startswith("%s..%s = 2 blocks" % (E(ids[4]), E(ids[5])))  # replace= range too


def test_suggestion_check_does_not_add_to_the_reported_ranges(store):
    ids = leaves(store, 5)
    run(store, "PRT %s" % E(ids[2]))
    [r] = run(store, "FLD %s..%s stub" % (E(ids[0]), E(ids[4])))
    assert r.status == "rejected" and "suggestion" in r.reason
    assert r.resolved.count("..") == 1 and "= 5 blocks" in r.resolved


def test_run_context_ops_line_carries_the_resolved_range(store):
    s = Session(store)
    pairs = big(s, n=6)
    a, b = s.names([pairs[0][0], pairs[3][1]])
    out = s.ops("FLD %s..%s early work" % (a, b))
    line = next(x for x in out.splitlines() if x.startswith("line 1 FLD applied"))
    assert "(new block B-" in line and ": %s..%s = " % (a, b) in line and " blocks (" in line


# ------------------------------------------------------------------ protection summary, cache prefix

def test_protection_summary_line_in_the_notice(store):
    store.register_leaves("S", [Leaf("user", "task", "u0"), Leaf("user", "more", "u1")])
    store.register_leaves("S", [Leaf("assistant", "call", "a0"), Leaf("tool", "res" * 300, "t0", pair_uid="a0")])
    run(store, "PRT %s" % E(1))
    text = notices.build_notice(store, "S", EngineConfig(keep_users=2, keep_pairs=3), 900, 1000)
    assert "protected now: current and last 2 user messages, newest 3 tool pairs, the running context_ops call, 1 PRT" in text
    assert text.index("protected now:") < text.index("context_ops syntax") and "LST" in text
    text = notices.build_notice(store, "S", EngineConfig(keep_users=0, keep_pairs=0), 900, 1000)
    assert "protected now: current user message, the running context_ops call, 1 PRT" in text


def test_block_tags_of_unprotected_and_transiently_protected_blocks_do_not_change(store):
    """Ticket 1250: no tag per block for transient protection (it changes every turn and would break the prompt cache); only PRT
    blocks carry a tag. The rendered request is the same before and after an LST call and the notice."""
    s = Session(store)
    big(s, n=3)
    before = s.request()
    s.ops("LST")
    notices.build_notice(store, "sess", s.cfg, 900, 1000)
    after = s.request()
    assert after[:len(before)] == before
    tags = [re.match(r"\s*[\[⟦](B-[0-9A-Z]+)([^\]⟧]*)", str(m.get("content") or "")) for m in before[1:]]
    rendered = [t for t in tags if t]
    assert rendered and all(t.group(2) == "" for t in rendered)  # no PRT, no protection word in any tag
    assert not any("protected" in str(m.get("content"))[:30] for m in before)


# ------------------------------------------------------------------ stub warning

def test_stub_warning_only_for_tiny_stub_of_big_content(store):
    ids = store.register_leaves("S", [Leaf("tool", "x" * 12000, "t0"), Leaf("tool", "y" * 12000, "t1"), Leaf("tool", "z" * 500, "t2")])
    [small] = run(store, "FLD %s tiny" % E(ids[2]))
    assert small.status == "applied" and small.reason == ""
    [r] = run(store, "FLD %s..%s only a few words" % (E(ids[0]), E(ids[1])))
    assert r.status == "applied"
    assert r.reason == "stub is 16 chars for 24000 chars folded; LOD %s brings the detail back" % E(r.new_block)
    ids = store.register_leaves("S", [Leaf("tool", "x" * 30000, "t3")])
    [ok] = run(store, "FLD %s %s" % (E(ids[0]), "w" * 400))
    assert ok.reason == ""  # 400 characters are more than 1 percent of 30000


# ------------------------------------------------------------------ rejection rules: texts and code agree

def _reasons(store):
    """The rejection text the code produces for each rule."""
    out = {}
    msgs = [{"role": "system", "content": "SYS", "message_uid": "sys"}]
    msgs += [{"role": "user", "content": "u%d" % i, "message_uid": "u%d" % i} for i in range(3)]
    for i in range(4):
        msgs.append({"role": "assistant", "content": "", "message_uid": "c%d" % i, "tool_calls": [
            {"id": "t%d" % i, "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
        msgs.append({"role": "tool", "content": "r%d" % i, "message_uid": "r%d" % i, "tool_call_id": "t%d" % i})
    msgs.append({"role": "assistant", "content": "", "message_uid": "ops", "tool_calls": [
        {"id": "o", "type": "function", "function": {"name": "context_ops", "arguments": "{}"}}]})
    by = mb.register_messages(store, "R", msgs)
    prot = mb.protected_blocks(msgs, by, real_user, 2, 3)
    # every protection reason the code can produce maps to a rule of the list
    assert {tree_ops.rule_of(r) for r in prot.values()} == {"system", "user", "recent", "running"}
    for uid, rule in (("sys", "system"), ("u2", "user"), ("c3", "recent"), ("ops", "running")):
        out[rule] = apply_ops(store, "R", parse_ops("DRP %s" % E(by[uid])), protected=prot, complete_pairs=True)[0].reason
    apply_ops(store, "R", parse_ops("PRT %s" % E(by["u0"])))
    out["PRT"] = apply_ops(store, "R", parse_ops("DRP %s" % E(by["u0"])))[0].reason
    out["pair"] = apply_ops(store, "R", parse_ops("DRP %s" % E(by["c0"])))[0].reason  # complete_pairs off: the result is missing
    out["context"] = apply_ops(store, "R", parse_ops("DRP %s" % E(99999)))[0].reason
    out["limit"] = apply_ops(store, "R", parse_ops("DRP " + ",".join(E(i) for i in range(1, 260))))[0].reason
    out["load"] = apply_ops(store, "R", parse_ops("LOD %s" % E(by["c1"])))[0].reason  # visible: nothing to load
    return out


def test_every_rule_is_produced_by_the_code_and_named_in_the_reply(store):
    reasons = _reasons(store)
    assert set(reasons) == set(RULES)  # a new rule without a scenario here, or a scenario without a rule, fails
    for rule, reason in reasons.items():
        assert "(rule: %s)" % rule in reason, (rule, reason)


def test_rule_tags_in_the_source_are_known_rules():
    import ast
    used = set()
    for name in ("tree_ops.py", "tree_ops_parts.py", "tree_ops_base.py", "ops_parser.py"):  # ticket 1260: split modules
        for node in ast.walk(ast.parse((PLUGIN / name).read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("_Reject", "rule_tag"):
                args = node.args[1:] if node.func.id == "_Reject" else node.args[:1]
                used |= {a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    assert used <= set(RULES), used - set(RULES)
    assert {"pair", "context", "limit", "load"} <= used


def test_texts_the_model_reads_name_every_rule():
    from engine import SYSTEM_PROMPT_BLOCK
    for style in ("prefix", "suffix", "tools_only"):
        desc = tool_description(style)
        for name in RULES:
            assert "%s: " % name in desc, (style, name)
    for rule in RULES.values():
        assert rule["sys"] in SYSTEM_PROMPT_BLOCK
    assert "LST" in SYSTEM_PROMPT_BLOCK and "LST" in tool_description()
    desc = tool_description()
    assert "current and last 2 real user messages" in desc and "newest 3 tool pairs" in desc
    assert "200 IDs" in desc and "50 ops" in desc and "1500" in desc  # the defaults of the settings


def test_readme_and_skill_list_every_rule():
    readme = (PLUGIN / "README.md").read_text()
    assert "Rejection rules (ticket 1250)" in readme
    texts = [readme]
    skill = PLUGIN / "skills" / "context-cleanup" / "SKILL.md"  # the repo copy is the source of truth (installed by symlink)
    assert skill.exists()
    texts.append(skill.read_text())
    for text in texts:
        for name in RULES:
            assert "`%s`" % name in text, name
