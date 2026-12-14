"""A cross-language history must keep each later judgment tied to its original report."""
import pytest
from test_activity_semantics import FIRST, USE, comparisons, pair
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_prior_experiences import pending
from test_timeline import brain as brain

from membrain import message_cues
from membrain.helpers import uid
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

LATER = [
    ("Just this once I used paper for shopping reminders.",
     dict(USE, purpose="shopping reminders", value="paper", mode="exception")),
    ("我停用白板来写采购清单。", dict(action="停用", mode="stop", purpose="写采购清单", value="白板")),
    ("I used sticky notes for supermarket errands.", dict(USE, purpose="supermarket errands")),
    ("For shopping checklists, I used sticky notes again.", dict(USE, purpose="shopping checklists")),
]


def start(brain):
    ids, items, end = pair(brain)
    assert submit(brain, items, end)["experiences_indexed"] == 2
    return ids, items[0]["sequence"]


def link(brain, root):
    anchor, = pending(brain)["anchors"]
    assert anchor["sequence"] == root and anchor["text"] == FIRST and anchor["recorded_at"]
    return dict(same_purpose_as=root, prior_source=anchor["prior_source"])


def extend(brain, ids, root, report):
    text, fields = report
    ids.append(brain.say(text, conversation=f"day-{len(ids)}"))
    items, end = batch(brain, dict(fields, **link(brain, root)))
    assert submit(brain, items, end)["experiences_indexed"] == 1
    assert submit(brain, items, end)["experiences_indexed"] == 0


def lookup(brain, hit, **options):
    return brain.timeline(event_ids=[hit], experiences=True, experience_context=True, **options)


@pytest.mark.parametrize("repeat", [False, True])
def test_each_review_compares_to_the_first_report_even_after_an_exception(brain, repeat):
    ids, root = start(brain)
    for report in LATER[:-1]:
        extend(brain, ids, root, report)
    tentative, = comparisons(brain, ids)
    assert tentative["possible_state"] == "uncertain" and not tentative.get("resumed")
    last = ("For supermarket errands, I used sticky notes again.", LATER[2][1]) if repeat else LATER[-1]
    extend(brain, ids, root, last)
    change, = brain.timeline(event_ids=ids[::-1], experiences=True)["experience_comparisons"]
    assert change["reviewed_by_host"] and change["possible_state"] == "pattern" and change["resumed"]
    assert [ref["event_id"] for ref in change["sources"]] == ids
    assert [ref["mode"] for ref in change["sources"]] == ["use", "switch", "exception", "stop", "use", "use"]
    assert change["return_evidence"]["earlier"] == root
    assert not comparisons(brain, ids[:2])  # A partial selection cannot resurrect a stale switch.
    for hit in (ids[0], ids[2], ids[-1]):
        context = lookup(brain, hit, limit=6)["experience_context"]
        assert context["comparison"] == change
        assert [item["event_id"] for item in context["originals"]] == [key for key in ids if key != hit]
        assert "experience_context" not in lookup(brain, hit, limit=5)
    forget(brain, ids[-1:])
    assert comparisons(brain, ids[:-1]) == [tentative]


def test_loss_of_second_source_or_invalid_member_proof_never_exposes_a_partial_comparison(brain):
    ids, root = start(brain)
    for report in LATER:
        extend(brain, ids, root, report)
    with brain.service.database.transaction(brain.principal) as conn:
        conn.execute("UPDATE memory_message_cues SET experience=experience || %s::jsonb "
                     "WHERE brain_id=%s AND event_id=%s", ('{"anchor_proof":"invalid"}', brain.brain, ids[2]))
    assert not comparisons(brain, ids)
    assert "experience_context" not in lookup(brain, ids[0])
    forget(brain, ids[2:3])
    assert comparisons(brain, ids)[0]["resumed"]
    forget(brain, ids[1:2])
    assert not comparisons(brain, ids)
    assert "experience_context" not in lookup(brain, ids[-1])


def test_review_survives_a_long_gap_and_an_unsubmitted_pending_mention(brain):
    ids, root = start(brain)
    noise = {"source_revision": 1, "producer_ref": "timeline-test", "actor_role": "assistant",
             "actor_ref": "assistant", "event_kind": "message", "delivery_state": "delivered",
             "content": {"media_type": "text/plain", "text": "OK."}, "interpretation_hint": "unknown",
             "occurred_time": {"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
             "parent_source_event_keys": []}
    brain.action("observe", {"idempotency_key": uid(),
                             "events": [dict(noise, source_event_key=uid()) for _ in range(130)]})
    brain.say("Thanks.", conversation="unrelated")
    through = pending(brain)["through_sequence"]
    assert through - root > 128
    submit(brain, [], through)
    ids.append(brain.say(LATER[1][0], conversation="stop"))
    mention = brain.say("The grocery lists are on the counter.", conversation="extra")
    items, end = batch(brain, dict(LATER[1][1], **link(brain, root)), USE)
    submit(brain, items[:1], end)
    assert not comparisons(brain, ids)  # The surviving mention still vetoes any projection.
    forget(brain, [mention])
    assert comparisons(brain, ids)[0]["possible_state"] == "stopped"


def test_large_batch_crossing_context_bound_does_not_preserve_a_stale_prefix(brain):
    ids, root = start(brain)
    for i in range(13):
        ids.append(brain.say(LATER[0][0], conversation=f"once-{i}"))
    request = link(brain, root)
    submit(brain, *batch(brain, *[dict(LATER[0][1], **request) for _ in range(13)]))
    assert len(lookup(brain, ids[1])["experience_context"]["originals"]) == 14
    ids.append(brain.say(LATER[0][0], conversation="last exception"))
    ids.append(brain.say(LATER[1][0], conversation="stop"))
    request = link(brain, root)
    submit(brain, *batch(brain, dict(LATER[0][1], **request), dict(LATER[1][1], **request)))
    assert "experience_context" not in lookup(brain, ids[0], limit=20)
    assert not comparisons(brain, ids[:-2])
    assert comparisons(brain, ids)[0]["possible_state"] == "stopped"


@pytest.mark.parametrize("fault", ["second", "latest", "forged", "stale", "missing"])
def test_invalid_link_cannot_extend_a_history_even_when_new_report_is_valid(brain, fault):
    ids, root = start(brain)
    ids.append(brain.say(LATER[0][0], conversation="once"))
    prior = link(brain, root)
    submit(brain, *batch(brain, dict(LATER[0][1], **prior)))
    existing, = comparisons(brain, ids)
    assert len(existing["sources"]) == 3
    ids.append(brain.say(LATER[1][0], conversation="stop"))
    request = link(brain, root)
    assert request["prior_source"] != prior["prior_source"]
    if fault in ("second", "latest"):
        request["same_purpose_as"] = existing["sources"][1 if fault == "second" else -1]["sequence"]
    elif fault == "forged":
        request["prior_source"] = "0" * 64
    elif fault == "stale":
        request = prior
    else:
        del request["prior_source"]
    assert submit(brain, *batch(brain, dict(LATER[1][1], **request)))["experiences_indexed"] == 1
    assert comparisons(brain, ids) == [existing]
    assert "experience_context" not in lookup(brain, ids[-1])


@pytest.mark.parametrize("fields", [{"actor_ref": "another"}, {"workspace_ref": "elsewhere"}])
def test_the_original_never_reaches_a_different_scope(brain, fields):
    ids, root = start(brain)
    observe(brain, LATER[0][0], "other", **fields)
    offer = pending(brain)
    assert not offer.get("anchors") and FIRST not in str(offer)
    assert comparisons(brain, ids)[0]["sources"][0]["sequence"] == root


@pytest.mark.parametrize("change", ["erase", "correct", "boundary"])
def test_withdrawal_during_preparation_vetoes_the_anchor_on_both_paths(brain, monkeypatch, change):
    ids, root = start(brain)
    extend(brain, ids, root, LATER[0])
    ids.append(brain.say(LATER[1][0], conversation="stop"))
    items, end = batch(brain, dict(LATER[1][1], **link(brain, root)))

    def withdraw(service, texts):
        if change == "erase":
            forget(brain, ids[:1])
        elif change == "correct":
            old = write(brain, FIRST, source_event_ids=ids[:1])
            correction = brain.say("Correction. Those were my roommate's.", conversation="update")
            write(brain, "The roommate used sticky notes.", source_event_ids=[correction], replaces=[old["note_id"]])
        else:
            add_boundary(*args(brain), "sticky notes")

    monkeypatch.setattr(message_cues, "_vectors", withdraw)
    submit(brain, items, end)
    assert not comparisons(brain, ids)
    assert all("experience_context" not in lookup(brain, hit) for hit in ids[1:])
    brain.say("Please check the kitchen.", conversation="next")
    assert FIRST not in str(pending(brain))
