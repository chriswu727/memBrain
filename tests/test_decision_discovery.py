"""Decision discovery never needs an old search hit and must keep all qualifying evidence."""
import pytest
from test_decision_criteria import FIRST, OTHER, SECOND, prepare, read, report
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_prior_experiences import cues
from test_timeline import brain as brain

from membrain.helpers import DomainError, Principal, uid
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration


def discover(brain, workspace=None):
    return brain.service.decision_examples(brain.principal, brain.brain, workspace=workspace)["examples"]


def index(brain, reports, roots, **scope):
    ids = [observe(brain, text, uid(), **scope) for text, _ in reports]
    items, end = batch(brain, *(proposal for _, proposal in reports))
    for n, root in enumerate(roots):
        if root != n:
            items[n]["experience"]["criterion"]["root"] = items[root]["sequence"]
    assert submit(brain, items[::-1], end)["experiences_indexed"] == len(ids)
    return ids


def sources(example):
    return [ref["event_id"] for ref in example["criterion"]["sources"]]


@pytest.mark.parametrize("stance", [None, "counter", "exception"])
def test_matches_the_full_timeline_after_unrelated_traffic(brain, stance):
    ids = prepare(brain, stance)
    noise = {"source_revision": 1, "producer_ref": "timeline-test", "actor_role": "assistant",
             "actor_ref": "assistant", "event_kind": "message", "delivery_state": "delivered",
             "content": {"media_type": "text/plain", "text": "OK."}, "interpretation_hint": "unknown",
             "occurred_time": {"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
             "parent_source_event_keys": []}
    brain.action("observe", {"idempotency_key": uid(),
                             "events": [dict(noise, source_event_key=uid()) for _ in range(130)]})
    page = read(brain, ids)
    example, = discover(brain)
    assert [example["criterion"]] == page["decision_criteria"]
    assert sources(example) == ids
    expected = {row["event_id"]: row["text"] for row in page["items"]}
    assert len(example["originals"]) == len(ids)
    assert {row["event_id"]: row["text"] for row in example["originals"]} == expected


def test_recency_uses_last_event_and_never_interleaves_witnesses_or_counts_a_singleton(brain):
    reports = [report(f"tool {n}", f"project {n}", "I needed portability") for n in range(9)]
    ids = index(brain, reports, [0, 1, 2, 3, 3, 2, 1, 0, 8])
    examples = discover(brain)
    assert [sources(item) for item in examples] == [[ids[n], ids[7 - n]] for n in range(3)]
    for item in examples:
        assert {row["event_id"] for row in item["originals"]} == set(sources(item))


@pytest.mark.parametrize("size", [8, 9])
def test_report_limit_never_discards_the_last_counterexample(brain, size):
    reports = [report(f"tool {n}", f"project {n}", "I needed offline access") for n in range(size - 1)]
    ids = index(brain, [*reports, report(*OTHER, "counter")], [0] * size)
    assert all(cues_row["experience"].get("criterion_key") for cues_row in cues(brain).values())
    if size == 9:
        assert not discover(brain)
    else:
        example, = discover(brain)
        assert sources(example) == ids and example["criterion"]["criterion_state"] == "mixed"


@pytest.mark.parametrize("block", ["erase_content", "suppress_recall", "boundary", "sensitive", "correction", "stale"])
def test_unavailable_counterexample_never_leaves_an_unqualified_priority(brain, block):
    ids = prepare(brain, "counter")
    assert sources(discover(brain)[0]) == ids
    if block == "boundary":
        add_boundary(*args(brain), "sharing diagrams")
    elif block == "sensitive":
        write(brain, "Private collaboration.", source_event_ids=ids[-1:], sensitive=True)
    elif block == "correction":
        old = write(brain, "I shared a diagram.", source_event_ids=ids[-1:])
        change = brain.say("That was my colleague's diagram.", conversation="correction")
        write(brain, "The colleague shared a diagram.", source_event_ids=[change], replaces=[old["note_id"]])
    elif block == "stale":
        with brain.service.database.transaction(brain.principal) as conn:
            conn.execute("UPDATE memory_message_cues SET event_revision=event_revision+1 "
                         "WHERE brain_id=%s AND event_id=%s", (brain.brain, ids[-1]))
    else:
        forget(brain, ids[-1:], mode=block)
    assert not discover(brain)


def test_project_actor_and_owner_are_exact_even_with_identical_decisions(brain):
    personal = prepare(brain)
    reports = [report(*FIRST), report(*SECOND)]
    work = index(brain, reports, [0, 0], workspace_ref="Atlas")
    other = index(brain, reports, [0, 0], workspace_ref="Atlas", actor_ref="colleague")
    assert read(brain, other)["decision_criteria"]
    assert [sources(item) for item in discover(brain)] == [personal]
    assert [sources(item) for item in discover(brain, "Atlas")] == [work]
    assert not discover(brain, "atlas")
    for stranger in (Principal(uid(), brain.principal.principal_id), Principal(brain.principal.tenant_id, uid())):
        with pytest.raises(DomainError):
            brain.service.decision_examples(stranger, brain.brain, workspace="Atlas")


def test_another_branch_with_its_own_valid_criterion_is_not_a_source(brain, monkeypatch):
    main = prepare(brain)
    handle = brain.service.handle

    def on_side_branch(principal, request):
        request["target"]["branch_ref"] = "side"
        return handle(principal, request)

    monkeypatch.setattr(brain.service, "handle", on_side_branch)
    side = index(brain, [report(*FIRST), report(*SECOND)], [0, 0])
    assert read(brain, side)["decision_criteria"]
    assert [sources(item) for item in discover(brain)] == [main]
