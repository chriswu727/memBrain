from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx

logger = logging.getLogger(__name__)

CONTRACT_VERSION = "1.0.0-draft"
ACTIONS = (
    "observe", "prepare", "recall", "inspect", "commit", "checkpoint",
    "correct", "forget", "export", "restore",
)
Action = Literal[
    "observe", "prepare", "recall", "inspect", "commit", "checkpoint",
    "correct", "forget", "export", "restore",
]
JsonObject = dict[str, Any]


def default_budget(max_context_tokens: int = 2000) -> JsonObject:
    return {
        "max_context_tokens": max_context_tokens,
        "max_model_calls": 0,
        "max_embedding_calls": 0,
        "max_expansion_steps": 2,
        "max_wall_time_ms": 5000,
        "max_cost_microunits": 0,
        "currency": "USD",
        "token_counting": "conservative_estimate",
        "tokenizer_id": None,
    }


def default_read_fence(minimum_durable_sequence: int = 0) -> JsonObject:
    return {
        "minimum_durable_sequence": minimum_durable_sequence,
        "consistency": "read_your_writes",
        "snapshot_revision": None,
    }


def integration_capabilities(transport: str = "sdk") -> JsonObject:
    return {
        "adapter_id": f"agent-memory-{transport}",
        "adapter_version": "0.1.0",
        "protocol_version": CONTRACT_VERSION,
        "transport": transport,
        "supported_actions": list(ACTIONS),
        "capture": dict.fromkeys([
            "user_messages", "delivered_assistant_messages", "tool_results",
            "message_edits", "message_deletions", "stable_source_ids", "branch_identity",
        ], False),
        "hooks": dict.fromkeys([
            "before_turn", "after_delivery", "before_compaction", "on_resume",
        ], False),
        "context_control": "tool_output_only" if transport == "mcp_stdio" else "none",
        "active_recall": True,
        "automatic_capture": False,
        "automatic_recall": False,
        "guarantee_level": "tools_only",
        "verification_state": "declared",
        "verified_at": None,
        "limitations": [
            "The host must submit actual events and invoke lifecycle operations.",
            "This adapter does not intercept conversation history or compaction.",
            "The adapter cannot withdraw context already supplied to a model.",
        ],
    }


class MemoryActionError(RuntimeError):
    def __init__(self, response: JsonObject):
        self.response = response
        error = response.get("error", {})
        self.code = error.get("code", "unknown")
        self.retryable = error.get("retryable", False)
        super().__init__(f"{self.code}: {error.get('message', 'Memory action failed')}")


def prepared_context(packet_or_response: Mapping[str, Any]) -> str:
    from .cognition import render_context

    packet = dict(packet_or_response)
    if packet.get("message_type") == "response":
        if packet.get("action") != "prepare":
            raise ValueError("Expected a prepare response")
        if packet.get("outcome") in {"rejected", "conflict", "failed"}:
            raise MemoryActionError(packet)
        packet = packet["result"]
    if isinstance(packet.get("model_context"), str):
        return packet["model_context"]
    return render_context(packet)


def recalled_context(result_or_response: Mapping[str, Any]) -> str:
    from .context_views import render_recall

    result = dict(result_or_response)
    if result.get("message_type") == "response":
        if result.get("action") != "recall":
            raise ValueError("Expected a recall response")
        if result.get("outcome") in {"rejected", "conflict", "failed"}:
            raise MemoryActionError(result)
        result = result["result"]
    if isinstance(result.get("model_context"), str):
        return result["model_context"]
    return render_recall(result)


# Recall traces only feed the memory page, so they give up quickly rather than delay a reply.
TRACE_TIMEOUT = httpx.Timeout(0.1)


class MemoryClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        brain_id: str | None = None,
        *,
        timeout: float | httpx.Timeout = 30.0,
        transport: httpx.BaseTransport | None = None,
        trust_env: bool = True,
        recovery_epoch: str | None = None,
    ):
        if not api_key:
            raise ValueError("api_key must not be empty")
        self.brain_id = brain_id
        headers = {"Authorization": f"Bearer {api_key}"}
        if recovery_epoch is not None:
            if not isinstance(recovery_epoch, str) or str(UUID(recovery_epoch)) != recovery_epoch:
                raise ValueError("recovery_epoch must be a canonical UUID")
            headers["X-Memory-Recovery-Epoch"] = recovery_epoch
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
            transport=transport,
            trust_env=trust_env,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> MemoryClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> JsonObject:
        try:
            response = self._http.request(method, path, **kwargs)
        except (httpx.RemoteProtocolError, httpx.ReadError) as error:
            if method.upper() != "GET" or any(key in kwargs for key in ("content", "data", "files", "json")):
                raise
            logger.warning("Memory API read connection closed (%s); retrying once.", type(error).__name__)
            response = self._http.request(method, path, **kwargs)
        response.raise_for_status()
        value = response.json()
        if not isinstance(value, dict):
            raise ValueError("Memory API returned a non-object response")
        return value

    def _scope(
        self, conversation_id: str | None = None, branch_id: str | None = None,
        brain_id: str | None = None,
    ) -> JsonObject:
        brain = brain_id or self.brain_id
        if not brain:
            raise ValueError("A brain_id is required for memory actions")
        target: JsonObject = {"brain_ref": brain}
        if conversation_id is not None:
            target["conversation_ref"] = conversation_id
        if branch_id is not None:
            target["branch_ref"] = branch_id
        return target

    def _key(self, action: str, identity: Any, scope: Mapping[str, Any]) -> str:
        value = json.dumps([action, dict(scope), identity], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return f"{action}:{hashlib.sha256(value.encode()).hexdigest()}"

    def send(self, request: Mapping[str, Any], *, raise_on_error: bool = True) -> JsonObject:
        """Send an unchanged contract envelope; reuse it when retrying uncertain requests."""
        response = self._request("POST", "v1/actions", json=dict(request))
        if response.get("request_id") != request.get("request_id"):
            raise ValueError("Memory API response request_id did not match")
        if response.get("action") != request.get("action"):
            raise ValueError("Memory API response action did not match")
        if raise_on_error and response.get("outcome") in {"rejected", "conflict", "failed"}:
            raise MemoryActionError(response)
        return response

    def action(
        self, action: Action, payload: Mapping[str, Any], *,
        conversation_id: str | None = None, branch_id: str | None = None,
        brain_id: str | None = None, target: Mapping[str, Any] | None = None,
        request_id: str | None = None, raise_on_error: bool = True,
    ) -> JsonObject:
        if action not in ACTIONS:
            raise ValueError(f"Unsupported memory action: {action}")
        scope = dict(target) if target is not None else self._scope(conversation_id, branch_id, brain_id)
        return self.send({
            "message_type": "request", "contract_version": CONTRACT_VERSION,
            "request_id": request_id or str(uuid4()), "action": action,
            "target": scope, "payload": dict(payload),
        }, raise_on_error=raise_on_error)

    def brains(self) -> JsonObject:
        return self._request("GET", "v1/brains")

    def recording_status(self) -> JsonObject:
        brain = self._scope()["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/recording")

    def recording_erasures(self, references: Sequence[Mapping[str, Any]]) -> JsonObject:
        """Deletion confirmations for at most 128 source identities. Missing identities are not deletions."""
        brain = self._scope()["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/recording/erasures",
                             json={"references": [dict(ref) for ref in references]})

    def set_recording(self, *, paused: bool, expected_revision: int) -> JsonObject:
        brain = self._scope()["brain_ref"]
        return self._request("PUT", f"v1/brains/{quote(brain, safe='')}/recording",
                             json={"paused": paused, "expected_revision": expected_revision})

    def create_brain(self, name: str) -> JsonObject:
        return self._request("POST", "v1/brains", json={"name": name})

    def ensure_brain(self, brain_id: str, name: str) -> JsonObject:
        """Create the brain with this stable ID unless it already exists."""
        return self._request("PUT", f"v1/brains/{quote(brain_id, safe='')}", json={"name": name})

    def capabilities(self) -> JsonObject:
        return self._request("GET", "v1/capabilities")

    def recovery(self) -> JsonObject:
        return self._request("GET", "v1/recovery")

    def download_archive(self, archive_id: str) -> JsonObject:
        return self._request("GET", f"v1/archives/{quote(archive_id, safe='')}")

    def upload_archive(self, archive: Mapping[str, Any], brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/archives", json=dict(archive))

    def dashboard(self, brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/dashboard")

    def decision_examples(self, *, workspace: str | None = None, brain_id: str | None = None) -> JsonObject:
        """Recent complete decision groups for one project. No label selects unlabelled reports only."""
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        params = {} if workspace is None else {"workspace": workspace}
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/decision-examples", params=params)

    def timeline(self, *, roles: Sequence[str] = ("user",), max_characters: int = 8000,
                 max_item_characters: int = 1500, limit: int = 200, exclude_conversation: str | None = None,
                 event_ids: Sequence[str] = (), conversation_id: str | None = None,
                 brain_id: str | None = None, before_sequence: int | None = None,
                 erasure: bool = False, experiences: bool = False, experience_context: bool = False) -> JsonObject:
        """Original messages, newest first, within a character budget; ``complete`` means nothing was left out.
        With ``erasure`` each item carries ``erased_with``: what deleting it alone would erase as well.
        With ``experiences``, selected events or complete session handoffs of at most 100 user messages may include tentative
        ``experience_histories`` over complete indexed reports. Separate ``experience_comparisons``
        are conditional on two differently phrased purposes referring to the same activity.
        Opt into ``experience_context`` to complete a reviewed pair or a bounded history alongside selected originals."""
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        params = [("role", role) for role in roles] + [
            ("max_characters", max_characters), ("max_item_characters", max_item_characters), ("limit", limit)]
        if exclude_conversation is not None:
            params.append(("exclude_conversation", exclude_conversation))
        params += [("event_id", event_id) for event_id in event_ids]
        if conversation_id is not None:
            params.append(("conversation_id", conversation_id))
        if before_sequence is not None:
            params.append(("before_sequence", before_sequence))
        if erasure:
            params.append(("erasure", "true"))
        if experiences:
            params.append(("experiences", "true"))
            if experience_context:
                params.append(("experience_context", "true"))
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/timeline", params=params)

    def memory_map(self, *, max_nodes: int = 200, max_edges: int = 400, include_sensitive: bool = False,
                   trace: bool = False, structure: bool = False, brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        params = {"max_nodes": max_nodes, "max_edges": max_edges, "include_sensitive": str(include_sensitive).lower()}
        if trace:
            params["trace"] = "true"
        if structure:
            params["structure"] = "true"
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/memory-map", params=params)

    def companion_map(self, *, max_nodes: int = 200, max_edges: int = 400, include_sensitive: bool = False,
                      brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/companion-map", params={
            "max_nodes": max_nodes, "max_edges": max_edges, "include_sensitive": str(include_sensitive).lower(),
        })

    def trace_recall(self, event_ids: Sequence[str], *, brain_id: str | None = None) -> JsonObject:
        """Tell the service which records a recall used, so the memory page can show them (kept in memory only)."""
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        # Its own short timeout and no retry: a slow or stuck service must never hold up the reply being prepared.
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/recall-trace",
                             json={"event_ids": list(event_ids)[:50]}, timeout=TRACE_TIMEOUT)

    def recall_windows(self, windows: Sequence[Mapping[str, Any]], query: str, *,
                       conversation_id: str | None = None, branch_id: str | None = None,
                       brain_id: str | None = None) -> JsonObject:
        scope = self._scope(conversation_id, branch_id, brain_id)
        return self._request('POST', f"v1/brains/{quote(scope['brain_ref'], safe='')}/recall-windows",
                             json={'windows': [dict(item) for item in windows], 'query': query,
                                   'conversation_id': scope.get('conversation_ref'), 'branch_id': scope.get('branch_ref')})

    def source_messages(self, references: Sequence[Mapping[str, Any]]) -> JsonObject:
        """Read only the exact original message revisions still available in this brain."""
        brain = self._scope()["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/source-messages",
                             json={"messages": [dict(ref) for ref in references]})

    def compare_experiences(self, search: Sequence[Mapping[str, Any]], *, limit: int = 20,
                            max_characters: int = 6000) -> JsonObject:
        """Re-read pending messages with prior evidence ranked by transient host phrases."""
        brain = self._scope()["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/message-cues/compare",
                             json={"search": list(search), "limit": limit, "max_characters": max_characters})

    def pending_message_cues(self, *, limit: int = 20, max_characters: int = 6000,
                             whole_conversations: bool = False, include_prior: bool = False) -> JsonObject:
        """The user's messages not yet reviewed for cues, oldest first, with the ``through_sequence`` to pass back to
        ``write_message_cues`` once they have been read."""
        brain = self._scope()["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/message-cues/pending",
                             params={"limit": limit, "max_characters": max_characters,
                                     "whole_conversations": "true" if whole_conversations else "false",
                                     **({"include_prior": "true"} if include_prior else {})})

    def write_message_cues(self, items: Sequence[Mapping[str, Any]], *, model_version: str | None = None,
                           reviewed_through_sequence: int | None = None) -> JsonObject:
        """Attach retrieval cues to stored messages: short phrases naming whom a message is about and what kind of
        fact it holds. Each item names a message by ``event_id``, or by ``producer_ref`` and ``source_event_key``,
        and gives its ``cues``. Recall can then reach the message through them; the cues themselves are never shown."""
        brain = self._scope()["brain_ref"]
        body: dict[str, Any] = {"items": [dict(item) for item in items]}
        if model_version is not None:
            body["model_version"] = model_version
        if reviewed_through_sequence is not None:
            body["reviewed_through_sequence"] = reviewed_through_sequence
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/message-cues", json=body)

    def write_note(self, text: str, *, request_id: str | None = None, **fields) -> JsonObject:
        brain = self._scope()["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/notes",
                             json={"request_id": request_id or str(uuid4()),
                                   "text": text, **fields})

    def affect_records(self, brain_id: str | None = None) -> JsonObject:
        """The user's affect records (feelings kept with their notes, with evidence) and reset markers."""
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/affect")

    def clear_affect(self, brain_id: str | None = None) -> JsonObject:
        """Erase every affect record and write an affect reset marker; notes and messages are kept."""
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/affect/reset")

    def _persona_path(self, brain_id: str | None, suffix: str = "") -> str:
        return f"v1/brains/{quote(self._scope(brain_id=brain_id)['brain_ref'], safe='')}/persona{suffix}"

    def persona(self, *, brain_id: str | None = None) -> JsonObject:
        """The current persona card with its version (0 when none was ever set) and its context block."""
        return self._request("GET", self._persona_path(brain_id))

    def set_persona(self, card: Mapping[str, Any], *, made_by: Literal["host", "user", "feedback"] = "host",
                    reason: str | None = None, host_default: bool = False,
                    brain_id: str | None = None) -> JsonObject:
        """Save a card as a new version; ``host_default`` makes it the card that reset returns to."""
        body: JsonObject = {"card": dict(card), "made_by": made_by, "host_default": host_default}
        if reason is not None:
            body["reason"] = reason
        return self._request("PUT", self._persona_path(brain_id), json=body)

    def persona_versions(self, *, brain_id: str | None = None) -> JsonObject:
        return self._request("GET", self._persona_path(brain_id, "/versions"))

    def restore_persona(self, version: int, *, made_by: Literal["host", "user", "feedback"] = "host",
                        reason: str | None = None, brain_id: str | None = None) -> JsonObject:
        """Save an earlier version's content as a new version."""
        body: JsonObject = {"version": version, "made_by": made_by}
        if reason is not None:
            body["reason"] = reason
        return self._request("POST", self._persona_path(brain_id, "/restore"), json=body)

    def reset_persona(self, *, made_by: Literal["host", "user", "feedback"] = "host", reason: str | None = None,
                      preset: str | None = None, brain_id: str | None = None) -> JsonObject:
        """Pick the persona again as a new version: the named personality type (``preset``), else the host's own
        default card if it saved one, else a type picked at random other than the current one; history is kept."""
        body: JsonObject = {"made_by": made_by}
        if reason is not None:
            body["reason"] = reason
        if preset is not None:
            body["preset"] = preset
        return self._request("POST", self._persona_path(brain_id, "/reset"), json=body)

    def delete_persona_history(self, *, brain_id: str | None = None) -> JsonObject:
        """Erase every persona version (audited, like deleting notes)."""
        return self._request("DELETE", self._persona_path(brain_id, "/versions"))

    def persona_proposals(self, *, brain_id: str | None = None) -> JsonObject:
        """Suggestions for a new persona card made from the user's repeated feedback, open ones first, each with
        the quoted messages, the proposed change and its status (open, accepted, rejected or withdrawn)."""
        return self._request("GET", self._persona_path(brain_id, "/proposals"))

    def accept_persona_proposal(self, proposal_id: str, *, brain_id: str | None = None) -> JsonObject:
        """Accept a suggestion: its card becomes a new version made by "feedback". Only the user should do this."""
        return self._request("POST", self._persona_path(brain_id, f"/proposals/{quote(proposal_id, safe='')}/accept"))

    def reject_persona_proposal(self, proposal_id: str, *, brain_id: str | None = None) -> JsonObject:
        """Reject a suggestion; none of the same kind is offered again for 30 days."""
        return self._request("POST", self._persona_path(brain_id, f"/proposals/{quote(proposal_id, safe='')}/reject"))

    def report_manner_feedback(self, kind: str, *, source_event_ids: Sequence[str] = (),
                               source_messages: Sequence[Mapping[str, Any]] = (),
                               brain_id: str | None = None) -> JsonObject:
        """The host AI reports that the user commented on the companion's manner (one of the persona feedback
        kinds), citing the user messages it came from. It counts with the feedback memBrain recognises itself; only
        the user can accept a resulting persona change."""
        return self._request("POST", self._persona_path(brain_id, "/feedback"),
                             json={"kind": kind, "source_event_ids": list(source_event_ids),
                                   "source_messages": [dict(reference) for reference in source_messages]})

    def persona_presets(self, *, brain_id: str | None = None) -> JsonObject:
        """The sixteen personality types (id, label, summary) and which one the current persona is (or ``custom``)."""
        return self._request("GET", self._persona_path(brain_id, "/presets"))

    def assign_first_persona(self, *, brain_id: str | None = None) -> JsonObject:
        """Give the brain a preset picked at random as its first persona, only if it has no persona record of any
        kind; ``assigned`` is true only for the call that saved it."""
        return self._request("POST", self._persona_path(brain_id, "/first"))

    def switch_persona_preset(self, preset: str, *, made_by: Literal["host", "user"] = "user",
                              source_event_ids: Sequence[str] = (), source_messages: Sequence[Mapping[str, Any]] = (),
                              brain_id: str | None = None) -> JsonObject:
        """Save a personality type (or ``random``: one other than the current) as the new persona version, citing one
        user message that asked for it. Mood and familiarity are not touched."""
        return self._request("POST", self._persona_path(brain_id, "/preset"),
                             json={"preset": preset, "made_by": made_by, "source_event_ids": list(source_event_ids),
                                   "source_messages": [dict(reference) for reference in source_messages]})

    def propose_persona_change(self, changes: Mapping[str, Any], *, reason: str, source_event_ids: Sequence[str] = (),
                               source_messages: Sequence[Mapping[str, Any]] = (),
                               brain_id: str | None = None) -> JsonObject:
        """The host AI proposes a change to the card (a partial card, optionally with ``remove``: entries of
        ``traits``, ``values`` or ``boundaries`` the card holds, to take off); nothing changes until the user
        confirms."""
        return self._request("POST", self._persona_path(brain_id, "/proposals"),
                             json={"changes": dict(changes) if isinstance(changes, Mapping) else changes,
                                   "reason": reason, "source_event_ids": list(source_event_ids),
                                   "source_messages": [dict(reference) for reference in source_messages]})

    def confirm_persona_change(self, proposal_id: str, *, source_event_ids: Sequence[str] = (),
                               source_messages: Sequence[Mapping[str, Any]] = (), conversation_id: str | None = None,
                               brain_id: str | None = None) -> JsonObject:
        """Apply the host AI's open proposal because the user said yes, citing that message (one). For a message not
        recorded yet, ``conversation_id`` names its conversation, so a yes that cannot answer the question asked there
        is refused at once instead of being kept waiting."""
        body = {"source_event_ids": list(source_event_ids),
                "source_messages": [dict(reference) for reference in source_messages]}
        if conversation_id is not None:
            body["conversation_id"] = conversation_id
        return self._request("POST", self._persona_path(brain_id, f"/proposals/{quote(proposal_id, safe='')}/confirm"),
                             json=body)

    def decline_persona_change(self, proposal_id: str, *, brain_id: str | None = None) -> JsonObject:
        """The user said no to the host AI's open proposal."""
        return self._request("POST", self._persona_path(brain_id, f"/proposals/{quote(proposal_id, safe='')}/decline"))

    def _relationship_path(self, brain_id: str | None, suffix: str = "") -> str:
        return f"v1/brains/{quote(self._scope(brain_id=brain_id)['brain_ref'], safe='')}/relationship{suffix}"

    def relationship(self, *, brain_id: str | None = None) -> JsonObject:
        """Familiarity with its reason, boundaries, shared moments, the commitment record, reset markers and the
        ``<membrain-relationship>`` block."""
        return self._request("GET", self._relationship_path(brain_id))

    def relationship_boundaries(self, *, brain_id: str | None = None) -> JsonObject:
        """Current topic boundaries without computing familiarity, shared moments or commitments."""
        return self._request("GET", self._relationship_path(brain_id, "/boundaries"))

    def add_boundary(self, topic: str, aliases: Sequence[str] = (), *, brain_id: str | None = None) -> JsonObject:
        """A topic the user asked the companion not to bring up, with other words for it (e.g. "前任")."""
        return self._request("POST", self._relationship_path(brain_id, "/boundaries"),
                             json={"topic": topic, "aliases": list(aliases)})

    def remove_boundary(self, boundary_id: str, *, brain_id: str | None = None) -> JsonObject:
        return self._request("DELETE", self._relationship_path(brain_id, f"/boundaries/{quote(boundary_id, safe='')}"))

    def acknowledge_commitments(self, note_ids: Sequence[str], *, brain_id: str | None = None) -> JsonObject:
        """Report missed commitments that were shown once, so they are not shown again."""
        return self._request("POST", self._relationship_path(brain_id, "/acknowledge"),
                             json={"note_ids": list(note_ids)[:50]})

    def reset_relationship(self, *, brain_id: str | None = None) -> JsonObject:
        """Erase shared moments and acknowledgements and write a reset marker; the boundaries stay."""
        return self._request("POST", self._relationship_path(brain_id, "/reset"))

    def mood(self, *, brain_id: str | None = None) -> JsonObject:
        """The companion's simulated mood: label, triggers with reasons, when it is back at baseline, pinned."""
        return self._request("GET", f"v1/brains/{quote(self._scope(brain_id=brain_id)['brain_ref'], safe='')}/mood")

    def pin_mood(self, pinned: bool = True, *, brain_id: str | None = None) -> JsonObject:
        """Pin the simulated mood to the persona's baseline (no trigger changes it), or lift the pin."""
        brain = quote(self._scope(brain_id=brain_id)["brain_ref"], safe="")
        return self._request("POST", f"v1/brains/{brain}/mood/pin", json={"pinned": pinned})

    def reset_mood(self, *, brain_id: str | None = None) -> JsonObject:
        """Put the mood back at baseline and write a mood reset marker; earlier events never trigger again."""
        brain = quote(self._scope(brain_id=brain_id)["brain_ref"], safe="")
        return self._request("POST", f"v1/brains/{brain}/mood/reset")

    def following(self, event_ids: Sequence[str]) -> JsonObject:
        brain = self._scope()["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/timeline/following",
                             params=[("event_id", value) for value in event_ids])

    def memory_status(self, brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("GET", f"v1/brains/{quote(brain, safe='')}/status")

    def work(self, brain_id: str | None = None) -> JsonObject:
        brain = self._scope(brain_id=brain_id)["brain_ref"]
        return self._request("POST", f"v1/brains/{quote(brain, safe='')}/work")

    def observe(
        self, text: str, *, conversation_id: str, branch_id: str,
        source_event_key: str, role: str = "user", producer_ref: str = "sdk",
        actor_ref: str | None = None, source_revision: int = 1,
        event_kind: str = "message", interpretation_hint: str = "unknown",
        delivery_state: str = "received", occurred_time: Mapping[str, Any] | None = None,
        speech_act_hint: str = "unknown", parent_source_event_keys: Sequence[str] = (),
        idempotency_key: str | None = None, request_id: str | None = None,
        expected_recording_revision: int | None = None, workspace_ref: str | None = None,
    ) -> JsonObject:
        scope = self._scope(conversation_id, branch_id)
        event = {
            "source_event_key": source_event_key, "source_revision": source_revision,
            "producer_ref": producer_ref, "actor_ref": actor_ref or role,
            "actor_role": role, "event_kind": event_kind,
            "content": {"media_type": "text/plain", "text": text},
            "occurred_time": dict(occurred_time) if occurred_time is not None else {
                "start": None, "end": None, "precision": "unknown", "basis": "unknown",
            },
            "interpretation_hint": interpretation_hint, "delivery_state": delivery_state,
            "speech_act_hint": speech_act_hint,
            "parent_source_event_keys": list(parent_source_event_keys),
        }
        if workspace_ref is not None:  # The project a coding host's session ran in (``membrain.workspace``).
            event["workspace_ref"] = workspace_ref
        return self.action("observe", {
            "idempotency_key": idempotency_key or self._key(
                "observe", [producer_ref, source_event_key, source_revision], scope,
            ),
            "events": [event],
            **({"expected_recording_revision": expected_recording_revision}
               if expected_recording_revision is not None else {}),
        }, target=scope, request_id=request_id)

    def recall(
        self, query: str, *, conversation_id: str | None = None,
        branch_id: str | None = None, intent: str = "explore",
        cue_event_ids: Sequence[str] = (), additional_cues: Sequence[str] = (),
        read_fence: Mapping[str, Any] | None = None, budget: Mapping[str, Any] | None = None,
        request_id: str | None = None, **retrieval: Any,
    ) -> JsonObject:
        return self.action("recall", {
            "query": query, "intent": intent, "cue_event_ids": list(cue_event_ids),
            "additional_cues": list(additional_cues),
            "read_fence": dict(read_fence) if read_fence is not None else default_read_fence(),
            "budget": dict(budget) if budget is not None else default_budget(16000), **retrieval,
        }, conversation_id=conversation_id, branch_id=branch_id, request_id=request_id)

    def inspect(
        self, memory_ids: Sequence[str] = (), *, evidence_refs: Sequence[Mapping[str, Any]] = (),
        include_successors: bool = True, include_corrections: bool = True,
        budget: Mapping[str, Any] | None = None, **scope: Any,
    ) -> JsonObject:
        return self.action("inspect", {
            "memory_ids": list(memory_ids), "evidence_refs": list(evidence_refs),
            "include_successors": include_successors, "include_corrections": include_corrections,
            "budget": dict(budget) if budget is not None else default_budget(16000),
        }, **scope)

    def prepare(
        self, turn_id: str, *, conversation_id: str, branch_id: str,
        latest_input_event_ids: Sequence[str] = (), read_fence: Mapping[str, Any] | None = None,
        budget: Mapping[str, Any] | None = None, capabilities: Mapping[str, Any] | None = None,
        evidence_mode: str | None = None, evidence_cutoff: Mapping[str, Any] | None = None,
        recent_event_limit: int | None = None, recall_plan: Mapping[str, Any] | None = None,
        expected_dependency_generation: int | None = None,
        assess_orientation: bool | None = None,
        request_id: str | None = None,
    ) -> JsonObject:
        payload = {
            "turn_id": turn_id, "latest_input_event_ids": list(latest_input_event_ids),
            "read_fence": dict(read_fence) if read_fence is not None else default_read_fence(),
            "budget": dict(budget) if budget is not None else default_budget(),
            "capabilities": dict(capabilities) if capabilities is not None else integration_capabilities(),
        }
        if evidence_mode is not None:
            payload["evidence_mode"] = evidence_mode
        if recent_event_limit is not None:
            payload["recent_event_limit"] = recent_event_limit
        if recall_plan is not None:
            payload["recall_plan"] = dict(recall_plan)
        if expected_dependency_generation is not None:
            payload["expected_dependency_generation"] = expected_dependency_generation
        if evidence_cutoff is not None:
            payload["evidence_cutoff"] = dict(evidence_cutoff)
        if assess_orientation is not None:
            payload["assess_orientation"] = assess_orientation
        return self.action("prepare", payload, conversation_id=conversation_id,
                           branch_id=branch_id, request_id=request_id)

    def commit(
        self, turn_id: str, *, conversation_id: str, branch_id: str,
        expected_working_revision: int, delivered_event_ids: Sequence[str] = (),
        proposed_items: Sequence[Mapping[str, Any]] = (),
        proposed_open_loops: Sequence[Mapping[str, Any]] = (),
        assertion_proposals: Sequence[Mapping[str, Any]] = (),
        recall_feedback: Sequence[Mapping[str, Any]] = (),
        idempotency_key: str | None = None, request_id: str | None = None,
    ) -> JsonObject:
        scope = self._scope(conversation_id, branch_id)
        return self.action("commit", {
            "turn_id": turn_id, "idempotency_key": idempotency_key or self._key("commit", turn_id, scope),
            "expected_working_revision": expected_working_revision,
            "delivered_event_ids": list(delivered_event_ids), "proposed_items": list(proposed_items),
            "proposed_open_loops": list(proposed_open_loops),
            "assertion_proposals": list(assertion_proposals), "recall_feedback": list(recall_feedback),
        }, target=scope, request_id=request_id)

    def checkpoint(
        self, *, conversation_id: str, branch_id: str,
        expected_working_revision: int, through_sequence: int, reason: str = "manual",
        request_id: str | None = None,
    ) -> JsonObject:
        return self.action("checkpoint", {
            "expected_working_revision": expected_working_revision,
            "through_sequence": through_sequence, "reason": reason,
        }, conversation_id=conversation_id, branch_id=branch_id, request_id=request_id)

    def correct(
        self, memory_id: str, *, expected_revision: int, expected_dependency_generation: int,
        correction_event_ids: Sequence[str], operation: str,
        replacement: Mapping[str, Any] | None = None, idempotency_key: str | None = None,
        conversation_id: str | None = None, branch_id: str | None = None,
        request_id: str | None = None,
    ) -> JsonObject:
        scope = self._scope(conversation_id, branch_id)
        payload = {
            "memory_id": memory_id, "expected_revision": expected_revision,
            "expected_dependency_generation": expected_dependency_generation,
            "correction_event_ids": list(correction_event_ids), "operation": operation,
            "idempotency_key": idempotency_key or self._key(
                "correct", [memory_id, expected_revision, list(correction_event_ids)], scope,
            ),
        }
        if replacement is not None:
            payload["replacement"] = dict(replacement)
        return self.action("correct", payload, target=scope, request_id=request_id)

    def forget(
        self, ids: Sequence[str], *, kind: str, mode: str, expected_scope_generation: int,
        expected_durable_sequence: int | None = None,
        idempotency_key: str | None = None, conversation_id: str | None = None,
        branch_id: str | None = None, request_id: str | None = None,
    ) -> JsonObject:
        scope = self._scope(conversation_id, branch_id)
        targets = list(ids)
        identity = [kind, targets, mode, expected_scope_generation]
        payload: JsonObject = {
            "selector": {"kind": kind, "ids": targets}, "mode": mode,
            "expected_scope_generation": expected_scope_generation,
        }
        if expected_durable_sequence is not None:
            identity.append(expected_durable_sequence)
            payload["expected_durable_sequence"] = expected_durable_sequence
        payload["idempotency_key"] = idempotency_key or self._key("forget", identity, scope)
        return self.action("forget", payload, target=scope, request_id=request_id)

    def export(
        self, *, include_events: bool = True, include_working_states: bool = True,
        include_assertions: bool = True, budget: Mapping[str, Any] | None = None,
        **scope: Any,
    ) -> JsonObject:
        return self.action("export", {
            "include_events": include_events, "include_working_states": include_working_states,
            "include_assertions": include_assertions, "include_provenance": True,
            "include_tombstones": True,
            "budget": dict(budget) if budget is not None else default_budget(),
        }, **scope)

    def restore(
        self, uploaded_archive_ref: str, *, expected_manifest_sha256: str,
        expected_scope_generation: int, mode: str = "merge_authorized_brain",
        budget: Mapping[str, Any] | None = None, **scope: Any,
    ) -> JsonObject:
        return self.action("restore", {
            "uploaded_archive_ref": uploaded_archive_ref,
            "expected_manifest_sha256": expected_manifest_sha256, "mode": mode,
            "apply_current_tombstones": True, "expected_scope_generation": expected_scope_generation,
            "budget": dict(budget) if budget is not None else default_budget(),
        }, **scope)
