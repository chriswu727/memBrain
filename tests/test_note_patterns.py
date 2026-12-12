"""Recurrence comes from current original user statements, not from rereading summaries."""
import pytest
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import notes

pytestmark = pytest.mark.integration

COFFEE = "I usually drink coffee after dinner."
NO_COFFEE = "I do not usually drink coffee after dinner."
PATTERN = "user stated this in 2 conversations"
DIFFERENT = "wording differs across notes"


def record(brain, text=COFFEE, *, sessions=("s1", "s2"), kind="routine"):
    ids = [brain.say(text, conversation=session) for session in sessions]
    note = write(brain, text, kind=kind, source_event_ids=ids)
    return ids, note["note_id"]


def block(brain):
    return notes.render_notes(notes.list_notes(brain)) or ""


def search(brain, query="coffee"):
    return "\n".join(line for _, line, _ in notes.recalled_note_lines(notes.list_notes(brain), query))


@pytest.mark.parametrize("kind,text", [("routine", COFFEE), ("preference", "我喜欢安静的书房。")])
def test_an_observation_requires_two_conversations_and_remains_tentative(brain, kind, text):
    ids, note = record(brain, text, kind=kind)
    response = notes.list_notes(brain)
    row, = response["items"]
    assert all(set(ref) == {"note_id", "event_id"} for ref in row["statement_sources"])
    assert {source["event_id"] for source in row["statement_sources"]} == set(ids)
    for _ in range(2):
        result = block(brain)
        assert PATTERN in result and "possible pattern only" in result
        assert note in result and text in result
    assert PATTERN not in notes.render_notes(response, real_life=True)
    assert PATTERN not in notes.render_notes({**response, "complete": False})
    assert len(notes.list_notes(brain)["items"]) == 1


def test_independent_notes_count_together_and_erasing_a_source_withdraws_the_pattern(brain):
    first, note = record(brain, sessions=("first",))
    _, other = record(brain, sessions=("second",))
    assert block(brain).count(PATTERN) == search(brain).count(PATTERN) == 1
    forget(brain, first)
    result = block(brain)
    assert other in result and note not in result and PATTERN not in result
    assert PATTERN not in search(brain)


@pytest.mark.parametrize("case", ["one_conversation", "assistant", "question", "unrelated", "without_sources",
                                  "same_event", "sensitive", "replaced", "command"])
def test_repetition_or_an_unrelated_citation_does_not_count_as_support(brain, case):
    first = brain.say(COFFEE)
    second = brain.say({"question": "Do I usually drink coffee after dinner?", "unrelated": "I went to a cafe.",
                        "command": "/membrain:note " + COFFEE}.get(case, COFFEE),
                       role="assistant" if case == "assistant" else "user",
                       conversation="first" if case == "one_conversation" else "second")
    kwargs = {"source_event_ids": [first, second]}
    if case == "without_sources":
        kwargs = {}
    elif case == "same_event":
        kwargs = {"source_event_ids": [first]}
        write(brain, COFFEE, kind="routine", **kwargs)
    elif case == "sensitive":
        kwargs["sensitive"] = True
    elif case == "replaced":
        original = write(brain, COFFEE, kind="routine", source_event_ids=[first])
        kwargs = {"source_event_ids": [second], "replaces": [original["note_id"]]}
    write(brain, COFFEE, kind="routine", **kwargs)
    assert COFFEE in block(brain) and PATTERN not in block(brain)
    assert PATTERN not in search(brain)


@pytest.mark.parametrize("statement,exception", [(COFFEE, NO_COFFEE),
                                                 ("我通常在晚饭后喝咖啡。", "我通常在晚饭后不喝咖啡。")])
def test_different_wording_blocks_the_inference_without_changing_or_merging_either_note(brain, statement, exception):
    _, original = record(brain, statement)
    _, other = record(brain, exception, sessions=("third",))
    for result in (block(brain), search(brain, "coffee" if statement == COFFEE else "咖啡")):
        assert statement in result and exception in result and DIFFERENT in result
        assert "merge each pair" not in result and PATTERN not in result
    assert {item["event_id"] for item in notes.list_notes(brain)["items"]} == {original, other}
    forget(brain, [other], conversation=notes.NOTES_CONVERSATION)
    assert PATTERN in block(brain) and DIFFERENT not in block(brain)


def test_different_private_values_do_not_become_the_same_preference_after_scrubbing(brain):
    from membrain.privacy import scrub

    tea = scrub("I prefer <private>tea</private>.")
    coffee = scrub("I prefer <private>coffee</private>.")
    assert tea == coffee
    record(brain, tea, kind="preference")
    assert PATTERN not in block(brain)


def test_a_retraction_in_the_same_turn_is_not_partial_support(brain):
    first = brain.say(COFFEE)
    second = brain.say(COFFEE + " Actually that is false, I only drink tea.", conversation="other")
    write(brain, COFFEE, kind="routine", source_event_ids=[first, second])
    assert PATTERN not in block(brain)


def test_a_boundary_withdraws_the_evidence_even_when_reading_the_notes_directly(brain):
    from membrain.relationship import add_boundary

    record(brain)
    assert PATTERN in block(brain)
    add_boundary(brain.service, brain.principal, brain.brain, "coffee")
    assert "statement_sources" not in notes.list_notes(brain)["items"][0]


@pytest.mark.parametrize("kind", ["preference", "constraint"])
def test_a_qualifying_note_outside_the_search_results_prevents_reinforcement(brain, kind):
    record(brain)
    # The query matches only the routine, not the other note.
    other = "I do not usually drink coffee after supper."
    record(brain, other, sessions=("s3",), kind=kind)
    reply = search(brain, "dinner")
    assert COFFEE in reply and other not in reply
    assert DIFFERENT in reply and PATTERN not in reply
    assert PATTERN not in block(brain)
    # A filtered topic should not be hinted at by a warning.
    lines = notes.recalled_note_lines(notes.list_notes(brain), "dinner", skip=lambda text: "supper" in text)
    assert DIFFERENT not in str(lines)


def test_a_filtered_witness_cannot_be_counted_or_cited_on_a_short_page(brain):
    record(brain, sessions=("first",))
    record(brain, sessions=("second",))
    response = notes.list_notes(brain)
    newest = response["items"][0]
    assert PATTERN in notes.render_notes(response)
    assert PATTERN not in notes.render_notes({"items": [newest]})
    page = brain.timeline(roles=("assistant", "user"), conversation_id=notes.NOTES_CONVERSATION,
                          max_characters=len(newest["text"]))
    assert not page["complete"] and len(page["items"]) == 1
    assert "statement_sources" not in page["items"][0]


def test_optional_hints_give_way_before_the_original_note_in_a_tight_context(brain):
    from membrain.host_context import _notes

    record(brain)
    response = notes.list_notes(brain)
    plain = notes.render_notes(response, patterns=False)
    assert PATTERN in notes.render_notes(response)
    assert _notes(response, len(plain)) == plain
