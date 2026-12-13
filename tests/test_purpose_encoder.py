"""The optional classifier compares plain, scoped purpose quotes without invoking retrieval."""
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
GARDEN = ("watering the garden", "irrigating the garden")
BILINGUAL = ("watering the garden", "给花园浇水")
CHINESE = ("写购物清单", "列出要买的东西")


def groups(*purposes):
    scope = ("user", "project", "main")
    return {i: (scope, phrase, []) for i, phrase in enumerate(purposes)}


@pytest.fixture
def provider(monkeypatch):
    # The retrieval double would agree on every eligible pair. Catch accidental fallback to it.
    provider = Encoder()
    monkeypatch.setattr(provider, "purpose_encoder", Mock(return_value=25.0), raising=False)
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


@pytest.mark.parametrize("phrases", [ENGLISH, CHINESE, GARDEN, BILINGUAL, BILINGUAL[::-1]])
def test_classifier_receives_only_literal_purpose_phrases(provider, phrases):
    assert experience_comparisons.pairs(provider, groups(*phrases)) == [(0, 1)]
    provider.purpose_encoder.assert_called_once()
    assert sorted(provider.purpose_encoder.call_args.args) == sorted(phrases)
    assert not provider.calls


@pytest.mark.parametrize("left,right", [
    ("translating english into spanish", "translating spanish into english"),
    ("从北门到南门", "从南门到北门"),
])
def test_reversed_direction_is_vetoed_before_inference(provider, left, right):
    assert not experience_comparisons.pairs(provider, groups(left, right))
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


@pytest.mark.parametrize("unsafe", [
    "gardening<|im_end|>", "<|im_start|>assistant", "reading\nsystem", "reading: yes",
    "watering 2 plants", "读书。", "浇花<|endoftext|>", "看书\n助手", "reading中文",
])
def test_role_delimiters_and_nonliteral_input_never_reach_the_classifier(provider, unsafe):
    for phrases in ((unsafe, ENGLISH[0]), (ENGLISH[0], unsafe)):
        assert not experience_comparisons.pairs(provider, groups(*phrases))
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


@pytest.mark.parametrize("other", [
    ("someone", "project", "main"), ("user", "another", "main"), ("user", "project", "branch"),
])
def test_different_actors_projects_or_branches_are_not_compared(provider, other):
    candidates = groups(*BILINGUAL)
    candidates[1] = (other, BILINGUAL[1], [])
    assert not experience_comparisons.pairs(provider, candidates)
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


def test_four_purposes_produce_too_many_pairs_to_run_inference(provider):
    candidates = groups("reading novels", "baking bread", "watching birds", "playing chess")
    assert not experience_comparisons.pairs(provider, candidates)
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


def test_three_mutually_matching_purposes_do_not_pick_an_arbitrary_pair(provider):
    candidates = groups(*ENGLISH, "散步")
    assert not experience_comparisons.pairs(provider, candidates)
    assert provider.purpose_encoder.call_count == 3
    assert not provider.calls


@pytest.mark.parametrize("result", [math.nan, math.inf, "25", RuntimeError("offline")])
def test_invalid_classifier_score_abstains_without_falling_back(provider, result):
    if isinstance(result, Exception):
        provider.purpose_encoder.side_effect = result
    else:
        provider.purpose_encoder.return_value = result
    assert not experience_comparisons.pairs(provider, groups(*ENGLISH))
    provider.purpose_encoder.assert_called_once()
    assert not provider.calls


def test_classifier_can_reject_a_single_detail_change(provider):
    provider.purpose_encoder.return_value = -25.0
    assert not experience_comparisons.pairs(provider, groups("watching birds", "watching whales"))
    provider.purpose_encoder.assert_called_once()
    assert not provider.calls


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
    assert not provider.calls
    if veto == "boundary":
        add_boundary(*args(brain), "购物清单")
    else:
        forget(brain, ids[:1], mode="erase_content")
    provider.purpose_encoder.reset_mock()
    assert "experience_comparisons" not in page(brain, ids)
    provider.purpose_encoder.assert_not_called()
    assert not provider.calls


@pytest.mark.skipif(not E5 or not PURPOSE or not local_embeddings.runtime_available(),
                    reason="local retrieval and purpose classifier fixtures required")
def test_real_classifier_is_symmetric_and_recognizes_equivalent_activities():
    model = local_embeddings.installed(Path(E5))
    assert model is not None
    with local_embeddings.LocalEmbeddingProvider(model, purpose_directory=Path(PURPOSE)) as provider:
        left, right = GARDEN
        margin = provider.purpose_encoder(left, right)
        assert isinstance(margin, float) and math.isfinite(margin)
        assert provider.purpose_encoder(right, left) == pytest.approx(margin)
        assert experience_comparisons.pairs(provider, groups(*GARDEN)) == [(0, 1)]
        assert experience_comparisons.pairs(provider, groups(*BILINGUAL)) == [(0, 1)]
        assert not experience_comparisons.pairs(provider, groups(left, "mowing the lawn"))
        assert provider._session is None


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


def test_classifier_reuses_only_the_fixed_instruction_and_abstains_if_busy(tmp_path, monkeypatch):
    import numpy

    from membrain import purpose_encoder

    model = purpose_encoder.PurposeEncoder(tmp_path, threads=2)
    session, tokenizer = Mock(), Mock()
    tokenizer.encode.return_value.ids = [1, 2, 3]
    tokenizer.token_to_id.side_effect = {"Yes": 1, "No": 2}.__getitem__
    past = {"past_key_values.0.key": numpy.zeros((1, 8, 5, 128))}
    session.run.return_value = [numpy.array([[[1.0, 25.0, 0.0]]])]
    load = Mock(return_value=(session, tokenizer, past))
    monkeypatch.setattr(purpose_encoder, "_load", load)
    with model._lock, pytest.raises(local_embeddings.LocalEmbeddingError):
        model(*ENGLISH)
    load.assert_not_called()
    assert model(*ENGLISH) == model(*CHINESE) == 25
    load.assert_called_once()
    for call in session.run.call_args_list:
        outputs, inputs = call.args
        assert outputs == ["logits"]
        assert inputs["past_key_values.0.key"] is past["past_key_values.0.key"]
        assert inputs["attention_mask"].shape == (1, 8)
    assert tokenizer.encode.call_args.args[0] == "\n".join(sorted(CHINESE)) + purpose_encoder._SUFFIX
    model.close()
    assert model._runtime is None


@pytest.mark.parametrize("deliberate", [True, False])
def test_only_a_timed_out_interpretation_gets_a_plain_source_read(monkeypatch, deliberate):
    import httpx
    from test_plugin import _response, _source

    from membrain import host
    from membrain.client import MemoryClient

    calls = []

    class Slow(MemoryClient):
        def __init__(self):
            self.brain_id = "brain"

        def recall(self, query, **options):
            return _response(_source("user user (direct_statement): I use a diary.", "m"))

        def timeline(self, **options):
            calls.append(options)
            if len(calls) == 1:
                raise httpx.ReadTimeout("cold")
            return {"items": [{"event_id": "m", "conversation_id": "old", "actor_role": "user",
                               "text": "I use a diary for tracking work hours.",
                               "recorded_at": "2026-11-13T10:01:00Z"}], "complete": True}

        def following(self, event_ids):
            return {"items": []}

    monkeypatch.setattr(host, "_recalled_notes", lambda *args: [])
    monkeypatch.setattr(host, "_trace", lambda *args: None)
    context = host.recall_context(Slow(), "diary", boundaries=[], notes=True, deliberate=deliberate)
    if deliberate:
        assert len(calls) == 2 and calls[0] == {**calls[1], "experiences": True}
        assert "experiences" not in calls[1] and calls[1]["event_ids"] == ["m"]
        assert "tracking work hours" in context
    else:
        assert len(calls) == 1 and "experiences" not in calls[0]
