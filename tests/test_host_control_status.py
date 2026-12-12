"""User-facing control results must not mistake a local mutation for server authority."""
import io
import json
import time

import pytest

from membrain import host, host_recording, plugin
from membrain.adapters.chatbot import ChatMemory, Speaker


class PolicyClient:
    brain_id = "synthetic-brain"

    def __init__(self, paused=False, revision=0):
        self.policy = {"paused": paused, "revision": revision}
        self.reads = 0
        self.closed = False

    def recording_status(self):
        self.reads += 1
        return self.policy

    def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    client = PolicyClient()
    monkeypatch.setattr(host, "ready_client", lambda *args: client)
    monkeypatch.setattr(host, "start_in_background", lambda *args: pytest.fail("No service launch"))
    return client


def test_local_resume_reports_server_pause_without_changing_it(tmp_path, client):
    client.policy = {"paused": True, "revision": 7}
    host.pause(tmp_path)
    result = host_recording.resume(tmp_path)
    assert result["local_recording"] == "on"
    assert result["recording"] == "paused" and result["capture_blocked"]
    assert result["controls"]["server"] == {
        "scope": "brain", "state": "paused", "availability": "current",
        "last_known_paused": True, "revision": 7}
    assert client.reads == 1 and client.closed
    assert not host.paused(tmp_path)


def test_user_resume_does_not_resume_installation_or_other_user(tmp_path, client):
    host.pause(tmp_path, 1)
    host.pause(tmp_path, user_id="alice", conversation=True, session="alice-session")
    host.pause(tmp_path, user_id="bob")
    result = host_recording.resume(tmp_path, "alice")
    assert result["recording"] == "paused"
    assert result["controls"]["local"][0]["scope"] == "installation"
    assert result["controls"]["local"][1] == {"scope": "user", "state": "on"}
    assert host.paused(tmp_path, "bob")
    assert client.policy == {"paused": False, "revision": 0}


def test_conversation_pause_reports_its_scope_without_server_mutation(tmp_path, client):
    result = host_recording.pause(tmp_path, user_id="alice", conversation=True, session="s")
    control = result["controls"]["local"][1]
    assert control == {"scope": "conversations", "applies_to": "user", "state": "paused", "until": None}
    assert result["scope"] == "this conversation"
    assert result["controls"]["server"]["state"] == "on"
    assert not host.paused(tmp_path, "bob")


@pytest.mark.parametrize("cached_pause", [True, False, None])
def test_offline_resume_reports_unknown_and_keeps_cached_protection(tmp_path, client, monkeypatch, cached_pause):
    if cached_pause is not None:
        client.policy = {"paused": cached_pause, "revision": 2}
        host_recording.status(tmp_path, client)
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    host.pause(tmp_path)
    result = host_recording.resume(tmp_path)
    assert result["recording"] == "unknown"
    assert result["capture_blocked"] is (cached_pause is True)
    assert result["controls"]["server"]["last_known_paused"] is cached_pause
    # The host is never told that recording is on: a cached pause keeps its fail-closed words, otherwise the state
    # is said to be unconfirmed.
    notice = host_recording.notice(host_recording.status(tmp_path))
    assert ("Current server recording state is unknown" in notice if cached_pause else
            notice == "memBrain cannot confirm its recording state right now; new messages may be queued for memory.")


def test_unreadable_local_state_is_unknown_but_blocks_capture(tmp_path, client):
    host._pause_file(tmp_path).write_text('{broken', encoding="utf-8")
    result = host_recording.control_status(tmp_path)
    assert result["recording"] == "unknown" and result["capture_blocked"]
    assert result["controls"]["local"] == [
        {"scope": "installation", "state": "unknown", "reason": "local_state_unreadable"}]
    assert host_recording.resume(tmp_path)["recording"] == "on"


def test_expired_local_pause_no_longer_blocks_capture(tmp_path, client):
    host._pause_file(tmp_path).write_text(json.dumps({"until": time.time() - 10}), encoding="utf-8")
    result = host_recording.control_status(tmp_path)
    assert result["recording"] == "on" and not result["capture_blocked"]
    assert host._pause_file(tmp_path).exists()  # Reporting does not clean up control files.


def test_offline_control_read_does_not_create_an_installation(tmp_path, monkeypatch):
    directory = tmp_path / "not-installed"
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    result = host_recording.control_status(directory, "alice")
    assert result["recording"] == "unknown" and not result["capture_blocked"]
    assert not directory.exists()


def test_roleplay_reports_inherited_real_person_pause(tmp_path, client):
    host.pause(tmp_path, user_id="alice", conversation=True, session="s")
    result = host_recording.resume(tmp_path, host.roleplay_user("alice", "Wren"))
    assert result["recording"] == "paused"
    assert any(item["scope"] == "conversations" for item in result["controls"]["local"])


def test_stale_response_does_not_claim_current_state(tmp_path, client):
    client.policy = {"paused": True, "revision": 2}
    host_recording.status(tmp_path, client)
    client.policy = {"paused": False, "revision": 1}
    result = host_recording.control_status(tmp_path)
    assert result["recording"] == "unknown" and result["capture_blocked"]
    assert result["controls"]["server"]["revision"] == 2


def test_plugin_tool_exposes_effective_state(tmp_path, client, capsys):
    client.policy = {"paused": True, "revision": 1}
    plugin.run_tool("resume", tmp_path, io.BytesIO(b'{}'))
    result = json.loads(capsys.readouterr().out)
    assert result["recording"] == "paused"
    assert result["local_recording"] == "on"
    assert result["reason"] == "session_required"


def test_chat_adapter_exposes_effective_state(tmp_path, client):
    client.policy = {"paused": True, "revision": 1}
    memory = ChatMemory(directory=tmp_path)
    result = memory.resume(Speaker("test", "alice"))
    assert result["recording"] == "paused"
    assert result["local_recording"] == "on"


def test_service_failure_does_not_hide_successful_local_mutation(tmp_path, client, monkeypatch):
    def failed(*args):
        raise ConnectionError("synthetic unavailable service")

    host.pause(tmp_path)
    monkeypatch.setattr(host, "ready_client", failed)
    result = host_recording.resume(tmp_path)
    assert result["local_recording"] == "on" and result["recording"] == "unknown"
    assert not host.paused(tmp_path)


def test_legacy_local_callers_keep_their_result_contract(tmp_path):
    host.pause(tmp_path)
    assert host.resume(tmp_path) == {"recording": "on"}


def test_chat_roleplay_checks_the_story_brain_after_resuming_real_person(tmp_path, client, monkeypatch):
    selected = []

    def ready(directory, owner=None):
        selected.append(owner)
        client.policy = {"paused": host.is_roleplay(owner), "revision": 3}
        return client

    monkeypatch.setattr(host, "ready_client", ready)
    memory = ChatMemory(tmp_path, roleplay="Wren")
    speaker = Speaker("test", "alice")
    host.pause(tmp_path, user_id=memory.user_id(speaker))
    result = memory.resume(speaker)
    assert selected == [memory.memory_user(speaker)]
    assert result["recording"] == "paused" and result["local_recording"] == "on"
    assert not host.paused(tmp_path, memory.memory_user(speaker))


def test_installation_status_does_not_report_cached_on_as_current(tmp_path, client, monkeypatch):
    host_recording.status(tmp_path, client)
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    result = host.installation_status(tmp_path)
    assert result["recording"] == "unknown"
    assert result["controls"]["server"]["last_known_paused"] is False


def test_corrupt_server_cache_is_unknown_not_a_confirmed_pause(tmp_path, client, monkeypatch):
    host_recording.status(tmp_path, client)
    path = next((tmp_path / "plugin" / "recording-policies").glob("*.json"))
    path.write_text('{broken', encoding="utf-8")
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    result = host_recording.control_status(tmp_path)
    assert result["recording"] == "unknown" and result["capture_blocked"]
    assert result["controls"]["server"]["last_known_paused"] is None


@pytest.mark.parametrize("cause, expected", [
    ({"cause": "starting"}, "memBrain is starting"),
    ({"cause": "restarting"}, "restarting after an update"),
    ({"cause": "port_conflict", "port": 58461}, "port 58461"),
    ({"cause": None}, "Current server recording state is unknown"),
])
def test_paused_offline_hooks_never_promise_a_queue(tmp_path, monkeypatch, cause, expected):
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    monkeypatch.setattr(host, "start_in_background", lambda *args: None)
    monkeypatch.setattr(host, "not_ready", lambda directory: cause)
    host.pause(tmp_path, hours=1)
    for context in (host.session_context(tmp_path, "s"),
                    host.prompt_context(tmp_path, "s", "Private test", turn_id="t")):
        assert expected in context
        assert "Current server recording state is unknown" in context
        assert "Recording is currently paused locally" in context
        assert "queued" not in context
    assert host.finish_turn(tmp_path, "s", "Private reply", turn_id="t") == []
    assert not (tmp_path / "plugin" / "spool.jsonl").exists()


def test_offline_conversation_pause_does_not_assert_another_session_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    monkeypatch.setattr(host, "start_in_background", lambda *args: None)
    private = host.prompt_context(tmp_path, "A", "Off the record: private test", turn_id="t")
    assert "Recording is currently paused locally" in private and "queued" not in private
    opening = host.session_context(tmp_path, "B")
    assert "paused for another conversation only" in opening
    assert "recorded as usual" not in opening
    assert "queued for memory" in opening
    assert host.paused(tmp_path, session="A") and not host.paused(tmp_path, session="B")


def test_cached_pause_keeps_both_startup_cause_and_capture_protection(tmp_path, client, monkeypatch):
    client.policy = {"paused": True, "revision": 2}
    host_recording.status(tmp_path, client)
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    monkeypatch.setattr(host, "start_in_background", lambda *args: None)
    monkeypatch.setattr(host, "not_ready", lambda directory: {"cause": "port_conflict", "port": 58461})
    context = host.prompt_context(tmp_path, "s", "Private test")
    assert "port 58461" in context and "Local capture remains blocked" in context
    assert "Current server recording state is unknown" in context and "queued" not in context
    text = host_recording.status_text(host_recording.control_status(tmp_path))
    assert "server state for this brain is unknown" in text
    assert "last known server pause still blocks capture" in text


def test_terminal_status_distinguishes_conversation_and_installation_from_server(tmp_path, client, monkeypatch):
    assert host_recording.status_text(host_recording.control_status(tmp_path)) == "Recording: on."
    scoped = host_recording.pause(tmp_path, conversation=True, session="A")
    text = host_recording.status_text(scoped)
    assert "server state for this brain is on" in text and "affected conversations only" in text
    monkeypatch.setattr(host, "ready_client", lambda *args: None)
    text = host_recording.status_text(host_recording.pause(tmp_path, hours=1))
    assert "server state for this brain is unknown" in text
    assert "Local capture is paused on this computer" in text
    assert "Recording: paused." not in text


def test_terminal_status_handles_server_pause_unreadable_local_state_and_legacy(tmp_path, client):
    client.policy = {"paused": True, "revision": 2}
    host._pause_file(tmp_path).write_text("{broken", encoding="utf-8")
    text = host_recording.status_text(host_recording.control_status(tmp_path))
    assert "server state for this brain is paused" in text
    assert "local setting is unavailable" in text
    assert host_recording.status_text({"recording": "unknown"}) == "Recording: unknown."
    assert host_recording.status_text({}) == ""
