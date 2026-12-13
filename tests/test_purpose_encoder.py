"""A local entailment check and retrieval similarity must both support a possible match."""
import hashlib
import math
import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_experience_comparisons import LEFT, RIGHT, Encoder, indexed, page
from test_experience_index import args
from test_note_lineage import forget
from test_timeline import brain as brain

from membrain import experience_comparisons, local_embeddings, purpose_assets
from membrain.relationship import add_boundary

E5 = os.environ.get("MEMBRAIN_TEST_EMBEDDING_MODEL")
PURPOSE = os.environ.get("MEMBRAIN_TEST_PURPOSE_MODEL")
ENGLISH = ("going for a walk", "taking a walk")
CHINESE = ("写购物清单", "列出要买的东西")


def groups(*purposes):
    scope = ("user", "project", "main")
    return {i: (scope, phrase, []) for i, phrase in enumerate(purposes)}


@pytest.fixture
def provider(monkeypatch):
    # E5 alone would accept every pair. It must never override a failed entailment check.
    provider = Encoder()
    monkeypatch.setattr(provider, "purpose_encoder", Mock(return_value=5.0), raising=False)
    return provider


def test_constructor_does_not_auto_enable_nearby_assets(tmp_path, monkeypatch):
    directory = local_embeddings.model_directory(tmp_path)
    neighbor = directory / purpose_assets.PURPOSE_SUBDIR
    neighbor.mkdir(parents=True)
    contents = b"verified fixture"
    files = {}
    for name, (remote, _, _) in purpose_assets.FILES.items():
        (neighbor / name).write_bytes(contents)
        files[name] = (remote, len(contents), hashlib.sha256(contents).hexdigest())
    monkeypatch.setattr(purpose_assets, "FILES", files)
    purpose_assets.verify(neighbor)
    with local_embeddings.LocalEmbeddingProvider(directory) as ordinary:
        assert ordinary.purpose_encoder is None
    with local_embeddings.LocalEmbeddingProvider(directory, purpose_directory=neighbor) as enabled:
        assert callable(enabled.purpose_encoder)


@pytest.mark.parametrize("phrases", [CHINESE, ENGLISH])
def test_comparison_passes_only_the_purposes_to_both_models(provider, phrases):
    assert experience_comparisons.pairs(provider, groups(*phrases)) == [(0, 1)]
    provider.purpose_encoder.assert_called_once()
    assert sorted(provider.purpose_encoder.call_args.args) == sorted(phrases)
    texts, = provider.calls
    assert sorted(texts) == sorted(phrases)


@pytest.mark.parametrize("left,right", [
    ("watching birds", "watching whales"),
    ("整理邮票", "整理照片"),
    ("converting euros into yen", "converting yen into euros"),
    ("从北门到南门", "从南门到北门"),
    ("learning english", "学习英语"),
    ("把英语译成中文", "translating chinese into english"),
])
def test_detail_direction_or_script_veto_precedes_both_models(provider, left, right):
    assert not experience_comparisons.pairs(provider, groups(left, right))
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


def test_ten_eligible_pairs_from_five_purposes_exceed_the_inference_budget(provider):
    phrases = ("reading novels", "baking bread", "watching birds", "playing chess", "growing roses")
    assert not experience_comparisons.pairs(provider, groups(*phrases))
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


def test_only_an_isolated_pair_survives_multiple_possible_matches(provider):
    candidates = groups(*ENGLISH, "walking outside", *CHINESE)
    assert experience_comparisons.pairs(provider, candidates) == [(3, 4)]


@pytest.mark.parametrize("result", [math.nan, math.inf, "5", RuntimeError("offline")])
def test_invalid_entailment_score_abstains_without_falling_back(provider, result):
    if isinstance(result, Exception):
        provider.purpose_encoder.side_effect = result
    else:
        provider.purpose_encoder.return_value = result
    assert not experience_comparisons.pairs(provider, groups(*ENGLISH))
    provider.purpose_encoder.assert_called_once()


def test_a_negative_entailment_margin_vetoes_identical_retrieval_vectors(provider):
    provider.purpose_encoder.return_value = -5.0
    assert not experience_comparisons.pairs(provider, groups(*ENGLISH))
    provider.purpose_encoder.assert_called_once()


@pytest.mark.integration
@pytest.mark.parametrize("veto", ["boundary", "erase"])
def test_visibility_is_rechecked_before_reusing_a_comparison(brain, provider, veto):
    ids = indexed(brain, [LEFT, RIGHT])
    brain.service.embedding_provider = provider
    initial = page(brain, ids)
    comparison, = initial["experience_comparisons"]
    assert comparison["possible_state"] == "pattern" and "experience_histories" not in initial
    assert [source["event_id"] for source in comparison["sources"]] == ids
    assert sorted(provider.purpose_encoder.call_args.args) == sorted(CHINESE)
    texts, = provider.calls
    assert sorted(texts) == sorted(CHINESE)
    if veto == "boundary":
        add_boundary(*args(brain), "购物清单")
    else:
        forget(brain, ids[:1], mode="erase_content")
    provider.purpose_encoder.reset_mock()
    provider.calls.clear()
    assert "experience_comparisons" not in page(brain, ids)
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


@pytest.mark.skipif(not E5 or not PURPOSE or not local_embeddings.runtime_available(),
                    reason="both local embedding models required")
def test_real_bidirectional_margin_is_symmetric_and_supports_a_paraphrase():
    model = local_embeddings.installed(Path(E5))
    assert model is not None
    with local_embeddings.LocalEmbeddingProvider(model, purpose_directory=Path(PURPOSE)) as provider:
        left, right = ENGLISH
        margin = provider.purpose_encoder(left, right)
        assert isinstance(margin, float) and math.isfinite(margin)
        assert provider.purpose_encoder(right, left) == pytest.approx(margin)
        assert experience_comparisons.pairs(provider, groups(*ENGLISH)) == [(0, 1)]


def test_factory_opts_in_on_restart_and_bad_files_fail_closed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from membrain import config, service, storage

    monkeypatch.setattr(storage.Database, "check_compatibility", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "MemoryService", lambda database, **kwargs: SimpleNamespace(**kwargs))
    directory = local_embeddings.model_directory(tmp_path)
    settings = config.Settings("postgresql://unused", embedding_local_directory=str(directory))
    with config.configured_service(settings, principals={}) as original:
        (directory / purpose_assets.PURPOSE_SUBDIR).mkdir(parents=True)
        assert original.embedding_provider.purpose_encoder is None
    with config.configured_service(settings, principals={}) as interrupted:
        assert interrupted.embedding_provider.purpose_encoder is None
    (directory / purpose_assets.PURPOSE_SUBDIR / ".verified").touch()
    with config.configured_service(settings, principals={}) as restarted:
        provider = restarted.embedding_provider
        assert provider.purpose_encoder is not None
        assert not experience_comparisons.pairs(provider, groups(*ENGLISH))
        assert provider._session is None
