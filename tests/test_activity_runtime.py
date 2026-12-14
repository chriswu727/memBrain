"""Exercise the actual opt-in path from the desktop supervisor through MCP, HTTP and E5."""
import os
import shutil
from contextlib import suppress
from pathlib import Path

import pytest
from test_memory_consolidation import _call, _turn

from membrain import (
    activity_semantics,
    desktop,
    embedded_database,
    host,
    local_embeddings,
    local_profile,
)
from membrain.config import Settings
from membrain.mcp_server import create_server

MODEL = os.environ.get("MEMBRAIN_TEST_EMBEDDING_MODEL")


def test_local_profile_and_server_require_an_explicit_opt_in(tmp_path, monkeypatch):
    profile = local_profile.ensure_profile(tmp_path / "profile")
    monkeypatch.delenv("MEMBRAIN_ACTIVITY_INFERENCE", raising=False)
    before = profile.settings()
    assert not before.activity_inference and not activity_semantics.enabled(None)
    fingerprint = desktop._fingerprint(profile)
    monkeypatch.setenv("MEMBRAIN_ACTIVITY_INFERENCE", "1")
    assert Settings(database_url="unused").activity_inference
    assert profile.settings().activity_inference
    assert desktop._environment()["MEMBRAIN_ACTIVITY_INFERENCE"] == "1"
    assert desktop._fingerprint(profile) != fingerprint
    assert desktop._fingerprint(profile, settings=before) == fingerprint
    monkeypatch.setenv("MEMBRAIN_ACTIVITY_INFERENCE", "unknown")
    assert not profile.settings().activity_inference


@pytest.mark.skipif(not MODEL or not embedded_database.available() or not local_embeddings.runtime_available(),
                    reason="local E5 and embedded database required")
def test_local_consolidation_can_infer_a_change_without_role_annotations(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMBRAIN_ACTIVITY_INFERENCE", "1")
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")  # No downloads.
    directory = tmp_path / "brain"
    host.ensure_installation(directory)
    source = local_embeddings.installed(Path(MODEL))
    target = local_embeddings.model_directory(directory)
    for file in local_embeddings.FILES:
        (target / file).parent.mkdir(parents=True, exist_ok=True)
        try:
            (target / file).hardlink_to(source / file)
        except OSError:
            shutil.copyfile(source / file, target / file)
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            texts = ["The paper arrived. I used chalk for lettering.", "I switched to ink for lettering."]
            for n, text in enumerate(texts):
                _turn(directory, f"day-{n}", text, "Thanks.", str(n))
            batch = _call(server, "memory_consolidate", {})
            assert "Local activity inference is enabled" in batch["instructions"]
            entries = [{"id": m["id"], "cues": ["user activity"]} for m in batch["messages"]]
            saved = _call(server, "memory_consolidate", {"cues": entries})
            assert saved["experiences_indexed"] == 2
            ids = [m["event_id"] for m in client.timeline()["items"]]
            history, = client.timeline(event_ids=ids, experiences=True)["experience_histories"]
            assert history["state"] == "changed"
            first, second = history["sources"]
            assert first["semantic"] and first["automatic"] and "semantic" not in second
            assert texts[0][slice(*first["value"])] == "chalk"
            context = _call(server, "memory_recall", {"query": "lettering"})["context"]
            assert "If the local activity reading is correct" in context and "a switch" in context
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
