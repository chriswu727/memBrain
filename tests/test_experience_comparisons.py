"""A possible paraphrase must not change the truth or visibility of either report."""
import os
from pathlib import Path

import pytest
from test_automatic_reports import automatic_batch
from test_experience_index import args, observe, submit
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import experience_comparisons, experience_render, local_embeddings
from membrain.embeddings import EmbeddingResult
from membrain.relationship import add_boundary

MODEL = os.environ.get("MEMBRAIN_TEST_EMBEDDING_MODEL")
database = pytest.mark.integration
LEFT = "我用便签来写购物清单。"
RIGHT = "我用便签来列出要买的东西。"


class Encoder(local_embeddings.LocalEmbeddingProvider):
    """All phrases match. Structural and access checks must still be enforced."""

    def __init__(self):
        self.calls = []
        self._ready = True

    def __call__(self, request):
        self.calls.append(request.texts)
        vector = (1.0,) + (0.0,) * (self.space.dimensions - 1)
        return EmbeddingResult(self.space, (vector,) * len(request.texts), None, "test", 0)


def indexed(brain, phrases, **other):
    ids = [brain.say(phrases[0])]
    for i, text in enumerate(phrases[1:], 2):
        ids.append(observe(brain, text, f"chat{i}", **other))
    assert submit(brain, *automatic_batch(brain))["experiences_indexed"] == len(ids)
    return ids


def page(brain, ids, **limits):
    return brain.timeline(event_ids=ids, experiences=True, **limits)


@pytest.mark.parametrize("left,right", [
    ("recording income", "recording expenses"), ("editing lecture notes", "writing lecture notes"),
    ("tracking expenses", "tracking work expenses"), ("记录家庭开支", "记录公司开支"),
    ("阅读法语课本", "编辑法语课本"), ("working on A1", "working on B2"),
    ("translating English into Spanish", "translating Spanish into English"),
    ("听有声书", "听音乐"), ("collecting old stamps", "collecting postcards"),
])
def test_single_detail_changes_do_not_become_synonyms(left, right):
    assert experience_comparisons._threshold(left, right) is None


@database
@pytest.mark.skipif(not MODEL or not local_embeddings.runtime_available(), reason="local embedding fixture needed")
@pytest.mark.parametrize("second,state", [
    (RIGHT, "pattern"), ("我改用白板来列出要买的东西。", "changed"),
    ("我停用便签来列出要买的东西。", "stopped"), ("我用白板来列出要买的东西。", "uncertain"),
])
def test_real_local_model_compares_only_the_purposes(brain, second, state):
    ids = indexed(brain, [LEFT, second])
    assert "experience_comparisons" not in page(brain, ids)
    with local_embeddings.LocalEmbeddingProvider(local_embeddings.installed(Path(MODEL))) as provider:
        brain.service.embedding_provider = provider
        result = page(brain, ids)
    assert "experience_histories" not in result
    comparison, = result["experience_comparisons"]
    assert "state" not in comparison and comparison["possible_state"] == state
    assert [item["event_id"] for item in comparison["sources"]] == ids
    items = {item["event_id"]: item for item in result["items"]}
    ordered = [(items[key], "- [user] " + items[key]["text"], "") for key in ids]
    notice, marked = experience_render.annotate([comparison], ordered, items, 500)
    assert "If the purposes match" in notice and "Current choice unconfirmed" in notice
    assert "E1" in marked[0] and "E2" in marked[1]
    assert not experience_render.annotate([comparison], ordered, items, 5)[0]
    assert not experience_render.annotate([comparison], ordered, {ids[0]: items[ids[0]]}, 500)[0]


@database
@pytest.mark.parametrize("reason", ["different_actor", "project", "boundary", "erase", "sensitive",
                                   "partial", "truncated", "hidden_member", "recent_counterexample"])
def test_veto_or_incomplete_evidence_never_reaches_encoder(brain, reason):
    fields = {"different_actor": {"actor_ref": "someone"}, "project": {"workspace_ref": "other"}}.get(reason, {})
    texts = [LEFT, RIGHT]
    if reason == "hidden_member":
        texts.append("我停用便签来列出要买的东西。")
    ids = indexed(brain, texts, **fields)
    if reason == "boundary":
        add_boundary(*args(brain), "购物清单")
    elif reason == "erase":
        forget(brain, ids[:1], mode="erase_content")
    elif reason == "sensitive":
        write(brain, LEFT, source_event_ids=ids[:1], sensitive=True)
    elif reason == "recent_counterexample":
        brain.say("我停用便签来写购物清单。", conversation="later")
    brain.service.embedding_provider = encoder = Encoder()
    limits = {"truncated": {"max_item_characters": 5}, "partial": {"limit": 1}}.get(reason, {})
    result = page(brain, ids[:2], **limits)
    assert "experience_comparisons" not in result and not encoder.calls


@database
def test_no_transitive_merge_and_no_encoding_of_tools_users_or_context(brain):
    ids = indexed(brain, [LEFT, RIGHT, "我用便签来汇总采购需求。"])
    brain.service.embedding_provider = encoder = Encoder()
    result = page(brain, ids)
    assert len(encoder.calls) == 1
    assert set(encoder.calls[0]) == {"写购物清单", "列出要买的东西", "汇总采购需求"}
    assert "experience_comparisons" not in result


@database
def test_model_failure_preserves_literal_history_and_raw_messages(brain):
    class Offline(Encoder):
        def __call__(self, request):
            self.calls.append(request.texts)
            raise RuntimeError("unavailable")

    ids = indexed(brain, [LEFT, RIGHT, LEFT])
    brain.service.embedding_provider = encoder = Offline()
    result = page(brain, ids)
    assert encoder.calls and "experience_comparisons" not in result
    assert result["experience_histories"][0]["state"] == "pattern"
    assert {item["event_id"] for item in result["items"]} == set(ids)


@database
def test_same_object_does_not_make_recording_and_editing_the_same_activity(brain):
    ids = indexed(brain, ["I recorded interviews with Studio.", "I edited interviews with Studio."])
    response = page(brain, ids)
    assert "experience_histories" not in response and "experience_comparisons" not in response
