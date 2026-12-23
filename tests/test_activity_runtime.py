"""Run a controlled handoff through MCP, the desktop service, SQL and the actual session hook."""
import time
from contextlib import suppress

import pytest
from test_memory_consolidation import _call, _turn

from membrain import desktop, embedded_database, host, local_profile, plugin
from membrain.mcp_server import create_server


def test_plugin_never_inherits_operator_embedding_settings(tmp_path, monkeypatch):
    from membrain import experience_comparisons, local_embeddings

    profile = local_profile.ensure_profile(tmp_path / "profile")
    fingerprint = desktop._fingerprint(profile)
    monkeypatch.setenv("MEMBRAIN_ACTIVITY_INFERENCE", "1")
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "1")
    monkeypatch.setenv("MEMORY_EMBEDDING_LOCAL_DIRECTORY", str(tmp_path))
    settings = profile.settings()
    # Only the plugin's own model directory, and only when its runtime is installed; never the operator's.
    own = str(local_embeddings.model_directory(profile.directory))
    assert settings.embedding_local_directory == (own if local_embeddings.runtime_available() else None)
    assert "MEMORY_EMBEDDING_LOCAL_DIRECTORY" not in desktop._environment()
    assert desktop._fingerprint(profile) == fingerprint
    # That model finds messages; it never decides that two reports describe one task.
    assert settings.embedding_recall_only
    provider = local_embeddings.LocalEmbeddingProvider(tmp_path, recall_only=settings.embedding_recall_only)
    assert not experience_comparisons.enabled(provider) and not experience_comparisons.enabled(None)
    assert experience_comparisons.enabled(local_embeddings.LocalEmbeddingProvider(tmp_path))
    assert experience_comparisons.pairs(provider, {"a": None, "b": None}) == []


@pytest.mark.skipif(not embedded_database.available(), reason="embedded database required")
@pytest.mark.parametrize("linked", [False, True])
def test_agent_supplied_link_is_required_for_a_cross_language_change(tmp_path, linked, monkeypatch):
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")  # No model download in a test; the link is the agent's either way.
    directory = tmp_path / "brain"
    texts = ["I used charcoal for figure drawing.", "我改用粉笔来画人体速写。"]
    roles = [dict(purpose="figure drawing", action="used", value="charcoal", mode="use"),
             dict(purpose="画人体速写", action="改用", value="粉笔", mode="switch")]
    try:
        assert host.start(directory)["semantic_recall"] in ("not_downloaded", "unavailable")
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            for n, text in enumerate(texts):
                _turn(directory, f"day-{n}", text, "Thanks.", str(n))
            batch = _call(server, "memory_consolidate", {})
            assert "same_purpose_as" in batch["instructions"]
            assert [m["text"] for m in batch["messages"]] == texts
            # Identical quotations, modes, search cues and queries. Only the agent's link differs.
            if linked:
                roles[1]["same_purpose_as"] = batch["messages"][0]["id"]
            cues = [{"id": m["id"], "cues": ["studio sketch materials", "人物素描工具"],
                     "experience": role} for m, role in zip(batch["messages"], roles, strict=True)]
            saved = _call(server, "memory_consolidate", {"cues": cues})
            assert saved["experiences_indexed"] == 2
            ids = [m["event_id"] for m in client.timeline()["items"]]
            page = client.timeline(event_ids=ids, experiences=True)
            assert not page.get("experience_histories")
            assert bool(page.get("experience_comparisons")) is linked
            if linked:
                comparison, = page["experience_comparisons"]
                assert comparison["reviewed_by_host"] and comparison["possible_state"] == "changed"
            # Wait for the normal indexing worker, so both arms start with the same visible originals.
            deadline = time.monotonic() + 60
            while True:
                status = client.dashboard()["status"]
                if not status["pending_jobs"] and not status.get("index_lag"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.2)
            opening = plugin.session_start({"session_id": "new"}, directory)
            recall = host.recall_context(client, "studio sketch materials", current_conversation="later")
            for context in (opening, recall):
                assert all(text in context for text in texts), context
                for hint in ("If the purposes match", "a switch", "Current choice unconfirmed", "E1", "E2"):
                    assert (hint in context) is linked, context
            assert len(opening) <= host.SESSION_CONTEXT_CHARACTERS
            _call(server, "memory_boundary", {"topic": "charcoal"})
            hidden = plugin.session_start({"session_id": "private"}, directory) or ""
            assert texts[0] not in hidden and "a switch" not in hidden  # The boundary itself names its topic.
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
