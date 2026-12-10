# @file_purpose Supplemental tests of emergency fold message assembly and prompt constraints
# @keywords test_summariser_extra build_messages EMERGENCY_FOLD_SYSTEM_PROMPT background focus summary source details
from summariser import EMERGENCY_FOLD_SYSTEM_PROMPT, build_messages


def test_build_messages_keeps_background_out_of_the_summary_target():
    messages = build_messages(
        ["background alpha", "background beta"],
        ["target alpha", "target beta"],
        None,
    )
    body = messages[1]["content"]
    background, summary_section = body.split(
        "\n\nBlocks to summarise, in context order:\n\n", 1
    )
    target, closing = summary_section.rsplit("\n\nWrite the summary now.", 1)

    assert background.startswith("Background blocks (read only")
    assert "background alpha\n\nbackground beta" in background
    assert "background alpha" not in target and "background beta" not in target
    assert "target alpha\n\ntarget beta" in target
    assert closing == ""


def test_build_messages_trims_focus_and_omits_whitespace_only_focus():
    focused = build_messages([], ["target"], " \t keep the decision \n ")[1]["content"]
    blank_focus = build_messages([], ["target"], " \t\n ")[1]["content"]

    assert "Focus requested by the agent: keep the decision" in focused
    assert "Focus requested by the agent:" not in blank_focus


def test_sum_prompt_preserves_named_details_and_user_work_state():
    for detail in (
        "function, class and variable names",
        "commands and URLs",
        "error messages (quote them)",
        "numbers and results",
        "what the user asked for",
        "open points, unfinished work and next steps",
    ):
        assert detail in EMERGENCY_FOLD_SYSTEM_PROMPT


def test_sum_prompt_forbids_advice_and_specifies_compact_source_aware_output():
    for instruction in (
        "Do not guess",
        "do not add advice",
        "if something is unclear, say it is unclear or leave it out",
        "plain, compact text",
        "much shorter than the input",
        "Do not start with a block ID or a preamble",
        "You may name a source block like B-7K3Q where that helps to find a detail again",
        "the list of all sources is appended automatically",
    ):
        assert instruction in EMERGENCY_FOLD_SYSTEM_PROMPT
