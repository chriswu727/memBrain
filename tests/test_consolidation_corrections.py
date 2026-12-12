"""Corrections stop fresh cue indexing without erasing earlier records or their historical cues."""
import pytest
from test_message_cues import Meaning
from test_note_lineage import messages, write
from test_timeline import brain as brain

from membrain import host, message_cues

pytestmark = pytest.mark.integration

OLD = "I use PostgreSQL for the whole project."
NEW = "Correction: SQLite locally, PostgreSQL on the server."
OTHER = "I joined a pottery class."


class Client:
    """Use the host's two-call workflow against the service without an HTTP process."""

    def __init__(self, brain):
        self.args = brain.service, brain.principal, brain.brain

    def relationship_boundaries(self):
        return {"boundaries": []}

    def pending_message_cues(self, **options):
        return message_cues.pending(*self.args, **options)

    def write_message_cues(self, items, **options):
        return message_cues.write(*self.args, items, **options)


def correct(brain, old):
    first = write(brain, "PostgreSQL throughout.", source_event_ids=[old])
    new = brain.say(NEW)
    write(brain, "SQLite locally.", source_event_ids=[new], replaces=[first["note_id"]])
    return new


def cues(brain):
    with brain.service.database.transaction(brain.principal) as conn:
        return conn.execute("SELECT event_id,cue_text,embedding::text AS vector FROM memory_message_cues "
                            "WHERE brain_id=%s ORDER BY event_id", (brain.brain,)).fetchall()


@pytest.mark.parametrize("limit", [1, 40])
def test_a_correction_skips_the_old_message_even_when_it_fills_the_batch(brain, monkeypatch, limit):
    monkeypatch.setattr(host, "CONSOLIDATION_MESSAGES", limit)
    client = Client(brain)
    old = brain.say(OLD)
    new = correct(brain, old)
    pending = client.pending_message_cues(limit=limit)
    assert pending["remaining"] == 2 and OLD not in str(pending)
    if limit == 1:
        assert pending["items"] == [] and pending["through_sequence"] == messages(brain)[old]["sequence"]

    batch = host.consolidate(client)
    assert [item["text"] for item in batch["messages"]] == [NEW]
    saved = host.consolidate(client, [{"id": batch["messages"][0]["id"], "cues": ["project databases"]}],
                             batch["reviewed_through"])
    assert (saved["indexed"], saved["skipped"], saved["remaining"]) == (1, 0, 0)
    assert [row["event_id"] for row in cues(brain)] == [new]
    assert messages(brain)[old]["text"] == OLD


def test_correction_after_handoff_preserves_the_next_vector_and_the_next_batch(brain):
    client = Client(brain)
    old = brain.say(OLD)
    other = brain.say(OTHER)
    batch = client.pending_message_cues()
    assert [item["event_id"] for item in batch["items"]] == [old, other]
    new = correct(brain, old)
    brain.service.embedding_provider = Meaning()
    # Explicit ID lookup precedes sequence lookup, so the skipped cue occupies the first vector slot.
    through = batch["through_sequence"]
    saved = client.write_message_cues([
        {"event_id": old, "cues": ["project databases"]},
        {"sequence": through, "cues": ["user hobbies"]},
    ], model_version="host-agent", reviewed_through_sequence=through)
    assert saved == {"written": 1, "skipped": 1, "embedded": 1, "reviewed_through_sequence": through}
    assert cues(brain) == [{"event_id": other, "cue_text": "user hobbies", "vector": "[1,0,0]"}]
    assert [item["event_id"] for item in client.pending_message_cues()["items"]] == [new]


def test_rewording_without_a_new_source_keeps_the_original_eligible(brain):
    original = brain.say(OTHER)
    first = write(brain, "Trying pottery.", source_event_ids=[original])
    write(brain, "Taking a pottery class.", replaces=[first["note_id"]])
    client = Client(brain)
    handed_out = {}
    batch = host.consolidate(client, handed_out=handed_out)
    assert [item["text"] for item in batch["messages"]] == [OTHER]
    saved = host.consolidate(client, [{"id": batch["messages"][0]["id"], "cues": ["user hobbies"]}],
                             handed_out=handed_out)
    assert saved["indexed"] == 1 and saved["remaining"] == 0


def test_stale_review_cannot_replace_or_clear_a_cue_already_used_for_history(brain):
    client = Client(brain)
    original = brain.say(OLD)
    through = client.pending_message_cues()["through_sequence"]
    client.write_message_cues([{"event_id": original, "cues": ["original database plan"]}])
    correct(brain, original)
    for phrases in (["current database plan"], []):
        saved = client.write_message_cues([{"sequence": through, "cues": phrases}],
                                          reviewed_through_sequence=through)
        assert saved["written"] == 0 and saved["skipped"] == 1
        assert cues(brain) == [{"event_id": original, "cue_text": "original database plan", "vector": None}]
