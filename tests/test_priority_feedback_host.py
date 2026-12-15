"""User feedback travels with old decisions, including from a single earlier search hit."""
from contextlib import suppress

import httpx
import pytest
from test_automatic_reports import Handout
from test_compact_return import RankedHits
from test_decision_context import Client
from test_decision_criteria import FIRST, SECOND, prepare, read, report
from test_decision_discovery import discover, index
from test_experience_index import submit
from test_memory_consolidation import _call
from test_note_lineage import forget
from test_prior_experiences import cues, pending
from test_priority_feedback import WORDS, append_feedback, feedback
from test_timeline import brain as brain

from membrain import decision_context, desktop, embedded_database, host, plugin, workspace
from membrain.helpers import uid
from membrain.mcp_server import create_server


@pytest.mark.parametrize("enabled", [False, True])
def test_only_an_advertised_handout_can_return_feedback(enabled):
    client, state = Handout(), {}
    client.offer.update(supports_criteria=True, supports_decision_feedback=enabled)
    client.offer["items"][1]["text"] = WORDS["confirm"]
    first = host.consolidate(client, handed_out=state)
    assert ("experience.feedback" in first["instructions"]) == enabled
    assert WORDS["confirm"] not in str(state)
    claim = dict(root=7, quote=WORDS["confirm"], kind="confirm")
    result = host.consolidate(client, [dict(id=9, cues=["priority"], experience={"feedback": claim})], handed_out=state)
    assert ("experience" in client.written[0]) == enabled and not state
    assert result["indexed"] == 1 and result["linked_feedback"] == [] and result["unconfirmed_feedback"] == [9]
    assert "unconfirmed" in result["note"] and WORDS["confirm"] not in str(result)


@pytest.mark.parametrize("linked", [True, False])
def test_count_timeout_after_write_keeps_the_receipt(linked):
    class UnavailableCount(Handout):
        def pending_message_cues(self, **options):
            if self.written:
                raise httpx.ReadTimeout("count timed out")
            return self.offer

        def write_message_cues(self, items, **options):
            result = super().write_message_cues(items, **options)
            return dict(result, linked_feedback=[9] if linked else [])

    client, state = UnavailableCount(), {}
    client.offer.update(supports_criteria=True, supports_decision_feedback=True)
    client.offer["items"][1]["text"] = WORDS["confirm"]
    host.consolidate(client, handed_out=state)
    claim = dict(root=7, quote=WORDS["confirm"], kind="confirm")
    result = host.consolidate(client, [dict(id=9, cues=["priority"], experience={"feedback": claim})], handed_out=state)
    assert len(client.written) == result["indexed"] == 1 and not state
    assert result["remaining"] is None and "Do not retry" in result["note"]
    assert result["linked_feedback"] == ([9] if linked else [])
    assert result["unconfirmed_feedback"] == ([] if linked else [9])


@pytest.mark.integration
def test_a_reference_to_the_original_task_cannot_block_the_next_correction(brain, monkeypatch):
    ids = prepare(brain)
    monkeypatch.setitem(WORDS, "confirm", "I still prioritize working offline for story drafts.")
    append_feedback(brain, ids, "confirm")
    assert discover(brain)[0]["criterion"]["criterion_state"] == "confirmed"
    append_feedback(brain, ids, "reject")
    view, = read(brain, ids)["decision_criteria"]
    assert view["criterion_state"] == "withdrawn"
    client = RankedHits(brain, monkeypatch)
    for hit in (ids[0], ids[-1]):
        context = client.context([hit])
        assert "rejected inference" in context and "Do not generalize" in context
        assert WORDS["reject"] in context and WORDS["confirm"] in context
        assert client.traces[-1] == ids
    short = client.context(ids[:1], limit=len(context) - 1)
    assert "rejected inference" not in short and "possible shared decision" not in short
    assert client.traces[-1] == ids[:1]


@pytest.mark.integration
def test_a_long_active_group_does_not_push_its_own_root_out_of_the_handout(brain):
    reports = [report(f"tool {n}", f"project {n}", "I needed offline access") for n in range(6)]
    ids = index(brain, reports, [0] * len(reports))
    append_feedback(brain, ids, "limit")
    assert discover(brain)[0]["criterion"]["criterion_state"] == "conditional"
    # Removing a choice also removes the separate interpretation from the feedback cue.
    forget(brain, ids[1:2])
    assert cues(brain)[ids[-1]]["experience"] is None
    assert not discover(brain)


@pytest.mark.integration
@pytest.mark.parametrize("previous", [None, "confirm", "exception"])
def test_a_dormant_priority_can_be_clarified_without_shared_keywords(brain, previous):
    ids = prepare(brain, "exception" if previous == "exception" else None)
    if previous == "confirm":
        append_feedback(brain, ids, "confirm")
    noise = dict(source_revision=1, producer_ref="fixture", actor_role="assistant", actor_ref="assistant",
                 event_kind="message", delivery_state="delivered", interpretation_hint="unknown",
                 occurred_time={"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
                 content={"media_type": "text/plain", "text": "OK."}, parent_source_event_keys=[])
    brain.action("observe", {"idempotency_key": uid(),
                             "events": [dict(noise, source_event_key=uid()) for _ in range(130)]})
    brain.say("Thanks.", conversation="unrelated")
    submit(brain, [], pending(brain)["through_sequence"])
    append_feedback(brain, ids, "limit")
    view = discover(brain)[0]["criterion"]
    assert view["criterion_state"] == "conditional"
    assert [ref["event_id"] for ref in view["sources"]] == ids


@pytest.mark.integration
def test_substrings_cannot_reverse_a_correction_or_discard_its_condition(brain):
    ids = prepare(brain)
    text = "I prefer offline access only while traveling."
    event = brain.say(text, conversation="correction")
    offer = pending(brain)
    root, = [row for row in offer["earlier"] if "reason" in row]
    item = feedback(offer, root, "confirm")
    item["experience"]["feedback"]["quote"] = "I prefer offline access"
    submit(brain, [item], offer["through_sequence"])
    assert not cues(brain)[event]["experience"]
    assert read(brain, ids)["decision_criteria"][0]["criterion_state"] == "recurring"


@pytest.mark.integration
@pytest.mark.parametrize("fault", ["revision", "stance", "shortened", "missing"])
def test_a_feedback_citation_is_required_and_rechecked_at_the_host(brain, fault):
    ids = prepare(brain)
    append_feedback(brain, ids, "replace")
    client = Client(discover(brain))
    result = decision_context.for_host(client, None)["context"]
    assert WORDS["replace"] in result and "Revised priority" in result
    assert result.count(WORDS["replace"]) == 1 and client.trace == ids
    group = client.examples[0]
    ref = group["criterion"]["sources"][-1]
    if fault == "revision":
        ref["revision"] += 1
    elif fault == "stance":
        ref["stance"] = "confirm"
    elif fault == "shortened":
        ref["reason"][1] -= 12
    else:
        group["originals"].pop()
    assert "No complete" in decision_context.for_host(client, None)["context"] and client.trace == []


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_installed_host_can_limit_a_priority_without_a_fictitious_new_activity(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = workspace.label(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            for stage, rows in enumerate([[report(*FIRST), report(*SECOND)], [(WORDS["limit"], {})]]):
                for n, (text, _) in enumerate(rows):
                    session = f"stage-{stage}-{n}"
                    host.prompt_context(directory, session, text, turn_id="turn", workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=project)
                server = create_server(client, directory=directory)
                offer = _call(server, "memory_consolidate", {})
                assert "experience.feedback" in offer["instructions"]
                entries = []
                for m, (text, proposal) in zip(offer["messages"], rows, strict=True):
                    assert m["text"] == text
                    if stage:
                        root, = [r for r in offer["earlier"] if r.get("criterion_root")]
                        assert root["text"] == report(*FIRST)[0]
                        proposal["feedback"] = dict(root=root["id"], quote=text, kind="limit")
                    elif entries:
                        proposal["criterion"]["root"] = entries[0]["id"]
                    entries.append(dict(id=m["id"], cues=["work habits"], experience=proposal))
                result = _call(server, "memory_consolidate", {"cues": entries})
                assert result["experiences_indexed"] == len(entries)
                if stage:
                    assert result["linked_feedback"] == [entries[0]["id"]] and result["unconfirmed_feedback"] == []
                else:
                    assert "linked_feedback" not in result
                block = _call(server, "memory_decisions", {})["context"]
                assert ("Conditional priority" if stage else "Possible tie-breaker") in block
            assert WORDS["limit"] in block and "user feedback" in block
            opening = plugin.session_start({"session_id": "new", "cwd": str(tmp_path)}, directory)
            assert "conditional priority" in opening and WORDS["limit"] in opening
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
