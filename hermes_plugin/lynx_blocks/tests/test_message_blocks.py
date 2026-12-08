# @file_purpose Tests of message_blocks: leaf registration by message_uid, deterministic request rendering, fold stubs, replay data, role structure, fail-open cases, protection sets
# @keywords test_message_blocks build_request register_messages render_leaf heal_tool_pairs protected_blocks anthropic_content_blocks message_uid deterministic fail open tail without uid
import json

import pytest

import block_id
import message_blocks as mb
from conv_helpers import Conv, real_user
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Store

S = "sess"


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def render(store, conv, known=None):
    return mb.build_request(store, S, conv.request(), conv.clones(), known=known)


def ids_of(store, conv):
    return mb.register_messages(store, S, conv.clones())


def simple():
    c = Conv()
    c.user("hello")
    c.assistant("hi there")
    c.call(name="read", result="file text")
    c.assistant("done")
    c.user("next")
    return c


def test_every_row_gets_a_block_id_and_system_stays_first(store):
    c = simple()
    out = render(store, c)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert [m["role"] for m in out[1:]] == [r["role"] for r in c.rows]
    by_uid = ids_of(store, c)
    for row, msg in zip(c.rows, out[1:]):
        name = block_id.encode(by_uid[row["message_uid"]])
        assert msg["content"].startswith("[%s]" % name)
    assert out[1]["content"].endswith("hello")
    assert out[3]["tool_calls"] == c.rows[2]["tool_calls"]  # structure of a visible leaf is kept
    assert out[4]["tool_call_id"] == c.rows[3]["tool_call_id"]
    assert "message_uid" not in json.dumps(out)


def test_same_database_state_gives_byte_identical_rendering(store, lynx_blocks_db):
    c = simple()
    first = json.dumps(render(store, c), sort_keys=True)
    ids = ids_of(store, c)
    ids = [ids[r["message_uid"]] for r in c.rows]
    apply_ops(store, S, parse_ops("FLD %s..%s early part" % (block_id.encode(ids[0]), block_id.encode(ids[1]))),
              protected=set())
    a = json.dumps(render(store, c), sort_keys=True)
    b = json.dumps(render(store, c, known={}), sort_keys=True)  # no cache
    other = Store(lynx_blocks_db)  # a second connection, like another engine instance
    d = json.dumps(mb.build_request(other, S, c.request(), c.clones()), sort_keys=True)
    assert a == b == d
    assert a != first and "[B-" in a


def test_registering_twice_adds_no_blocks_and_new_rows_append(store):
    c = simple()
    render(store, c)
    n = store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]
    render(store, c)
    assert store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == n
    c.assistant("more")
    out = render(store, c)
    assert out[-1]["content"].endswith("more") and len(out) == len(c.rows) + 1
    assert store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == n + 1


def test_tool_call_and_result_are_one_pair(store):
    c = Conv()
    c.user("go")
    a, t = c.call()
    by_uid = ids_of(store, c)
    assert store.pair_group(by_uid[t["message_uid"]]) == {by_uid[a["message_uid"]], by_uid[t["message_uid"]]}
    assert "[tool call tool]" in store.content(by_uid[a["message_uid"]])


def test_fold_replaces_rows_by_a_user_stub_and_drops_replay_data(store):
    c = Conv()
    c.user("q")
    a = c.assistant("thinking text", anthropic_content_blocks=[{"type": "thinking", "thinking": "t", "signature": "s"},
                                                               {"type": "text", "text": "thinking text"}],
                    reasoning_content="deep thoughts", codex_reasoning_items=[{"id": "r1"}])
    c.assistant("kept", anthropic_content_blocks=[{"type": "thinking", "thinking": "t2", "signature": "s2"},
                                                  {"type": "tool_use", "id": "x", "name": "n", "input": {}}])
    by = ids_of(store, c)
    ba = block_id.encode(by[a["message_uid"]])
    res = apply_ops(store, S, parse_ops("FLD %s old thoughts" % ba), protected=set())
    assert res[0].status == "applied"
    out = render(store, c)
    text = json.dumps(out)
    assert "deep thoughts" not in text and "codex_reasoning_items" not in text and '"signature": "s"' not in text
    stub = out[2]
    assert stub["role"] == "user" and stub["content"].startswith("[B-") and "= FLD %s] old thoughts" % ba in stub["content"]
    assert set(stub) == {"role", "content"}
    kept = out[3]  # a visible assistant keeps its replay data; the ID goes into the text block after the thinking
    blocks = kept["anthropic_content_blocks"]
    assert blocks[0]["type"] == "thinking" and blocks[1]["type"] == "text" and blocks[1]["text"].startswith("[B-")
    assert c.rows[2]["anthropic_content_blocks"][0] == blocks[0]  # input untouched
    assert len(c.rows[2]["anthropic_content_blocks"]) == 2


def test_visible_assistant_text_block_gets_the_id(store):
    c = Conv()
    c.user("q")
    c.assistant("hi", anthropic_content_blocks=[{"type": "text", "text": "hi"}])
    out = render(store, c)
    assert out[2]["anthropic_content_blocks"][0]["text"] == out[2]["content"]


def test_folded_pair_leaves_no_orphans_and_stub_position(store):
    c = Conv()
    c.user("q1")
    a, t = c.call(result="r1")
    c.assistant("a1")
    c.user("q2")
    by = ids_of(store, c)
    n = lambda r: block_id.encode(by[r["message_uid"]])
    apply_ops(store, S, parse_ops("FLD %s..%s tool work" % (n(a), n(t))), protected=set())
    out = render(store, c)
    assert [m["role"] for m in out] == ["system", "user", "user", "assistant", "user"]
    assert "tool_calls" not in json.dumps(out) and "tool_call_id" not in json.dumps(out)


def test_orphan_tool_result_becomes_user_text(store):
    out = mb.heal_tool_pairs([{"role": "tool", "tool_call_id": "x", "content": "[B-1] r"},
                              {"role": "assistant", "content": "", "tool_calls": [{"id": "y"}]},
                              {"role": "tool", "tool_call_id": "y", "content": "ok"},
                              {"role": "tool", "tool_call_id": "z", "content": "bad"},
                              {"role": "user", "content": "u"}])
    assert [m["role"] for m in out] == ["user", "assistant", "tool", "user", "user"]
    assert out[0] == {"role": "user", "content": "[B-1] r"}


def test_rows_without_uid_at_the_end_pass_through(store):
    c = Conv()
    c.user("a")
    c.assistant("b")
    c.user("new, not persisted yet", uid=False)
    out = render(store, c)
    assert out[-1] == {"role": "user", "content": "new, not persisted yet"}
    assert out[1]["content"].startswith("[B-") and store.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 2


def test_uid_missing_in_the_middle_or_misaligned_request_fails_open(store):
    c = Conv()
    c.user("a")
    c.assistant("b", uid=False)
    c.user("c")
    assert render(store, c) is None
    d = simple()
    req = d.request()
    req[3], req[4] = req[4], req[3]
    assert mb.build_request(store, S, req, d.clones()) is None
    assert mb.build_request(store, S, d.request(), []) is None
    assert mb.build_request(store, S, d.request()[:-1], d.clones()) is None


def test_same_rows_in_another_session_get_blocks_of_their_own(store):
    """Ticket 1016: a branch copy keeps the message_uids; each session registers them separately (it used to fail open)."""
    c = simple()
    first = render(store, c)  # registered in session S
    other = mb.build_request(store, "other", c.request(), c.clones())
    assert other is not None and len(other) == len(first)
    assert [m["content"] for m in other] != [m["content"] for m in first]  # other block IDs
    assert [m["content"].split("] ", 1)[1] for m in other[1:] if "] " in m["content"]] == \
        [m["content"].split("] ", 1)[1] for m in first[1:] if "] " in m["content"]]


def test_prefill_head_is_kept(store):
    c = simple()
    req = c.request()
    req.insert(1, {"role": "user", "content": "prefill"})
    out = mb.build_request(store, S, req, c.clones())
    assert out[0]["content"] == "SYS" and out[1] == {"role": "user", "content": "prefill"} and len(out) == len(req)


def test_multimodal_and_empty_content(store):
    c = Conv()
    c.user([{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "u"}}])
    c.assistant("")
    out = render(store, c)
    assert out[1]["content"][0]["text"].startswith("[B-") and out[1]["content"][1]["type"] == "text"
    assert out[1]["content"][-1]["type"] == "image_url"
    assert out[2]["content"].startswith("[B-")
    by = ids_of(store, c)
    assert store.content(by[c.rows[0]["message_uid"]]) == "look\n[image_url]"


def test_strip_echo_content_strips_ids_from_text_after_non_text_part():
    image = {"type": "image_url", "image_url": {"url": "image"}}
    valid_id = block_id.encode(123)
    content = [image, {"type": "text", "text": "[%s] [B-ZZ5] answer" % valid_id}]

    assert mb._strip_echo_content(content) == [image, {"type": "text", "text": "answer"}]
    assert content[0] is image
    assert content[1]["text"] == "[%s] [B-ZZ5] answer" % valid_id


def test_strip_echo_content_strips_id_at_end_of_last_text_part_after_image():
    image = {"type": "image_url", "image_url": {"url": "image"}}
    valid_id = block_id.encode(456)
    content = [image, {"type": "text", "text": "caption"}, {"type": "text", "text": "answer\n[%s]" % valid_id}]

    assert mb._strip_echo_content(content) == [image, {"type": "text", "text": "caption"},
                                               {"type": "text", "text": "answer"}]


def test_strip_echo_content_handles_string_none_and_content_without_text_parts():
    valid_id = block_id.encode(789)
    content = [{"type": "image_url", "image_url": {"url": "image"}}, {"type": "audio", "data": "..."}]

    assert mb._strip_echo_content("[%s] answer\n[%s]" % (valid_id, valid_id)) == "answer"
    assert mb._strip_echo_content(None) is None
    assert mb._strip_echo_content(content) == content


def test_protected_blocks_users_and_newest_pairs(store):
    c = Conv()
    for i in range(5):
        c.user("q%d" % i)
        c.assistant("a%d" % i)
    c.user("injected", injected=True)
    pairs = [c.call(result="r%d" % i) for i in range(5)]
    by = ids_of(store, c)
    prot = mb.protected_blocks(c.rows, by, real_user, 2, 3)
    names = {block_id.encode(b) for b in prot}
    want = [r for r in c.rows if r["role"] == "user" and not r.get("injected")][-3:]
    want += [x for a, t in pairs[-3:] for x in (a, t)]
    assert set(prot) == {by[r["message_uid"]] for r in want}
    assert not (set(prot) & {by[a["message_uid"]] for a, t in pairs[:2]})
    assert len(names) == 9
    assert set(mb.protected_blocks(c.rows, by, real_user, 0, 0)) == {by[c.rows[8]["message_uid"]]}
    assert mb.real_user_blocks(c.rows, by, real_user) == {by[r["message_uid"]] for r in c.rows
                                                          if r["role"] == "user" and not r.get("injected")}
