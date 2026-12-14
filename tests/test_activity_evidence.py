"""Actor, factuality, provenance and ambiguity checks on the optional activity path."""
from pathlib import Path

import pytest
from test_activity_semantics import LEFT, RIGHT, semantic_batch
from test_activity_semantics import encoder as encoder
from test_activity_semantics import infer as infer
from test_experience_comparisons import MODEL, Encoder
from test_experience_index import histories, submit
from test_timeline import brain as brain

from membrain import activity_semantics as reader
from membrain import experience_comparisons as comparison
from membrain import local_embeddings


def candidates(*purposes):
    return {i: ("scope", purpose, ()) for i, purpose in enumerate(purposes)}


def test_components_cannot_disambiguate_three_matching_purposes():
    provider = Encoder()
    provider.activity_inference = True
    groups = candidates("writing shopping lists", "listing grocery needs", "planning weekly groceries")
    assert not comparison.pairs(provider, groups)
    assert len(provider.calls) == 1


def test_failed_component_check_abstains_without_repeating_the_request():
    class Broken(Encoder):
        def __call__(self, request):
            if self.calls:
                self.calls.append(request.texts)
                raise RuntimeError("offline")
            return super().__call__(request)

    provider = Broken()
    provider.activity_inference = True
    groups = candidates("writing shopping lists", "listing grocery needs")
    assert not comparison.pairs(provider, groups)
    assert len(provider.calls) == 2
    assert set(provider.calls[-1]) == {"writing", "shopping", "lists", "listing", "grocery", "needs"}


def test_component_budget_is_checked_before_the_second_query():
    provider = Encoder()
    provider.activity_inference = True
    groups = candidates("清" * 33, "检" * 33)
    assert not comparison.pairs(provider, groups)
    assert len(provider.calls) == 1


@pytest.mark.integration
def test_mixed_versions_keep_their_original_sources_on_read(brain, infer, monkeypatch):
    first = brain.say(LEFT)
    with monkeypatch.context() as old:
        old.setattr(reader, "VERSION", 2)
        assert submit(brain, *semantic_batch(brain))["experiences_indexed"] == 1
    second = brain.say(RIGHT, conversation="next")
    assert submit(brain, *semantic_batch(brain))["experiences_indexed"] == 1
    infer.reset_mock()
    history, = histories(brain, [first, second])
    assert history["state"] == "pattern"
    assert [r["reader_version"] for r in history["sources"]] == [2, 3]
    assert all(r["automatic"] and r["semantic"] for r in history["sources"])
    infer.assert_not_called()


@pytest.mark.skipif(not MODEL or not local_embeddings.runtime_available(), reason="local E5 fixture needed")
def test_local_reader_and_relationship_veto():
    with local_embeddings.LocalEmbeddingProvider(local_embeddings.installed(Path(MODEL))) as provider:
        assert provider.warm_up()
        first = "The paper arrived. I used chalk for lettering."
        similar = candidates("measuring water for the seedlings", "measuring water falling on the seedlings")
        assert not reader.infer(provider, first)
        assert comparison.pairs(provider, similar) == [(0, 1)]
        provider.activity_inference = True
        assert reader.infer(provider, first) == dict(purpose="lettering", action="used", value="chalk", mode="use")
        assert reader.infer(provider, "My neighbor said she used chalk for lettering.") is None
        assert reader.infer(provider, "I used chalk for lettering. I was just making that up.") is None
        assert reader.infer(provider, "我只是想用刻刀来雕刻竹简。") is None
        assert reader.infer(provider, "我用刻刀来雕刻竹简。") == dict(purpose="雕刻竹简", action="用", value="刻刀", mode="use")
        assert not comparison.pairs(provider, similar)
        assert comparison.pairs(provider, candidates("写购物清单", "列出要买的东西")) == [(0, 1)]
