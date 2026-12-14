"""Actor, factuality and provenance checks on the optional activity path."""
from pathlib import Path

import pytest
from test_activity_semantics import LEFT, RIGHT, semantic_batch
from test_activity_semantics import encoder as encoder
from test_activity_semantics import infer as infer
from test_experience_comparisons import MODEL
from test_experience_index import histories, submit
from test_timeline import brain as brain

from membrain import activity_semantics as reader
from membrain import local_embeddings


def test_reader_rejects_mismatched_weights(monkeypatch):
    pytest.importorskip("numpy")
    reader._weights.cache_clear()
    with monkeypatch.context() as mismatch:
        mismatch.setattr(reader, "VERSION", 4)
        with pytest.raises(ValueError, match="version"):
            reader._weights()
    assert len(reader._weights()[0]) == 2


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
def test_local_reader_checks_the_actor_and_whether_the_report_happened():
    with local_embeddings.LocalEmbeddingProvider(local_embeddings.installed(Path(MODEL))) as provider:
        assert provider.warm_up()
        first = "The paper arrived. I used chalk for lettering."
        assert not reader.infer(provider, first)
        provider.activity_inference = True
        assert reader.infer(provider, first) == dict(purpose="lettering", action="used", value="chalk", mode="use")
        assert reader.infer(provider, "My neighbor said she used chalk for lettering.") is None
        assert reader.infer(provider, "I used chalk for lettering. I was just making that up.") is None
        assert reader.infer(provider, "我只是想用刻刀来雕刻竹简。") is None
        assert reader.infer(provider, "我用刻刀来雕刻竹简。") == dict(purpose="雕刻竹简", action="用", value="刻刀", mode="use")
