"""The optional purpose model is fetched explicitly, using only pinned and verified files."""
import argparse
import hashlib
import json

import httpx
import pytest

from membrain import local_embeddings, plugin, plugin_cli
from membrain import purpose_assets as assets

CONTENTS = {"onnx/model_quint8_avx2.onnx": b"test-model", "tokenizer.json": b"test-tokenizer"}


@pytest.fixture
def requests(monkeypatch):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=CONTENTS[request.url.path.split(assets.REVISION + "/")[1]])

    monkeypatch.setenv("HF_ENDPOINT", "https://mirror.example/")
    monkeypatch.setattr(assets, "FILES", {
        name: (remote, len(CONTENTS[remote]), hashlib.sha256(CONTENTS[remote]).hexdigest())
        for name, (remote, _, _) in assets.FILES.items()})
    monkeypatch.setattr(assets, "provider_transport", lambda url: httpx.MockTransport(respond))
    return calls


def run(directory, *options):
    parser = argparse.ArgumentParser()
    plugin_cli.add_commands(parser.add_subparsers(dest="command"))
    plugin_cli.dispatch(parser.parse_args(["plugin", "fetch-model", "--directory", str(directory), *options]))


def test_only_the_explicit_flag_installs_the_optional_model(tmp_path, requests, monkeypatch, capsys):
    ordinary = []
    monkeypatch.setattr(plugin, "fetch_model", lambda directory: ordinary.append(directory) or {})
    run(tmp_path)
    assert ordinary == [tmp_path] and not requests
    capsys.readouterr()
    run(tmp_path, "--purpose")
    assert ordinary == [tmp_path]
    result = json.loads(capsys.readouterr().out)
    assert result["purpose_model"] == "verified" and not result["service_restarted"]
    assert "restart" in result["activation"]
    base = f"https://mirror.example/{assets.REPOSITORY}/resolve/{assets.REVISION}/"
    assert sorted(requests) == sorted(base + remote for remote in CONTENTS)
    directory = local_embeddings.model_directory(tmp_path) / assets.PURPOSE_SUBDIR
    assert {p.name for p in directory.iterdir()} == {"model.onnx", "tokenizer.json", ".verified"}
    assert assets.enabled(directory)
    assert local_embeddings.installed(tmp_path) is None
    assets.verify(directory)
    assets.download(tmp_path)
    assert len(requests) == 2


def test_runtime_gets_only_verified_bytes_and_allows_aliases_above_installation(tmp_path, requests):
    alias = tmp_path / "alias"
    real = tmp_path / "real"
    real.mkdir()
    alias.symlink_to(real, target_is_directory=True)
    directory = assets.download(alias / "profile")
    requests.clear()
    model = assets.read_verified(directory, "model.onnx")
    (directory / "model.onnx").write_bytes(b"x" * len(model))
    assert model == CONTENTS["onnx/model_quint8_avx2.onnx"]
    assert assets.read_verified(directory, "tokenizer.json") == CONTENTS["tokenizer.json"]
    with pytest.raises(assets.PurposeAssetError):
        assets.read_verified(directory, "model.onnx")
    with pytest.raises(assets.PurposeAssetError):
        assets.read_verified(directory, "../tokenizer.json")
    assert not requests


def test_verify_never_downloads_and_an_explicit_retry_repairs_only_the_bad_file(tmp_path, requests):
    directory = assets.download(tmp_path)
    requests.clear()
    model = directory / "model.onnx"
    model.write_bytes(b"x" * model.stat().st_size)
    with pytest.raises(assets.PurposeAssetError):
        assets.verify(directory)
    assert not requests
    assert assets.download(tmp_path) == directory
    assert len(requests) == 1 and requests[0].endswith("/onnx/model_quint8_avx2.onnx")
    assets.verify(directory)


@pytest.mark.parametrize("damage", ["missing", "directory", "symlink", "linked_root", "linked_models"])
def test_unusable_assets_cannot_be_loaded_or_redirect_an_installation(tmp_path, requests, damage):
    directory = assets.download(tmp_path)
    requests.clear()
    model = directory / "model.onnx"
    if damage in {"linked_root", "linked_models"}:
        linked = directory if damage == "linked_root" else tmp_path / "models"
        target = linked.rename(tmp_path / "moved")
        linked.symlink_to(target, target_is_directory=True)
    else:
        original = model.rename(tmp_path / "original")
        if damage == "directory":
            model.mkdir()
        elif damage == "symlink":
            model.symlink_to(original)
    with pytest.raises(assets.PurposeAssetError):
        assets.verify(directory)
    if damage != "missing":
        with pytest.raises(assets.PurposeAssetError):
            assets.download(tmp_path)
    assert not requests


@pytest.mark.parametrize("failure", ["not_found", "short", "long", "same_size", "interrupted"])
def test_failed_fetch_leaves_no_unverified_asset_or_partial_file(tmp_path, requests, monkeypatch, capsys, failure):
    def fail(request):
        if failure == "interrupted":
            raise httpx.ReadError("sensitive transport detail")
        if failure == "not_found":
            return httpx.Response(404)
        size = len(CONTENTS[request.url.path.split(assets.REVISION + "/")[1]])
        return httpx.Response(200, content=b"x" * (size + {"short": -1, "long": 1, "same_size": 0}[failure]))

    monkeypatch.setattr(assets, "provider_transport", lambda url: httpx.MockTransport(fail))
    with pytest.raises(SystemExit) as stopped:
        run(tmp_path, "--purpose")
    error = capsys.readouterr().err
    assert stopped.value.code == 1 and "Purpose model" in error and "sensitive transport detail" not in error
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


def test_inaccessible_or_half_installed_model_does_not_change_service_startup(tmp_path, requests, monkeypatch):
    def partial(request):
        if request.url.path.endswith("/tokenizer.json"):
            return httpx.Response(404)
        return httpx.Response(200, content=CONTENTS["onnx/model_quint8_avx2.onnx"])

    monkeypatch.setattr(assets, "provider_transport", lambda url: httpx.MockTransport(partial))
    with pytest.raises(assets.PurposeAssetError):
        assets.download(tmp_path)
    directory = local_embeddings.model_directory(tmp_path) / assets.PURPOSE_SUBDIR
    assert (directory / "model.onnx").exists() and not assets.enabled(directory)

    def denied(*args):
        raise PermissionError

    monkeypatch.setattr(assets, "_open_asset", denied)
    assert not assets.enabled(directory)
