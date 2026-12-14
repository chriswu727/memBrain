"""Label only complete groups of first-person reports already visible to the host."""

_HINTS = {
    "pattern": "repeated use for the same purpose",
    "uncertain": "differing choices with no clear resolution",
    "changed": "a switch, with earlier use kept separate",
    "stopped": "that use stopped, with no replacement assumed",
    "exception": "a one-off exception",
}
_NOTICE = "Tentative interpretation of the cited reports only. Current choice unconfirmed."


def witness(original, shown, qualifier):
    """A semantic window can serve as evidence only when it still contains the entire original."""
    if (original.get("actor_role") != "user" or original.get("superseded_by")
            or not original.get("conversation_id") or not original.get("recorded_at")
            or type(original.get("sequence")) is not int):
        return None
    if original is shown:
        return None if qualifier else original
    length = len(original["text"])
    ref = shown.get("evidence_ref") or {}
    if (qualifier != "excerpt" or shown.get("source_act") != "direct_statement"
            or shown.get("world") != "real_world" or shown.get("source_characters") != length
            or shown.get("window_span") != {"start": 0, "end": length, "unit": "unicode_code_point"}
            or any(shown.get(k) != original[k] for k in ("text", "actor_role", "conversation_id", "recorded_at"))
            or type(ref.get("event_revision")) is not int
            or ("revision" in original and original["revision"] != ref["event_revision"])):
        return None
    return {**original, "revision": ref["event_revision"]}


def _matches(ref, item):
    if (type(ref.get("revision")) is not int or ("revision" in item and ref["revision"] != item["revision"])
            or type(ref.get("sequence")) is not int or ref["sequence"] != item.get("sequence")
            or ref.get("mode") not in ("use", "switch", "stop", "exception")):
        return False
    spans = [ref.get(key) for key in ("purpose", "action", "value")]
    for span in spans:
        if (not isinstance(span, list) or len(span) != 2 or any(type(n) is not int for n in span)
                or not 0 <= span[0] < span[1] <= len(item["text"])):
            return False
    first, middle, last = sorted(spans)
    return first[1] <= middle[0] and middle[1] <= last[0]


def _group(history, witnesses):
    if not isinstance(history, dict) or ("state" in history) == ("possible_state" in history):
        return None
    state = history.get("state", history.get("possible_state"))
    hint = _HINTS.get(state) if isinstance(state, str) else None
    refs = history.get("sources")
    if not hint or not isinstance(refs, list) or not 2 <= len(refs) <= len(witnesses):
        return None
    ids, conversations, projects = [], set(), set()
    for ref in refs:
        event = ref.get("event_id") if isinstance(ref, dict) else None
        if not isinstance(event, str) or event in ids or event not in witnesses:
            return None
        item = witnesses[event]
        if not _matches(ref, item):
            return None
        ids.append(event)
        conversations.add(item["conversation_id"])
        projects.add(tuple(item.get("workspaces", ())))
    count = history.get("conversations")  # Can cover just the period after a switch.
    if len(conversations) < 2 or len(projects) != 1:
        return None
    if "state" in history and (type(count) is not int or not 1 <= count <= len(conversations)):
        return None
    return ids, hint


def reviewed_changes(page):
    """Allow only host-reviewed transitions into unprompted context. No automatic or vector-based guesses."""
    if page.get("complete") is not True:
        return []
    changes = []
    for key in ("experience_histories", "experience_comparisons"):
        groups = page.get(key)
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict) or (key == "experience_comparisons" and group.get("reviewed_by_host") is not True):
                continue
            refs = group.get("sources")
            if (group.get("state", group.get("possible_state")) in ("changed", "stopped") or group.get("resumed")):
                if isinstance(refs, list) and all(isinstance(ref, dict) and not ref.get("automatic") for ref in refs):
                    changes.append(group)
    return changes


def annotate(histories, ordered, witnesses, spare):
    """Spend only leftover characters. Keep each hint and its line markers together or omit both."""
    lines = [line for _, line, _ in ordered]
    positions = {item["event_id"]: index for index, (item, _, _) in enumerate(ordered)}
    marked, notice = set(), ""
    for history in histories if isinstance(histories, list) else ():
        group = _group(history, witnesses)
        if not group:
            continue
        ids, hint = group
        indices = [positions[event] for event in ids]
        if marked.intersection(indices):
            continue
        labels = ", ".join(f"E{i + 1}" + (f" ({ref['mode']})" if ref["mode"] != "use" else "")
                           for i, ref in zip(indices, history["sources"], strict=True))
        markers = {i: f"E{i + 1} · " for i in indices}
        condition = "If the purposes match, " if "possible_state" in history else ""
        if history.get("resumed") is True and history.get("state", history.get("possible_state")) == "pattern":
            hint = "repeated use after an earlier stop"
        addition = ("" if notice else _NOTICE) + f" {condition}{labels} suggest {hint}."
        cost = len(addition) + sum(map(len, markers.values())) + (0 if notice else 1)
        if cost > spare:
            continue
        spare -= cost
        marked.update(indices)
        notice += addition
        for i, marker in markers.items():
            lines[i] = lines[i].replace("- [", "- [" + marker, 1)
    return notice, lines
