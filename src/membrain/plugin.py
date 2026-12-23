"""Claude Code and Codex adapter: hook commands over the host-independent operations in ``membrain.host``.

Hooks never own the host's turn and always exit 0. ``SessionStart`` adds saved notes and recent history,
``UserPromptSubmit`` adds related earlier messages and stages the prompt, and ``Stop`` stores the prompt
and the reply together and keeps the exchange's recording outcome for ``membrain plugin outcome`` (hook output is
unchanged). Before the runtime is installed, hooks skip recording. Legacy bootstrap queues
are imported with privacy filtering on the next start. Codex runs the same hooks with the
same input fields, except that it identifies a turn by ``turn_id`` instead of ``prompt_id``. Each hook's ``cwd``
names the project the session runs in: its label (``membrain.workspace``), never the path, is kept with each message
and marks what reaches the session from other projects.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import host, host_receipts, host_recording, manner_feedback, persona_tool
from .host import (  # noqa: F401  (re-exported for callers of the previous plugin API)
    CONTEXT_CHARACTERS,
    HISTORY_CHARACTERS,
    HISTORY_ITEM_CHARACTERS,
    MAX_MESSAGES,
    MESSAGE_CHARACTERS,
    NOTES_NOTICE,
    PRODUCER,
    RECALL_TOKENS,
    SESSION_CONTEXT_CHARACTERS,
    compact_message,
    ensure_installation,
    fetch_model,
    profile_directory,
    recall,
    recall_budget,
    recall_context,
    render_context,
    render_history,
    semantic_state,
)
from .local_profile import brief_profile_waits

MAX_INPUT_BYTES = 4 * 1024 * 1024
PRODUCERS = {"claude-code": PRODUCER, "codex": "membrain-codex", "openclaw": "membrain-openclaw",
             "workbuddy": "membrain-workbuddy"}
TRANSCRIPT_TAIL_BYTES = 2 * 1024 * 1024
# Hosts that run the MCP bridge use its tool names; others call ``membrain plugin tool`` under these names.
# ``persona_command``: the host has the /membrain:persona slash command (only Claude Code's plugin format has one).
# ``note_page``: the host's AI has a shell on the user's machine, so the notes block tells it how to open the memory
# page at a note (``host.page_command``). Not OpenClaw, whose AI talks to people who are not the owner.
HOST_TOOLS = {"openclaw": {"note": "membrain_note", "recall": "membrain_search", "pause": "membrain_pause",
                           "resume": "membrain_resume", "consolidate": "membrain_consolidate",
                           "replies": "my_replies", "persona": "membrain_persona",
                           "manner_feedback": "membrain_manner_feedback"},
              "claude-code": {**host.TOOL_NAMES, "persona_command": "/membrain:persona", "note_page": True},
              "codex": {**host.TOOL_NAMES, "note_page": True},
              "workbuddy": {**host.TOOL_NAMES, "note_page": True}}
TOOLS = ("note", "search", "pause", "resume", "boundary", "consolidate", "manner_feedback", "persona")
# Hosts that put their own memory files in the prompt; notes imported from them are not shown to them again.
HOST_SKIPS = {"codex": ("codex",), "openclaw": ("openclaw",)}
# Coding hosts: the companion is on but quiet until the conversation turns casual or emotional (owner, 2026-11-19;
# ``host.companion_handed``). OpenClaw talks to people in chat apps, so it is not one.
CODING_HOSTS = ("claude-code", "codex", "workbuddy")


def _conversation(payload: dict) -> str:
    session = payload.get("session_id")
    if not isinstance(session, str) or not 1 <= len(session) <= 200:
        raise ValueError("Hook input has no usable session_id.")
    return session


def _turn(payload: dict) -> str | None:
    turn = payload.get("prompt_id") or payload.get("turn_id")
    return turn if isinstance(turn, str) and 1 <= len(turn) <= 120 else None


def _workspace(payload: dict) -> str | None:
    """The label of the project the session runs in, from the hook's ``cwd`` (``membrain.workspace``); never the
    path itself."""
    from .workspace import label

    return label(payload.get("cwd"))


def _user(payload: dict) -> str | None:
    """The person a hook or tool call belongs to, for hosts that talk to more than their owner (OpenClaw).

    Absent for the owner, whose memory is shared with their other hosts. Set by the host's own plugin code,
    not by anything the person writes.
    """
    user = payload.get("membrain_user")
    return user.strip() if isinstance(user, str) and user.strip() else None


def _import_host_queue(directory: Path, producer: str = PRODUCER) -> int:
    """Import bootstrap queues left by older plugins, filtering each record before spooling it."""
    root = os.environ.get("CLAUDE_PLUGIN_DATA") or os.environ.get("PLUGIN_DATA")  # Codex sets both.
    if not root:
        return 0
    queue = Path(root) / "pending-hooks.jsonl"
    if not queue.exists():
        return 0
    claimed = queue.with_name(f"pending-hooks.importing-{os.getpid()}-{time.time_ns()}.jsonl")
    try:
        os.replace(queue, claimed)  # New appends start a fresh file; this process owns the claimed one.
    except OSError:
        return 0
    imported = 0
    for line in claimed.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            payload = json.loads(line)
            if isinstance(payload.get("prompt"), str) and payload["prompt"].strip():
                role, text = "user", payload["prompt"]
            elif isinstance(payload.get("last_assistant_message"), str) and payload["last_assistant_message"].strip():
                role, text = "assistant", payload["last_assistant_message"]
            else:
                continue
            record = host.message_record(_conversation(payload), role, text, turn_id=_turn(payload),
                                         producer=producer, workspace=_workspace(payload))
        except (ValueError, AttributeError):
            continue  # A torn or unrelated line cannot be recorded and must not block the rest.
        if host.deliver(directory, None, record):  # Spooled in order; replayed by the next ready call.
            imported += 1
    claimed.unlink(missing_ok=True)
    return imported


def start(directory: Path) -> dict:
    imported = _import_host_queue(directory)
    result = host.start(directory)
    result["host_queue_imported"] = imported
    return result


def session_start(payload: dict, directory: Path, producer: str = PRODUCER) -> str | None:
    _import_host_queue(directory, producer)
    name = next((key for key, value in PRODUCERS.items() if value == producer), "claude-code")
    try:
        from .lifecycle import record_host

        record_host(directory, name)  # Where this host keeps the plugin, for status and uninstall.
    except OSError:
        pass
    return host.session_context(directory, _conversation(payload), tools=HOST_TOOLS.get(name, host.TOOL_NAMES),
                                skip_imports_from=HOST_SKIPS.get(name, ()), user_id=_user(payload),
                                quiet=name in CODING_HOSTS, workspace=_workspace(payload))


def user_prompt(payload: dict, directory: Path, producer: str = PRODUCER) -> str | None:
    _import_host_queue(directory, producer)
    name = next((key for key, value in PRODUCERS.items() if value == producer), "claude-code")
    session = _conversation(payload)
    return host.prompt_context(directory, session, payload.get("prompt"), turn_id=_turn(payload),
                               producer=producer, include_source=True, tools=HOST_TOOLS.get(name, host.TOOL_NAMES),
                               user_id=_user(payload), quiet=name in CODING_HOSTS,
                               unkept=unkept_messages(payload, directory, session), workspace=_workspace(payload))


def unkept_messages(payload: dict, directory: Path, session: str) -> int:
    """How many of this conversation's earlier messages memBrain never saw, because it was not running yet.

    Only while the runtime has staged no message of this conversation (a stop hook that found nothing staged does not
    count), and only messages from the transcript dated within the time a session's state is kept: an older message
    may have been seen under state that has since been removed, so it is not counted.
    """
    if host.session_state(directory, session).get("turns_managed"):
        return 0
    cutoff = time.time() - host.SESSION_MARKER_SECONDS + 3600
    prompt = payload.get("prompt").strip() if isinstance(payload.get("prompt"), str) else None
    count, newest = 0, True
    for role, text, entry in _transcript_tail(payload.get("transcript_path"), entries=True):
        if role != "user":
            continue
        if newest and text.strip() == prompt:
            newest = False  # The current message, when the host has written it already.
            continue
        newest = False
        stripped = text.lstrip()
        if stripped.startswith(("<command-", "<local-command", "[Request interrupted")) or host.is_command(stripped):
            continue  # Slash commands, their output and interruptions are not messages to remember.
        try:
            when = datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if when >= cutoff:
            count += 1
    return count


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content
                         if isinstance(part, dict) and part.get("type") in ("text", "output_text")
                         and isinstance(part.get("text"), str))
    return ""


def last_assistant_message(transcript: str | None) -> str | None:
    """The final reply in a host transcript (JSON lines), for hosts whose Stop hook does not include it.

    Reads entries shaped like Claude Code's (``{"type": "assistant", "message": {...}}``) or plain chat messages
    (``{"role": "assistant", "content": ...}``), newest first, and stops at the user's prompt.
    """
    for role, text in _transcript_tail(transcript):
        if role == "assistant":
            return text
        if role == "user":
            return None  # The prompt came after the last reply: this turn has no text reply.
    return None


def last_user_message(transcript: str | None) -> str | None:
    """The user's latest prompt in a host transcript; tool results carry no text and are passed over."""
    return next((text for role, text in _transcript_tail(transcript) if role == "user"), None)


def _transcript_tail(transcript: str | None, *, entries: bool = False):
    """(role, text) of the transcript's last entries that have text, newest first; with ``entries``, each entry too."""
    if not isinstance(transcript, str) or not transcript:
        return
    try:
        with open(transcript, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - TRANSCRIPT_TAIL_BYTES))
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isMeta") or entry.get("isCompactSummary"):
            continue  # Claude Code's own notices and compaction summaries are not the user's words.
        message = entry.get("message") if isinstance(entry.get("message"), dict) else entry
        role = message.get("role") or entry.get("type")
        text = _text(message.get("content"))
        if role in ("assistant", "user") and text.strip():
            yield (role, text, entry) if entries else (role, text)


def stop(payload: dict, directory: Path, producer: str = PRODUCER) -> None:
    _import_host_queue(directory, producer)
    reply = payload.get("last_assistant_message")
    if not isinstance(reply, str) or not reply.strip():
        reply = last_assistant_message(payload.get("transcript_path"))
    session = _conversation(payload)
    # A message sent while paused is not kept; when the agent resumed at its request, store it from the transcript.
    prompt = None
    if host.turn_resumed(directory, session, user_id=_user(payload), producer=producer, turn_id=_turn(payload)):
        prompt = payload.get("prompt") if isinstance(payload.get("prompt"), str) else None
        prompt = prompt or last_user_message(payload.get("transcript_path"))
    receipt = {}
    host.finish_turn(directory, session, reply, turn_id=_turn(payload), producer=producer,
                     user_id=_user(payload), prompt=prompt, receipt=receipt, workspace=_workspace(payload))
    if host_receipts.needs_attention(receipt):
        # States and reasons only. The outcome itself stays queryable: membrain plugin outcome.
        host.log(directory, "recording outcome needs attention: " + host_receipts.summary(receipt))


HANDLERS = {
    "session-start": ("SessionStart", session_start),
    "user-prompt": ("UserPromptSubmit", user_prompt),
    "stop": ("Stop", stop),
}


def _write_json(value) -> None:
    """Host protocols use UTF-8 pipes even when the Windows console uses another encoding."""
    text = json.dumps(value, ensure_ascii=False)
    binary = getattr(sys.stdout, "buffer", None)
    if binary is not None:
        binary.write(text.encode("utf-8"))
        binary.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def run_hook(event: str, directory: Path | None = None, stream=None, *, host_name: str = "claude-code") -> int:
    """Run one hook. Always returns 0 so a memory failure never blocks the host."""
    directory = profile_directory(directory)
    try:
        raw = (stream or sys.stdin.buffer).read(MAX_INPUT_BYTES + 1)
        payload = json.loads(raw) if raw and len(raw) <= MAX_INPUT_BYTES else None
    except (ValueError, OSError):
        payload = None
    if not isinstance(payload, dict) or event not in HANDLERS:
        return 0
    name, handler = HANDLERS[event]
    try:
        # A hook runs inside the host's turn: while a first start holds the profile, memory counts as starting and
        # the message is queued, instead of the hook waiting until the host stops it with nothing kept.
        with brief_profile_waits():
            context = handler(payload, directory, PRODUCERS[host_name])
    except Exception:
        host.log(directory, f"{event} failed: {traceback.format_exc(limit=3)}")
        return 0
    output = {"hookSpecificOutput": {"hookEventName": name, "additionalContext": context}} if context else {}
    if _user(payload):
        # Tells the host plugin this runtime kept the turn in that person's memory; older runtimes say nothing.
        output["membrainUser"] = _user(payload)
    if output:
        _write_json(output)
    return 0


def run_tool(name: str, directory: Path | None = None, stream=None) -> int:
    """Run one memory tool for hosts without MCP: JSON arguments on stdin, a JSON result on stdout."""
    from .host_recording import save_note
    from .notes import note_fields

    directory = profile_directory(directory)
    try:
        raw = (stream or sys.stdin.buffer).read(MAX_INPUT_BYTES + 1)
        arguments = json.loads(raw) if raw.strip() else {}
        if not isinstance(arguments, dict) or name not in TOOLS:
            raise ValueError("Tool arguments must be a JSON object.")
        user = _user(arguments)
        if name == "pause":
            result = host_recording.agent_pause(directory, arguments.get("request"), arguments.get("hours"),
                                                user_id=user, conversation=not arguments.get("until_resumed"))
        elif name == "resume":
            result = host_recording.resume(directory, user_id=user, current_turn=True,
                                 session=_conversation(arguments) if "session_id" in arguments else None)
        elif name == "note" and host.paused(
                directory, user, marker=host_recording.capture_marker(arguments.get("recording_capture"))):
            result = {"error": "Recording is paused. Resume before saving agent notes."}
        elif name == "consolidate" and host.paused(directory, user):
            result = {"error": host.CONSOLIDATION_PAUSED}
        elif name == "manner_feedback" and manner_feedback.refusal(directory, user, arguments.get("recording_capture")):
            result = manner_feedback.refusal(directory, user, arguments.get("recording_capture"))
        elif name == "persona" and persona_tool.refusal(directory, arguments.get("action"), user,
                                                        arguments.get("recording_capture")):
            result = persona_tool.refusal(directory, arguments.get("action"), user, arguments.get("recording_capture"))
        else:
            client = host.ready_client(directory, user)
            if client is None:
                host.start_in_background(directory)
                result = {"error": "memBrain is starting; try again in a few seconds."}
            else:
                with client:
                    if name == "note":
                        result = save_note(directory, client, host.scrub(str(arguments.get("text") or "")),
                                           replaces=tuple(arguments.get("replaces") or ()),
                                           source_event_ids=arguments.get("source_event_ids") or (),
                                           source_messages=arguments.get("source_messages") or (),
                                           recording_capture=arguments.get("recording_capture"), user_id=user,
                                           **note_fields(arguments))
                    elif name == "boundary":
                        saved = client.add_boundary(arguments.get("topic", ""), arguments.get("aliases") or ())
                        result = {"boundaries": saved.get("boundaries", [])}
                    elif name == "manner_feedback":
                        result = manner_feedback.report(
                            directory, client, arguments.get("kind"),
                            source_event_ids=arguments.get("source_event_ids") or (),
                            source_messages=arguments.get("source_messages") or (),
                            user_id=user, recording_capture=arguments.get("recording_capture"))
                    elif name == "persona":
                        result = persona_tool.run(
                            directory, client, arguments.get("action"), preset=arguments.get("preset"),
                            changes=arguments.get("changes"), reason=arguments.get("reason"),
                            proposal_id=arguments.get("proposal_id"),
                            source_event_ids=arguments.get("source_event_ids") or (),
                            source_messages=arguments.get("source_messages") or (),
                            user_id=user, recording_capture=arguments.get("recording_capture"))
                    elif name == "consolidate":
                        # A new process per call remembers no batch: the AI passes back the batch's number.
                        result = host.consolidate(client, arguments.get("cues"), arguments.get("reviewed_through"))
                    else:
                        found = host.recall_context(client, host.scrub(str(arguments.get("query") or "")),
                                                    current_conversation=arguments.get("session_id"),
                                                    replies=arguments.get("my_replies") is True, deliberate=True,
                                                    notes=True, related=arguments.get("related") is True)
                        result = {"context": found or "No matching records."}
    except Exception as error:  # A tool reports failure to the model instead of crashing the host.
        result = {"error": str(error) if isinstance(error, ValueError) else type(error).__name__}
    _write_json(result)
    return 0
