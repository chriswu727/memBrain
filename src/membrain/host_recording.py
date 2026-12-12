"""Capture-time recording policy; replay never refreshes a record's revision."""

import json
import math
import re
import unicodedata
from contextlib import nullcontext
from pathlib import Path
from secrets import compare_digest

from .client import MemoryActionError
from .helpers import digest
from .local_profile import profile_lock

CAPTURE_FIELD = {"recording_capture": {
    "type": "string", "maxLength": 130,
    "description": "Copy recording_capture from this turn's membrain-source block. Never reuse another turn's value."}}


def save_note(directory, client, text, *, recording_capture=None, user_id=None, **fields):
    import httpx

    from .notes import save_note as write

    try:
        revision = note_revision(directory, client, recording_capture, user_id)
        result = write(client, text, expected_recording_revision=revision, **fields)
        if fields.get("shared") or fields.get("moment") or (fields.get("affect") or {}).get("basis") == "reported":
            from .host import companion_tool_used

            companion_tool_used(directory, recording_capture)  # A quiet session's next prompt brings the companion.
        return result
    except ValueError as error:
        return {"error": str(error)}
    except MemoryActionError as error:
        if error.code not in ("recording_paused", "recording_stale"):
            raise
        return {"error": str(error), "code": error.code}
    except httpx.HTTPStatusError as error:
        try:
            rejected = error.response.json()["error"]
        except (ValueError, KeyError, TypeError):
            raise error
        if not isinstance(rejected, dict) or rejected.get("code") not in ("recording_paused", "recording_stale"):
            raise
        return {"error": rejected["message"], "code": rejected["code"]}


def note_capture(session, record, nonce):
    from .host_turns import key

    if not nonce:
        return None
    return ".".join((digest(["session", session])[:32], key(record), nonce))


def capture_marker(capture):
    """The session ledger a well-formed recording capture belongs to, or ``None``. It only names the conversation
    for a pause check; ``note_revision`` still decides whether the capture is valid."""
    if isinstance(capture, str) and re.fullmatch(r"[a-f0-9]{32}\.[a-f0-9]{64}\.[a-f0-9]{32}", capture):
        return capture.split(".")[0]
    return None


def note_revision(directory, client, capture, user_id=None):
    from .host import paused, state_directory

    if capture_marker(capture) is None:
        raise ValueError("Saving memory requires recording_capture from the original turn's membrain-source block.")
    marker, identity, nonce = capture.split(".")
    root = state_directory(directory)
    with profile_lock(root / "session-state-lock", timeout=5):
        if paused(directory, user_id, marker=marker):
            raise ValueError("Recording is paused. Resume before saving agent notes.")
        try:
            state = json.loads((root / "sessions" / (marker + ".json")).read_text(encoding="utf-8"))
            entry = state["turns"][identity]
            valid = (entry["owner"] == user_id and not entry.get("paused")
                     and compare_digest(entry.get("note_capture", ""), nonce))
            recording = entry.get("recording")
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            valid, recording = False, None
        if not valid:
            raise ValueError("The original turn's recording permission is unavailable or revoked. Do not retry with another turn's capture.")
        return captured_revision(client, recording)


def _target(client):
    http = getattr(client, "_http", None)
    return digest([client.brain_id, str(http.base_url) if http else None,
                   http.headers.get("Authorization") if http else None,
                   http.headers.get("X-Memory-Recovery-Epoch") if http else None])


def local_target(directory, user_id=None):
    """The recording target (``_target``) the local profile resolves to for one owner, computed from local files
    without contacting the service. None when no profile resolves (not installed yet, or unreadable)."""
    import httpx

    from .host import user_brain_id
    from .local_profile import load_profile
    from .recovery_profile import load_binding

    try:
        if not (Path(directory) / "profile.json").exists():
            return None
        profile = load_profile(directory)
        binding = load_binding(profile)
        # The same values a client opened on this profile sends (``MemoryClient`` and ``open_client``).
        return digest([user_brain_id(user_id) if user_id is not None else profile.brain_id,
                       str(httpx.URL(profile.base_url.rstrip("/") + "/")), f"Bearer {profile.api_key}",
                       (binding["recovery_epoch"] or None) if binding else None])
    except Exception:
        return None


def outcome_target(directory, user_id=None, recording=None):
    """The target a recording outcome is bound to: the one the turn's capture was stamped with, else the one the
    local profile resolves to now. Outcomes seen before any installation exists carry none."""
    captured = recording.get("target") if isinstance(recording, dict) else None
    return captured if isinstance(captured, str) else local_target(directory, user_id)


def _valid(policy):
    return (isinstance(policy, dict) and type(policy.get("paused")) is bool
            and type(policy.get("revision")) is int and 0 <= policy["revision"] <= 2**53 - 1)


def status(directory, client=None, user_id=None):
    from .host import _write_state, log, state_directory

    root = Path(directory) / "plugin"
    path = root / "recording-policies" / (digest([user_id]) + ".json")

    def cached():
        try:
            policy = json.loads(path.read_text(encoding="utf-8"))
            if _valid(policy) and isinstance(policy.get("target"), str):
                return {**policy, "availability": "cached"}
        except FileNotFoundError:
            return {"paused": False, "revision": 0, "target": None, "availability": "unknown"}
        except (OSError, ValueError):
            pass
        return {"paused": True, "revision": 0, "target": None, "availability": "unknown"}

    reader = getattr(client, "recording_status", None)
    if not callable(reader):
        return cached()
    try:
        policy = reader()
        if not _valid(policy):
            raise ValueError("Invalid recording policy response.")
        policy = {"paused": policy["paused"], "revision": policy["revision"], "target": _target(client)}
        with profile_lock(state_directory(directory) / "recording-policy-lock", timeout=5):
            previous = cached()
            if previous["target"] == policy["target"] and previous["revision"] > policy["revision"]:
                return previous
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_state(path, policy)
        from .host_erasure import reconcile

        try:
            reconcile(directory, client, user_id, revision=policy["revision"])
        except Exception as error:
            log(directory, f"local erasure reconciliation pending: {type(error).__name__}")
        return {**policy, "availability": "current"}
    except Exception as error:
        log(directory, f"recording policy unavailable: {type(error).__name__}")
        return cached()


def stamp(record, policy):
    record["_recording"] = {"revision": policy["revision"], "target": policy["target"]}


def captured_revision(client, token):
    if (not isinstance(token, dict) or type(token.get("revision")) is not int
            or not 0 <= token["revision"] <= 2**53 - 1
            or token.get("target") not in (None, _target(client))):
        raise MemoryActionError({"error": {"code": "recording_stale", "retryable": False,
                                           "message": "The captured recording policy is unavailable for this target."}})
    return token["revision"]


def observe(client, record):
    values = {key: value for key, value in record.items() if key not in ("_user", "_recording")}
    revision = captured_revision(client, record.get("_recording", {"revision": 0, "target": None}))
    if callable(getattr(client, "recording_status", None)):
        values["expected_recording_revision"] = revision
    return client.observe(**values)


def notice(policy, not_ready=None, *, local_paused=False):
    """Explain service availability without promising to queue messages excluded by a local control."""
    if policy.get("availability", "current") != "current":
        cause = (not_ready or {}).get("cause")
        blocked = local_paused or policy["paused"]
        service = ""
        if cause == "port_conflict":
            service = f"memBrain cannot start: another program is using port {not_ready['port']}, which it needs. "
            if not blocked:
                return (service + "Recording is unconfirmed. Messages may be queued locally. "
                        "Recall is unavailable. Tell the user once.")
        elif cause in ("starting", "restarting"):
            service = ("memBrain is " + ("starting" if cause == "starting" else "restarting after an update")
                       + ", so nothing can be recalled yet")
            if not blocked:
                return service + ". Recording is unconfirmed. Messages may be queued for memory."
            service += ". "
        if policy["paused"]:
            return (service + "Current server recording state is unknown. Local capture remains blocked by the last "
                    "known policy or unreadable policy metadata. Reconnect to confirm it; local resume does not "
                    "change server recording controls.")
        if local_paused:
            return service + "Current server recording state is unknown."
        return "memBrain cannot confirm its recording state right now; new messages may be queued for memory."
    if policy["paused"]:
        return ("Recording is paused by the memory service for this brain. New messages are not being "
                "remembered. Local resume cannot change this policy; reconnect and use the server recording "
                "controls to resume it explicitly.")
    return ""


def control_status(directory, user_id=None):
    """Report separate control snapshots; cached protection is not current server authority."""
    from . import host

    client = None
    try:
        client = host.ready_client(directory, user_id)
        policy = status(directory, client, user_id)
    except Exception as error:
        host.log(directory, f"recording control unavailable: {type(error).__name__}")
        policy = status(directory, user_id=user_id)
    finally:
        if callable(getattr(client, "close", None)):
            client.close()

    server = {"scope": "brain", "state": "unknown", "availability": policy["availability"],
              "last_known_paused": policy["paused"] if policy["availability"] != "unknown" else None,
              "revision": policy["revision"] if policy["availability"] != "unknown" else None}
    if policy["availability"] == "current":
        server["state"] = "paused" if policy["paused"] else "on"
    controls = []
    owners = [None]
    if host.is_roleplay(user_id):
        owners.append(host.real_life_user(user_id))
    if user_id is not None:
        owners.append(user_id)
    blocked = policy["paused"]
    try:
        root = Path(directory) / "plugin"
        lock = profile_lock(root / "session-state-lock", timeout=5) if root.exists() else nullcontext()
        with lock:
            for owner in dict.fromkeys(owners):
                path = host._pause_file(directory, owner, create=False)
                scope = "installation" if owner is None else "user"
                if not host._paused_file(path, cleanup=False):
                    controls.append({"scope": scope, "state": "on"})
                    continue
                blocked = True
                try:
                    value = json.loads(path.read_text(encoding="utf-8"))
                    until = value.get("until")
                    if until is not None and (type(until) not in (int, float) or not math.isfinite(until)):
                        raise ValueError("Invalid expiry")
                    controls.append({"scope": "conversations" if "conversations" in value else scope,
                                     "applies_to": scope, "state": "paused", "until": until})
                except (OSError, ValueError, AttributeError, OverflowError):
                    controls.append({"scope": scope, "state": "unknown", "reason": "local_state_unreadable"})
    except Exception as error:
        host.log(directory, f"local recording control unavailable: {type(error).__name__}")
        blocked = True
        controls = [{"scope": "local", "state": "unknown", "reason": "local_state_unavailable"}]
    states = [server["state"], *(control["state"] for control in controls)]
    effective = "paused" if "paused" in states else "unknown" if "unknown" in states else "on"
    return {"recording": effective, "capture_blocked": blocked,
            "controls": {"server": server, "local": controls}}


def status_text(status: dict) -> str:
    """Describe the brain and local controls separately when the terminal has no conversation to check."""
    controls = status.get("controls")
    if not controls or status.get("recording") == "on":
        recording = status.get("recording")
        return f"Recording: {recording}." if isinstance(recording, str) else ""

    server = controls["server"]
    parts = [f"Recording: server state for this brain is {server['state']}."]
    if server["state"] == "unknown":
        if server.get("last_known_paused"):
            parts.append("The last known server pause still blocks capture.")
        elif status.get("capture_blocked") and all(item["state"] == "on" for item in controls["local"]):
            parts.append("Unreadable server policy data blocks local capture.")
    for control in controls["local"]:
        if control["state"] == "unknown":
            parts.append("The local setting is unavailable, so capture is blocked.")
        elif control["state"] == "paused":
            scope = {"conversations": "for the affected conversations only",
                     "user": "for this user", "installation": "on this computer"}[control["scope"]]
            parts.append(f"Local capture is paused {scope}.")
    return " ".join(parts)


def _control_result(directory, result, user_id):
    return {**result, "local_recording": result["recording"], **control_status(directory, user_id)}


def pause(directory, hours=None, user_id=None, *, conversation=False, session=None, roleplay=None):
    from . import host

    result = host.pause(directory, hours, user_id, conversation=conversation, session=session)
    return _control_result(directory, result, host.roleplay_user(user_id, roleplay))


REQUEST_FIELD = {"request": {
    "type": "string",
    "description": "The user's own words asking you not to remember or store something, copied from their current "
                   "message."}}
PAUSE_REFUSAL = ("Pause only when the user asks you not to remember or store something. Pass request: their own "
                 "words, copied from their current message. Nothing was paused.")
REQUEST_MISSING = "pause_request_missing"
REQUEST_NOT_IN_MESSAGE = "pause_request_not_in_message"


def _normal(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _edge(character):
    return character.isspace() or unicodedata.category(character)[0] == "P" or character in "`´"


def _quoted(text):
    """A quotation as compared with the user's message: normalised, without surrounding quotes and punctuation."""
    text = _normal(text)
    start, end = 0, len(text)
    while start < end and _edge(text[start]):
        start += 1
    while end > start and _edge(text[end - 1]):
        end -= 1
    return text[start:end]


def pause_refusal(directory, request, user_id=None):
    """Why a host AI's pause is refused, or ``None``. ``request`` must be the user's own words asking not to be
    remembered: at least two characters, contained in the user message of a turn in progress when one is known
    (``host.messages_in_progress``). A host that stages no message is trusted with the words alone, and so is one
    whose current message was not kept (excluded when it arrived), since that text cannot be compared.

    A host AI once paused recording on its own after its answer was written, with no arguments and no reasoning
    (evaluations/maturity-sixth-attempt-stop-2026-11-16.md): such a slip must not silently end recording."""
    from . import host
    from .privacy import scrub

    quoted = [_quoted(text) for text in dict.fromkeys((request, scrub(request)))] if isinstance(request, str) else []
    quoted = [text for text in quoted if len(text.replace(" ", "")) >= 2]
    if not quoted:
        return {"error": PAUSE_REFUSAL, "code": REQUEST_MISSING}
    messages = host.messages_in_progress(directory, user_id)
    if not messages or None in messages:
        return None
    if any(text in _normal(message) for message in messages for text in quoted):
        return None
    return {"error": PAUSE_REFUSAL, "code": REQUEST_NOT_IN_MESSAGE}


def _pause_note(result, hours):
    if result.get("scope") == "this conversation":
        told = "this conversation is no longer being recorded"
    elif hours is not None:
        hours = float(hours)
        told = f"nothing is being recorded for the next {hours:g} hour{'' if hours == 1 else 's'}"
    else:
        told = "nothing is being recorded until they say to start again"
    return f"Tell the user in a few words that {told}."


def agent_pause(directory, request, hours=None, user_id=None, *, conversation=False, session=None, roleplay=None):
    """The pause tool of a host AI (``memory_pause``, ``membrain_pause``, ``membrain plugin tool pause``): ``pause``
    once ``pause_refusal`` allows it, with a note asking the AI to tell the user, so a wrong pause is seen and can be
    undone. A refused call changes nothing. The user's own controls (the CLI, the memory page, the service's
    recording controls) call ``pause`` directly and need no quotation."""
    from . import host

    with profile_lock(host.state_directory(directory) / "session-state-lock", timeout=5):
        refused = pause_refusal(directory, request, user_id)
        if refused:
            return refused
        result = pause(directory, hours, user_id, conversation=conversation, session=session, roleplay=roleplay)
    return {**result, "note": _pause_note(result, hours)}


def resume(directory, user_id=None, *, current_turn=False, session=None, roleplay=None):
    from . import host

    result = host.resume(directory, user_id, current_turn=current_turn, session=session)
    return _control_result(directory, result, host.roleplay_user(user_id, roleplay))
