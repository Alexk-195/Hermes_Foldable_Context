# @file_purpose Tests of ticket 1023: block ID rendering styles (prefix, suffix, tools_only), echo stripping at both ends, tool description per style, final-reply hook, addressing assistant blocks without their own ID
# @keywords test_id_style id_style render_leaf suffix tools_only strip_echo transform_llm_output tool_description LYNX_BLOCKS_ID_STYLE echo rate addressing range
import json

import pytest

import block_id
import hooks
import message_blocks as mb
from context_ops_tool import EngineConfig, run_context_ops, tool_description, tool_schema
from conv_helpers import Conv, real_user
from settings import DEFAULTS, SettingsLoader
from tree_store import Store

S = "sess"


@pytest.fixture
def store(lynx_blocks_db):
    return Store()


def conv():
    c = Conv()
    c.user("read two files")
    c.call(name="read", result="file one")
    c.call(name="read", result="file two", text="now the second")
    c.assistant("they differ")
    c.user("thanks")
    return c


def render(store, c, style):
    return mb.build_request(store, S, c.request(), c.clones(), id_style=style)


def name(store, c, row):
    return block_id.encode(mb.register_messages(store, S, c.clones())[row["message_uid"]])


def test_prefix_style_is_unchanged(store):
    c = conv()
    assert json.dumps(render(store, c, "prefix")) == json.dumps(mb.build_request(store, S, c.request(), c.clones(), id_style="prefix"))
    assert render(store, c, "prefix")[2]["content"].startswith("[%s]" % name(store, c, c.rows[1]))


def test_suffix_puts_the_id_on_its_own_last_line(store):
    c = conv()
    out = render(store, c, "suffix")
    for row, msg in zip(c.rows, out[1:]):
        tag = "⟦%s⟧" % name(store, c, row)
        assert msg["content"].endswith(tag) and "[B-" not in msg["content"]
    assert out[4]["content"].startswith("now the second\n⟦B-")
    assert out[2]["content"].startswith("⟦B-")  # no text: the line alone
    assert out[2]["tool_calls"] == c.rows[1]["tool_calls"]


def test_tools_only_leaves_assistant_messages_alone(store):
    c = conv()
    out = render(store, c, "tools_only")
    for row, msg in zip(c.rows, out[1:]):
        if row["role"] == "assistant":
            assert msg["content"] == row["content"] and "B-" not in msg["content"]
        else:
            assert msg["content"].startswith("[%s]" % name(store, c, row))


def test_rendering_is_deterministic_per_style(store, lynx_blocks_db):
    c = conv()
    for style in mb.ID_STYLES:
        assert json.dumps(render(store, c, style), sort_keys=True) == json.dumps(
            mb.build_request(Store(lynx_blocks_db), S, c.request(), c.clones(), known={}, id_style=style), sort_keys=True)


def test_blocks_of_anthropic_replay_data_follow_the_style(store):
    c = Conv()
    c.user("go")
    c.call(name="read", result="r", anthropic_content_blocks=[
        {"type": "thinking", "thinking": "t"}, {"type": "text", "text": "I read it"},
        {"type": "tool_use", "id": "x", "name": "read", "input": {}}])
    pre = render(store, c, "prefix")[2]["anthropic_content_blocks"]
    suf = render(store, c, "suffix")[2]["anthropic_content_blocks"]
    tools = render(store, c, "tools_only")[2]["anthropic_content_blocks"]
    assert pre[1]["text"].startswith("[B-") and suf[1]["text"].startswith("I read it\n⟦B-")
    assert tools[1]["text"] == "I read it" and [b["type"] for b in suf] == ["thinking", "text", "tool_use"]


@pytest.mark.parametrize("text,clean", [
    ("[%s] hello", "hello"), ("[%s]", ""), ("⟦%s⟧ hello", "hello"), ("hello\n⟦%s⟧", "hello"),
    ("hello\n[%s]", "hello"), ("[%s]\n[%s] hi", "hi"),
])
def test_strip_echo_both_ends_and_both_forms(text, clean):
    tag = block_id.encode(5)
    assert mb.strip_echo(text.replace("%s", tag)) == clean


def test_strip_echo_keeps_text_that_only_looks_like_an_id():
    for text in ("see [B-abc] here", "text \u27e6B-nope\u27e7 and more", "[B-123456789] too long", "[B] hi", "[B-] hi"):
        assert mb.strip_echo(text) == text


def test_strip_echo_also_removes_invented_ids():
    """ticket 1023: the model writes the ID it expects next (wrong check character); that is an echo too."""
    assert mb.strip_echo("[B-ZZ5] hi") == "hi" and mb.strip_echo("[B-ZZ5]") == ""
    assert mb.strip_echo("hi\n\u27e6B-ZY4\u27e7") == "hi"


def test_echo_is_stripped_in_every_style_and_not_stored(store):
    c = Conv()
    c.user("go")
    tag = block_id.encode(77)
    c.assistant("[%s] sure\n⟦%s⟧" % (tag, tag))
    for style in mb.ID_STYLES:
        content = render(store, c, style)[2]["content"]
        assert "sure" in content and content.count("B-") == (0 if style == "tools_only" else 1)
        assert tag not in content
    assert "sure" in store.render(S)[1].text and tag not in store.render(S)[1].text


def test_tool_description_per_style():
    assert tool_description("prefix") == tool_schema()["description"]
    assert "starts with a block ID" in tool_description("prefix")
    assert "ends with a line" in tool_description("suffix") and "⟦B-" in tool_description("suffix")
    assert "your own messages carry none" in tool_description("tools_only")
    assert tool_description("nonsense") == tool_description("prefix")
    for style in mb.ID_STYLES:
        assert "never write block IDs" in tool_description(style)


def test_setting_file_env_and_invalid(tmp_path, monkeypatch, caplog):
    pytest.importorskip("yaml")
    assert DEFAULTS["id_style"] == "tools_only" and EngineConfig.from_env().id_style == "tools_only"
    path = tmp_path / "c.yaml"
    path.write_text("id_style: suffix\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(path))
    assert EngineConfig.from_env().id_style == "suffix"
    monkeypatch.setenv("LYNX_BLOCKS_ID_STYLE", "tools_only")
    assert EngineConfig.from_env().id_style == "tools_only"
    monkeypatch.setenv("LYNX_BLOCKS_ID_STYLE", "bogus")
    assert EngineConfig.from_env().id_style == "suffix"  # invalid override: the file value stays
    assert tuple(mb.ID_STYLES) == ("prefix", "suffix", "tools_only")
    path.write_text("id_style: nope\n", encoding="utf-8")
    monkeypatch.delenv("LYNX_BLOCKS_ID_STYLE")
    assert SettingsLoader().load()["id_style"] == "tools_only"


def test_final_reply_hook_strips_echoes_only(store):
    h = hooks.make_hooks(EngineConfig())
    tag = block_id.encode(9)
    assert h.transform_llm_output(response_text="[%s] The answer." % tag) == "The answer."
    assert h.transform_llm_output(response_text="The answer.\n⟦%s⟧" % tag) == "The answer."
    assert h.transform_llm_output(response_text="The answer.") is None
    assert h.transform_llm_output(response_text="[%s]" % tag) is None  # Hermes ignores an empty rewrite
    assert h.transform_llm_output(response_text=None) is None


@pytest.mark.parametrize("style", mb.ID_STYLES)
def test_every_block_can_be_addressed_in_every_style(store, style):
    """Under ``tools_only`` the assistant rows have no ID: the model reaches them through the result of their call and
    through a range between the IDs it sees."""
    c = conv()
    out = render(store, c, style)
    by_uid = mb.register_messages(store, S, c.clones())
    ids = [block_id.encode(by_uid[r["message_uid"]]) for r in c.rows]
    seen = " ".join(m["content"] if isinstance(m["content"], str) else "" for m in out)
    visible = [i for i in ids if i in seen]
    if style == "tools_only":
        assert [ids[0], ids[2], ids[4], ids[6]] == [i for i in visible if i in (ids[0], ids[2], ids[4], ids[6])]
        assert ids[1] not in seen and ids[5] not in seen
    cfg = EngineConfig(keep_users=0, keep_pairs=0, id_style=style)
    if style == "tools_only":
        # the ID of a result alone folds its call with it; the final assistant text sits inside the range
        ops = "FLD %s %s\nFLD %s..%s rest" % (ids[2], "first read", ids[4], ids[5])
    else:  # the call has an ID of its own and must be named
        ops = "FLD %s..%s %s\nFLD %s..%s rest" % (ids[1], ids[2], "first read", ids[3], ids[5])
    res = run_context_ops(store, S, {"ops": ops}, c.clones(), config=cfg, is_real_user_msg=real_user)
    assert "2 applied, 0 rejected" in res, res
    nodes = store.render(S)
    texts = " ".join(n.text for n in nodes)
    assert "first read" in texts and "rest" in texts and "now the second" not in texts and "they differ" not in texts


def test_prefix_result_id_alone_is_rejected_when_the_pair_is_not_completed(store):
    """Style prefix is unchanged: naming only the result is a rejection (both halves have IDs there)."""
    c = conv()
    ids = [block_id.encode(b) for b in (mb.register_messages(store, S, c.clones())[r["message_uid"]] for r in c.rows)]
    res = run_context_ops(store, S, {"ops": "FLD %s x" % ids[2]}, c.clones(),
                          config=EngineConfig(keep_users=0, keep_pairs=0, id_style="prefix"), is_real_user_msg=real_user)
    assert "0 applied, 1 rejected" in res and "handled together" in res


def test_tools_only_completes_pairs_but_still_honours_protection(store):
    c = Conv()
    c.user("go")
    c.call(name="read", result="one")
    c.call(name="read", result="two")
    ids = [block_id.encode(b) for b in (mb.register_messages(store, S, c.clones())[r["message_uid"]] for r in c.rows)]
    cfg = EngineConfig(keep_users=0, keep_pairs=3, id_style="tools_only")  # the newest pairs are protected
    res = run_context_ops(store, S, {"ops": "DRP %s" % ids[2]}, c.clones(), config=cfg, is_real_user_msg=real_user)
    assert "0 applied, 1 rejected" in res and "protected" in res
