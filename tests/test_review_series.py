"""The host can compare a whole batch to the first original in one review."""
import pytest
from test_activity_semantics import FIRST, SECOND, SWITCH, USE, comparisons
from test_anchor_integrity import LATER, lookup
from test_automatic_reports import automatic_batch
from test_experience_index import batch, observe, submit
from test_note_lineage import forget
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

pytestmark = pytest.mark.integration
REPORTS = [(FIRST, USE), (SECOND, SWITCH), *LATER]


def series(brain, fault=None):
    ids = []
    for n, (text, _) in enumerate(REPORTS):
        fields, session = {}, f"day-{n}"
        if n == len(REPORTS) - 1:
            if fault == "actor":
                fields["actor_ref"] = "another"
            if fault == "project":
                fields["workspace_ref"] = "elsewhere"
            if fault == "conversation":
                session = "day-0"
        ids.append(observe(brain, text, session, **fields))
    items, end = batch(brain, *(fields for _, fields in REPORTS))
    items[0]["experience"]["same_task"] = [row["sequence"] for row in items[:0:-1]]
    return ids, items, end


def test_one_review_reconstructs_a_return_in_source_order_and_withdraws_it_on_erasure(brain):
    ids, items, end = series(brain)
    assert submit(brain, items[::-1], end)["experiences_indexed"] == len(ids)
    change, = comparisons(brain, ids)
    assert change["reviewed_by_host"] and change["possible_state"] == "pattern" and change["resumed"]
    assert [ref["event_id"] for ref in change["sources"]] == ids
    assert [ref["mode"] for ref in change["sources"]] == ["use", "switch", "exception", "stop", "use", "use"]
    assert change["return_evidence"]["earlier"] == items[0]["sequence"]
    assert lookup(brain, ids[2])["experience_context"]["comparison"] == change
    assert not comparisons(brain, ids[:-1])
    assert submit(brain, items, end)["experiences_indexed"] == 0
    brain.say("I used a notebook for weekend chores.", conversation="next")
    anchor, = pending(brain)["anchors"]
    assert anchor["text"] == FIRST
    forget(brain, ids[-1:])
    remaining, = comparisons(brain, ids[:-1])
    assert remaining["possible_state"] == "uncertain" and not remaining.get("resumed")
    forget(brain, ids[1:2])
    assert "experience_context" not in lookup(brain, ids[0])
    assert not pending(brain).get("anchors")


@pytest.mark.parametrize("fault", [
    "duplicate", "self", "bool", "one", "unknown", "missing", "automatic", "invalid", "stale",
    "actor", "project", "conversation", "exception_second", "chain", "overlap", "mixed",
])
def test_malformed_or_ambiguous_group_never_binds_a_partial_history(brain, fault):
    ids, items, end = series(brain, fault)
    members = items[0]["experience"]["same_task"]
    if fault == "duplicate":
        members.append(members[0])
    elif fault == "self":
        members.append(items[0]["sequence"])
    elif fault == "bool":
        members.append(True)
    elif fault == "one":
        members[:] = [items[1]["sequence"]]
    elif fault == "unknown":
        members.append(end + 1)
    elif fault == "missing":
        items.pop()
    elif fault == "automatic":
        items[-1] = automatic_batch(brain)[0][-1]
    elif fault == "invalid":
        items[-1]["experience"]["value"] = "invented"
    elif fault == "stale":
        items[-1]["experience"]["scope_generation"] += 1
    elif fault == "exception_second":
        members.remove(items[1]["sequence"])
    elif fault == "chain":
        items[1]["experience"]["same_task"] = members[:2]
    elif fault == "overlap":
        members.remove(items[1]["sequence"])
        items[1]["experience"]["same_task"] = members[:2]
    elif fault == "mixed":
        items[-1]["experience"]["same_purpose_as"] = items[0]["sequence"]
    assert submit(brain, items, end)["written"] == len(items)
    assert not comparisons(brain, ids)
    for row in cues(brain).values():
        assert {"anchor_proof", "review_pair"}.isdisjoint(row["experience"] or {})
