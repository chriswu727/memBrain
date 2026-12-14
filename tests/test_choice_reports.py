"""A literal use report has three independent quotes in the user's own words."""
import pytest

from membrain.choices import Choice, choice, report, report_spans, review_candidate


@pytest.mark.parametrize(("text", "purpose", "action", "value", "mode"), [
    ("I used Ink to write letters.", "write letters", "used", "Ink", "use"),
    ("I use the fountain pen for my journal.", "journal", "use", "fountain pen", "use"),
    ("For backups, I switched from Elm to Pine.", "backups", "switched from Elm to", "Pine", "switch"),
    ("I stopped using Cloud for backups.", "backups", "stopped using", "Cloud", "stop"),
    ("I don’t use Cloud for backups anymore.", "backups", "don’t use", "Cloud", "stop"),
    ("Yesterday I wrote my journal with Ink.", "journal", "wrote", "Ink", "use"),
    ("我用铅笔来画草图。", "画草图", "用", "铅笔", "use"),
    ("写作，我从墨水笔改用铅笔。", "写作", "从墨水笔改用", "铅笔", "switch"),
    ("画草图我停用钢笔。", "画草图", "停用", "钢笔", "stop"),
])
def test_actual_use_has_literal_quotes(text, purpose, action, value, mode):
    proposal = report(text)
    assert proposal == {"purpose": purpose, "action": action, "value": value, "mode": mode}
    assert {field: text[left:right] for field, (left, right) in report_spans(text, proposal).items()} == {
        "purpose": purpose, "action": action, "value": value}


@pytest.mark.parametrize("text", [
    "I prefer Cloud for backups.",
    "I now prefer Cloud for backups.",
    "I plan to use Cloud for backups.",
    "I use Cloud for backups only if the network works.",
    "I ordered a pen for writing.",
    "I moved to Paris for work.",
    "Sam uses Cloud for backups.",
    "I use Cloud for backups. Sam uses Ink.",
    "I use Cloud for Cloud storage.",  # Ambiguous repeated quote.
    "I use  Cloud for backups.",  # The handout would have normalized whitespace.
    "I use " + "x" * 61 + " for backups.",
    "老师建议我用铅笔。", "老师建议我改用钢笔。", "老师问我用钢笔。", "老板让我用蓝笔。", "上个月我用钢笔。",
    "我打算用铅笔来写作。",
    "我准备用铅笔。",
    "我妈妈也用铅笔。",
    "我用铅笔写了日记。",  # The topic reconstructed by choice is not a literal quote.
])
def test_unclear_or_unquotable_claims_have_no_proposal(text):
    assert report(text) is None


@pytest.mark.parametrize(("text", "action", "purpose"), [
    ("I used brushes for unused frames.", "used", "unused frames"),
    ("我用手机来计算费用。", "用", "计算费用"),
])
def test_only_a_whole_action_outside_its_arguments_can_match(text, action, purpose):
    proposal = report(text)
    assert (proposal["action"], proposal["purpose"]) == (action, purpose)
    assert report_spans(text, proposal)["action"][0] == text.index(action)
    assert report_spans(text + " " + action, proposal) is None


@pytest.mark.parametrize(("text", "purpose"), [
    ("I used a timer to see how long each practice session lasted.", "see how long each practice session lasted"),
    ("我用手表来计算我每天的步数。", "计算我每天的步数"),
    ("It was quiet. I used a pencil for journaling.", "journaling"),
])
def test_a_free_form_purpose_or_extra_context_always_needs_review(text, purpose):
    assert report(text) is None
    assert review_candidate(text)["purpose"] == purpose


@pytest.mark.parametrize("text", [
    "I used Ink for writing.",
    "I used Ink for writing. I stopped using Ink for writing.",
    "I used Ink for writing. Will you take a look?",
    "I used Ink for writing. Please write to me.",
    "I used Ink for writing. I prefer a pen for letters.",
])
def test_do_not_suggest_a_draft_for_literal_mixed_or_competing_statements(text):
    assert review_candidate(text) is None


@pytest.mark.parametrize("text,expected", [
    ("我通勤改坐电车了。", Choice("通勤", "电车", "switch")),
    ("我值班停用耳麦了。", Choice("值班", "耳麦", "stop")),
    ("我编曲从木琴改用风琴了。", Choice("编曲", "风琴", "switch", "木琴")),
    ("我打算通勤改坐地铁。", None),
    ("我昨天值班停用耳麦。", None),
])
def test_compound_predicate_survives_topic_first_order_but_still_requires_review(text, expected):
    assert choice(text) == expected
    assert report(text) is None
    assert review_candidate(text) is None


def test_choice_keeps_its_broader_contract():
    assert choice("I now prefer Cloud for backups.") == Choice("backups", "Cloud", "switch", preference=True)
    assert choice("我用铅笔写了日记。") == Choice("写日记", "铅笔", "use")
    assert choice("我写作用铅笔。") == Choice("写作", "铅笔", "use")
    assert choice("For backups, I switched from Elm to Pine.") == Choice("backups", "Pine", "switch", "Elm")


def test_report_spans_reject_partial_tokens_and_overlapping_quotes():
    text = "I reuse a fountain pen for writing."
    assert report_spans(text, {"action": "use", "value": "pen", "purpose": "writing"}) is None
    assert report_spans(text, {"action": "reuse", "value": "pen", "purpose": "fountain pen"}) is None
