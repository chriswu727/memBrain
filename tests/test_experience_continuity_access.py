"""Recover an entire reviewed change without expanding the user's explicit timeline selection."""
import pytest
from test_automatic_reports import automatic_batch
from test_experience_index import FIRST, SECOND, USE, args, histories, index, observe, submit
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import message_cues
from membrain.helpers import DomainError, Principal, uid
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

SWITCH = "I switched to chalk for figure drawing."
EXCEPTION = "Just this once I used ink for figure drawing."
STOP = "I stopped using chalk for figure drawing."
TEXTS = [FIRST, SWITCH, EXCEPTION, STOP, FIRST, SECOND]
CHOICES = [
    USE, dict(USE, action="switched to", value="chalk", mode="switch"),
    dict(USE, value="ink", mode="exception"),
    dict(USE, action="stopped using", value="chalk", mode="stop"), USE, USE,
]


def reviewed(brain):
    ids = [brain.say(text, conversation=f"day-{n}") for n, text in enumerate(TEXTS)]
    index(brain, *CHOICES)
    return ids


def lookup(brain, *hits, **options):
    return brain.timeline(event_ids=hits, experiences=True, experience_context=True, **options)


def test_an_old_or_partial_hit_recovers_the_same_evidence_as_a_complete_read(brain):
    ids = reviewed(brain)
    full, = histories(brain, ids)
    assert (full["state"], full["conversations"], full["resumed"]) == ("pattern", 2, True)
    assert [source["event_id"] for source in full["sources"]] == ids
    assert [source["mode"] for source in full["sources"]] == [c["mode"] for c in CHOICES]
    total = sum(map(len, TEXTS))
    for hits in (ids[:1], ids[-1:], [ids[4], ids[1]]):
        plain = brain.timeline(event_ids=hits, experiences=True)
        assert "experience_context" not in plain and "experience_histories" not in plain
        page = lookup(brain, *hits, limit=len(ids), max_characters=total)
        assert page["items"] == plain["items"] and page["characters"] == total
        context = page["experience_context"]
        assert context["history"] == full
        extras = [(item["event_id"], item["text"]) for item in context["originals"]]
        assert extras == [(key, text) for key, text in zip(ids, TEXTS, strict=True) if key not in hits]
    assert "experience_context" not in lookup(brain, *ids)
    assert "experience_context" not in brain.timeline(event_ids=ids[:1], experience_context=True)
    for options in ({"limit": 5}, {"max_characters": total - 1}, {"max_item_characters": len(FIRST)},
                    {"conversation_id": "day-0"}, {"exclude_conversation": "day-2"},
                    {"before_sequence": full["sources"][3]["sequence"]}, {"erasure": True}):
        assert "experience_context" not in lookup(brain, ids[0], **options)


@pytest.mark.parametrize("veto", ["correction", "sensitive", "boundary", "missing", "automatic", "unreviewed"])
def test_a_single_ineligible_source_cannot_be_skipped_to_complete_a_history(brain, veto):
    ids = reviewed(brain)
    assert "experience_context" in lookup(brain, ids[0])
    if veto == "correction":
        old = write(brain, STOP, source_event_ids=[ids[3]])
        corrected = brain.say("That was my classmate.", conversation="update")
        write(brain, "The classmate stopped.", source_event_ids=[corrected], replaces=[old["note_id"]])
    elif veto == "sensitive":
        write(brain, EXCEPTION, source_event_ids=[ids[2]], sensitive=True)
    elif veto == "boundary":
        add_boundary(*args(brain), "ink")
    elif veto == "missing":
        message_cues.write(*args(brain), [{"event_id": ids[3], "cues": []}])
    elif veto == "automatic":
        brain.say(FIRST, conversation="literal")
        assert submit(brain, *automatic_batch(brain))["experiences_indexed"] == 1
    else:
        brain.say("I switched to pens for figure drawing.", conversation="pending")
    assert "experience_context" not in lookup(brain, ids[0])


@pytest.mark.parametrize("mode", ["erase_content", "suppress_recall"])
def test_withdrawing_one_return_report_removes_its_support_immediately(brain, mode):
    ids = reviewed(brain)
    assert lookup(brain, ids[0])["experience_context"]["history"]["state"] == "pattern"
    forget(brain, ids[-1:], mode=mode)
    after, = histories(brain, ids[:-1])
    assert after["state"] == "uncertain" and not after.get("resumed") and "return_evidence" not in after
    page = lookup(brain, ids[0])
    assert ids[-1] not in str(page) and SECOND not in str(page)
    if "experience_context" in page:
        assert page["experience_context"]["history"] == after


def test_a_matching_purpose_in_another_project_or_account_cannot_extend_the_history(brain):
    ids = reviewed(brain)
    other = observe(brain, "I switched to pens for figure drawing.", "remote", workspace_ref="outside")
    index(brain, dict(USE, action="switched to", value="pens", mode="switch"))
    page = lookup(brain, ids[0])
    assert other not in str(page) and "I switched to pens" not in str(page)
    assert [ref["event_id"] for ref in page["experience_context"]["history"]["sources"]] == ids
    with pytest.raises(DomainError):
        brain.service.timeline(Principal(brain.principal.tenant_id, uid()), brain.brain,
                               event_ids=ids[:1], experiences=True, experience_context=True)


def test_the_eight_report_bound_never_truncates_a_longer_history(brain):
    ids = reviewed(brain)
    for n in range(2):
        ids.append(brain.say(FIRST, conversation=f"repeat-{n}"))
    index(brain, USE, USE)
    assert len(lookup(brain, ids[0])["experience_context"]["originals"]) == 7
    ids.append(brain.say(FIRST, conversation="latest"))
    index(brain, USE)
    assert histories(brain, ids)[0]["resumed"]
    assert "experience_context" not in lookup(brain, ids[0])
    assert "experience_context" not in lookup(brain, ids[0], ids[-1])
