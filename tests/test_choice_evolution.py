"""A change of mind must be grounded in the user's own still-available reports."""
import pytest
from test_note_lineage import forget, write
from test_note_patterns import block, search
from test_timeline import brain as brain

from membrain import notes
from membrain.choices import Choice, choice
from membrain.helpers import uid
from membrain.host_context import _notes

FIRST = "Yesterday I used Ink for meeting notes."
SECOND = "For meeting notes, I picked Ink."
SWITCH = "I switched from Ink to Slate for meeting notes."
STOP = "I stopped using Slate for meeting notes."
PATTERN = "same choice in 2 conversations"
CHANGED = "user explicitly switched"
STOPPED = "user explicitly stopped"
UNCERTAIN = "choices differ"
database = pytest.mark.integration


@pytest.mark.parametrize("text", [
    "Yesterday I switched from Ink to Slate for meeting notes.", "我昨天改用白板来记笔记。",
    "I might use Ink for meeting notes.", "If I used Ink for meeting notes, would it work?",
    "I used to write with Ink for meeting notes.", "I don't use Ink for meeting notes.",
    "I wrote my essays with a stylus just once.", "以后写书法我用毛笔。", "假如我用蓝本记录开销。",
    "I used Ink for meeting notes?", "I prefer Ink for meeting notes but only at home.",
    "I used Ink for meeting notes. Actually, I did not.", "I used Ink for meeting notes once.",
    "I used Ink for meeting notes or journaling.", 'She said "I used Ink for meeting notes."',
    "I used Ink for meeting notes\nI use Slate.", "I prefer it for meeting notes.",
    "我可能用白板来记笔记。", "我用白板来记笔记吗？", "我用白板来记笔记但只在家里。",
    "我想用白板来记笔记。", "我用白板记笔记。", "我用白板来记笔记，后来不用了。", "a" * 5000,
])
def test_reject_uncertain_or_ambiguous_choices(text):
    assert choice(text) is None


def test_choices_are_literal_not_synonyms():
    assert choice(FIRST) == choice(SECOND) == Choice("meeting notes", "Ink", "use")
    assert choice(SWITCH) == Choice("meeting notes", "Slate", "switch", "Ink")
    assert choice(STOP) == Choice("meeting notes", "Slate", "stop")
    assert choice("我改用白板来记笔记。") == Choice("记笔记", "白板", "switch")
    assert choice("我不再用白板来记笔记了。") == Choice("记笔记", "白板", "stop")


@database
@pytest.mark.parametrize("first,repeat,change,stop", [
    ("I used the stylus to write my essays.", "I wrote my essays with a stylus again today.",
     "I've switched to a pen for my essays.", "I no longer use the pen for essays."),
    ("我用毛笔写了书法。", "写书法，我还是用毛笔。", "写书法我改用钢笔了。", "写书法我不再用钢笔了。"),
    ("我用蓝本记录开销。", "我记录开销用的是蓝本。", "我改用红本来记录开销。", "记录开销我停用红本了。"),
])
def test_follow_the_same_purpose_through_different_word_orders(brain, first, repeat, change, stop):
    save(brain, first, "one")
    save(brain, repeat, "two")
    assert PATTERN in block(brain)
    save(brain, change, "three")
    assert CHANGED in block(brain)
    save(brain, stop, "four")
    assert STOPPED in block(brain) and PATTERN not in block(brain)


def save(brain, text, session, *, source=None, role="user", **options):
    key = brain.say(source or text, conversation=session, role=role)
    note = write(brain, text, kind="routine", source_event_ids=[key], **options)
    return {"note_id": note["note_id"], "event_id": key}


def histories(brain):
    return [item["choice_evolution"] for item in notes.list_notes(brain)["items"] if "choice_evolution" in item]


@database
def test_change_stop_and_relearning_are_separate_periods(brain):
    one = save(brain, FIRST, "one")
    two = save(brain, SECOND, "two")
    assert histories(brain) == [{"state": "pattern", "conversations": 2,
                                 "earlier_count": 0, "sources": [one, two]}]
    for rendered in (block(brain), search(brain, "meeting")):
        assert PATTERN in rendered and "wording differs" not in rendered
    three = save(brain, SWITCH, "three")
    assert histories(brain) == [{"state": "changed", "conversations": 1,
                                 "earlier_count": 2, "sources": [one, two, three]}]
    assert CHANGED in block(brain) and PATTERN not in block(brain)
    save(brain, "I use Slate for meeting notes.", "four")
    assert block(brain).count(PATTERN) == 1
    assert "3 conversations" not in block(brain)
    save(brain, STOP, "five")
    assert STOPPED in block(brain) and PATTERN not in block(brain)
    save(brain, "Today I used Slate for meeting notes.", "six")
    assert UNCERTAIN in block(brain) and PATTERN not in block(brain)
    assert len(notes.list_notes(brain)["items"]) == 6


@database
def test_delayed_note_is_ordered_by_user_report_and_repeated_reads_do_not_reinforce_it(brain):
    early = brain.say(FIRST, conversation="past")
    latest = save(brain, SWITCH, "now")
    stale = write(brain, FIRST, kind="routine", source_event_ids=[early])
    for _ in range(2):
        rendered = block(brain)
        assert CHANGED in next(line for line in rendered.splitlines() if latest["note_id"] in line)
        assert "earlier report" in next(line for line in rendered.splitlines() if stale["note_id"] in line)
    assert len(brain.timeline()["items"]) == 2


@database
def test_conflicting_reports_never_resolve_by_majority(brain):
    save(brain, "昨天我用白板来记笔记。", "first")
    save(brain, "今天我选择用白板来记笔记。", "second")
    assert PATTERN in block(brain)
    save(brain, "我用纸来记笔记。", "third")
    assert UNCERTAIN in block(brain) and PATTERN not in block(brain)
    save(brain, "我现在用纸来记笔记。", "fourth")
    assert CHANGED in block(brain) and PATTERN not in block(brain)


@database
@pytest.mark.parametrize("mode", ["suppress_recall", "erase_content"])
@pytest.mark.parametrize("target", ["event_id", "note_id"])
def test_withdraws_support_even_when_raw_sources_survive(brain, mode, target):
    one = save(brain, FIRST, "one")
    save(brain, SECOND, "two")
    assert PATTERN in block(brain)
    forget(brain, [one[target]], mode=mode, conversation="one" if target == "event_id" else notes.NOTES_CONVERSATION)
    assert not histories(brain) and PATTERN not in block(brain)
    assert (one["event_id"] in str(brain.timeline())) == (target == "note_id")


@database
@pytest.mark.parametrize("case", ["same", "assistant", "different", "sensitive", "someone", "replaced",
                                  "constraint", "boundary", "negation", "missing", "false_switch"])
def test_never_fill_gaps_in_the_source_chain(brain, case):
    one = save(brain, FIRST, "one")
    options = {"assistant": {"role": "assistant"}, "different": {"source": "I use Ink for drawing."},
               "sensitive": {"sensitive": True}, "someone": {"about": "Taylor"},
               "replaced": {"replaces": [one["note_id"]]}, "false_switch": {"source": SECOND}}
    save(brain, SWITCH if case == "false_switch" else SECOND,
         "one" if case == "same" else "two", **options.get(case, {}))
    if case == "boundary":
        from membrain.relationship import add_boundary
        add_boundary(brain.service, brain.principal, brain.brain, "Ink")
    elif case == "constraint":
        write(brain, "Never use Ink for meeting notes.", kind="constraint")
    elif case == "negation":
        save(brain, "I don't use Ink for meeting notes.", "third")
    elif case == "missing":
        write(brain, SWITCH, kind="routine")
    assert histories(brain) == []
    assert PATTERN not in block(brain) and CHANGED not in block(brain)


@database
def test_one_note_can_link_distinct_phrasings_without_copying_the_conversations(brain):
    keys = [brain.say(text, conversation=str(i)) for i, text in enumerate((FIRST, SECOND))]
    write(brain, "I use Ink for meeting notes.", kind="routine", source_event_ids=keys)
    assert PATTERN in block(brain)
    assert [ref["event_id"] for ref in histories(brain)[0]["sources"]] == keys
    assert len(notes.list_notes(brain)["items"]) == 1


@database
def test_partial_results_and_roleplay_do_not_claim_a_change(brain):
    save(brain, FIRST, "one")
    save(brain, SWITCH, "two")
    response = notes.list_notes(brain)
    assert CHANGED in notes.render_notes(response)
    assert CHANGED not in notes.render_notes(response, real_life=True)
    assert CHANGED not in notes.render_notes({**response, "items": response["items"][:1]})
    assert CHANGED not in search(brain, "Slate")
    assert CHANGED not in notes.render_notes({**response, "complete": False})
    plain = notes.render_notes(response, patterns=False)
    assert _notes(response, len(plain)) == plain
    for options in ({"limit": 1}, {"max_item_characters": 25}, {"before_sequence": 1000}):
        page = brain.timeline(roles=("user", "assistant"), conversation_id=notes.NOTES_CONVERSATION, **options)
        assert "choice_evolution" not in str(page)


@database
@pytest.mark.parametrize("text,kind", [
    ("I stopped using Ink for meeting notes.", "other"),
    ("I stopped using Ink for meeting note.", "routine"),
    ("Yesterday I switched to Slate for meeting notes.", "routine"),
])
def test_possible_counterevidence_outside_the_group_vetoes_reinforcement(brain, text, kind):
    save(brain, FIRST, "one")
    save(brain, SECOND, "two")
    key = brain.say(text, conversation="three")
    write(brain, text, kind=kind, source_event_ids=[key])
    assert not histories(brain) and PATTERN not in block(brain)


@database
def test_no_reinforcement_for_an_unsupported_preference_or_a_different_stopped_option(brain):
    save(brain, FIRST, "one")
    save(brain, "I stopped using Slate for meeting notes.", "second")
    assert UNCERTAIN in block(brain) and "earlier report" not in block(brain)
    save(brain, "I prefer Ink for meeting notes.", "third", source=SECOND)
    assert histories(brain) == []


@database
def test_correction_removes_the_old_history_and_all_its_citations(brain):
    one = save(brain, FIRST, "one")
    two = save(brain, SECOND, "two")
    assert PATTERN in block(brain)
    save(brain, SWITCH, "new", replaces=[one["note_id"], two["note_id"]])
    assert not histories(brain) and PATTERN not in block(brain)
    assert "statement_sources" not in str(notes.list_notes(brain))


@database
def test_unparsed_counterexample_between_two_matching_reports_prevents_reinforcement(brain):
    save(brain, "周一给社团成员发文具，我选了钢笔。", "one")
    save(brain, "昨天我给社团成员发的文具是铅笔。", "two")
    save(brain, "今天给社团成员发文具我又选了钢笔。", "three")
    assert PATTERN not in block(brain) and not histories(brain)


@database
@pytest.mark.parametrize("first,latest,state", [
    ("I used a spoon to stir paint.", "I've switched from a spoon to a brush for mixing paint. It works well.", "changed"),
    ("I used the canvas bag to carry shoes.", "I stopped using the canvas bag to carry shoes. It tore.", "stopped"),
    ("我一直用木尺画图。", "我把画图工具从木尺换成了三角尺，方便。", "changed"),
    ("我用木尺来画图。", "我不再用木尺来画图了。它坏了。", "stopped"),
])
def test_related_context_can_explain_an_explicit_change_without_retiring_an_older_note(brain, first, latest, state):
    early = save(brain, first, "one")
    last = save(brain, latest, "two")
    history, = histories(brain)
    assert history["state"] == state and history["context_only"]
    assert history["sources"] == [early, last]
    assert "check whether the later change applies" in block(brain)
    assert "earlier report, not evidence" not in block(brain)
    forget(brain, [last["event_id"]], conversation="two")
    assert not histories(brain) and first in block(brain)


@database
@pytest.mark.parametrize("later", [
    "I doubt I switched from a brush to a rag to clean shoes.",
    "I switched from a brush to a rag to clean shoes. I switched back.",
    "I stopped using the brush to clean shoes. Actually I still use it.",
    "I stopped using the brush to paint a picture.",
    "She stopped using the brush to clean shoes.",
    "What if I stopped using the brush to clean shoes?",
    "I stopped using the sponge to clean shoes. It tore.",
    "I switched from a brush to a sponge for cleaning shoes. Just kidding.",
    "I stopped using the brush to clean shoes. Only for a day.",
])
def test_related_words_alone_do_not_establish_a_change(brain, later):
    save(brain, "I used a brush to clean shoes.", "one")
    save(brain, later, "two")
    assert not histories(brain)


@database
def test_a_denied_change_is_not_a_transition(brain):
    save(brain, "我一直用木尺画图。", "one")
    save(brain, "我没从木尺换成三角尺来画图。", "two")
    assert not histories(brain)


@database
@pytest.mark.parametrize("first,later", [
    ("I picked chalk for outlining.", "I used chalk for outlining again. Clearer this time."),
    ("我用钢笔来写字。", "今天写字，我还是用钢笔，挺顺手。"),
])
def test_explicit_repetition_can_have_a_followup_sentence(brain, first, later):
    first_id = save(brain, first, "one")
    second_id = save(brain, later, "two")
    history, = histories(brain)
    assert history["state"] == "pattern" and PATTERN in block(brain)
    assert history["sources"] == [first_id, second_id]
    forget(brain, [first_id["event_id"]], conversation="one")
    assert not histories(brain)


@database
@pytest.mark.parametrize("later", [
    "I used chalk for outlining again. Just kidding.",
    "I used chalk for outlining again. Actually I used a marker.",
    "I used chalk for drawing again. The outlining went well.",
    "I used chalk for outlining again. It was the same day as before.",
    "My brother told me I used chalk for outlining again.",
    "I used chalk for reoutlining again. Fine.",
])
def test_an_incidental_repeat_word_cannot_confirm_a_choice(brain, later):
    save(brain, "I picked chalk for outlining.", "one")
    save(brain, later, "two")
    assert not histories(brain)


@database
@pytest.mark.parametrize("first,later", [
    ("I use Zoom for meetings.", "I avoided using Zoom for meetings again."),
    ("I use Zoom for meetings.", "I considered using Zoom for meetings again."),
    ("我用钢笔来写字。", "今天写字我又避免用钢笔。"),
    ("我用钢笔来写字。", "今天写字我又拒绝用钢笔。"),
])
def test_avoidance_and_consideration_are_not_repeated_use(brain, first, later):
    save(brain, first, "one")
    save(brain, later, "two")
    assert not histories(brain) and PATTERN not in block(brain)


@database
@pytest.mark.parametrize("statement", [
    "以后我改用白板来记笔记。", "今后我不再用纸来记笔记。", "我今后改用白板来记笔记。",
    "老师以为我还是用纸来记笔记。", "老师认为我改用白板来记笔记。",
])
def test_future_intentions_and_third_party_beliefs_do_not_change_the_record(brain, statement):
    save(brain, "我用纸来记笔记。", "one")
    save(brain, statement, "two")
    assert not histories(brain)
    assert "earlier report" not in block(brain)


@database
def test_no_cross_project_support_even_with_one_unscoped_source(brain):
    def message(text, project, session):
        payload = {"producer_ref": "test", "source_event_key": uid(), "source_revision": 1, "actor_ref": "user",
                   "actor_role": "user", "event_kind": "message", "content": {"media_type": "text/plain", "text": text},
                   "occurred_time": {"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
                   "interpretation_hint": "unknown", "delivery_state": "received", "parent_source_event_keys": [],
                   "workspace_ref": project}
        return brain.action("observe", {"idempotency_key": uid(), "events": [payload]}, session)["accepted_event_ids"][0]

    alpha = message(FIRST, "Alpha", "one")
    beta = message(SECOND, "Beta", "two")
    unknown = brain.say(FIRST, conversation="three")
    write(brain, FIRST, kind="routine", source_event_ids=[alpha, unknown])
    write(brain, SECOND, kind="routine", source_event_ids=[beta])
    assert not histories(brain) and PATTERN not in block(brain)
