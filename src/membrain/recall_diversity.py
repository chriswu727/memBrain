import re
from collections import Counter

from .source_scripts import source_text

MAX_CHARACTERS = 2048
REPRESENTATIVES = 2


# A leading correction is a reason to show the original turn, never proof that a claim is true.
_CORRECTION = re.compile(
    r"^(?:(?:a |one )?(?:quick |small |minor )?correction\b|let me correct\b|i (?:was wrong|misspoke)\b"
    r"|更正(?:一下|[，,:：])|纠正一下|我(?:之前|刚才|前面)?说错了)", re.I)


def _correction(memory, match):
    return (match.group(1) == "user" and match.group(2) in {"direct_statement", "correction"}
            and memory.get("world") == "real_world"
            and (memory.get("derivation") or {}).get("method") == "direct_capture"
            and len(memory.get("evidence_refs") or ()) == 1
            and _CORRECTION.match(match.group(3).lstrip()))


def vector_context(ranked, scores, sources, limit):
    """Keep the strongest hits. Resolve only the last few slots of automatic, vector-only recall.

    Small embedding differences can move a correction across the cutoff in a busy conversation.
    Inspect at most twice the usual number of sources. Near the cutoff favour less represented
    conversations, breaking ties by the existing rank. The caller still renders in the original order.
    """
    if len(ranked) <= limit or limit <= 3:
        return set(ranked[:limit])
    selected = set(ranked[:limit - 3])
    cutoff = scores[ranked[limit - 1]]
    tail = ranked[limit - 3:2 * limit]
    correction = next((key for key in tail if scores[key] >= 0.85 * cutoff and _correction(*sources[key])), None)
    if correction is not None:
        selected.add(correction)

    def conversation(key):
        return (sources[key][0].get("scope") or {}).get("conversation_id")

    counts = Counter(conversation(key) for key in selected)
    close = [key for key in ranked[limit - 3:limit + limit // 2]
             if key not in selected and scores[key] >= 0.9 * cutoff]
    while len(selected) < limit:
        key = min(close, key=lambda event: counts[conversation(event)])
        close.remove(key)
        selected.add(key)
        counts[conversation(key)] += 1
    return selected


def _signature(row):
    memory = row["document"]
    statement = memory["statement"]
    text = source_text(memory)
    envelope = statement[:-len(text)] if text and text != statement else ""
    start, end = row.get("start_offset"), row.get("end_offset")
    if type(start) is int and type(end) is int and 0 <= start < end <= len(statement):
        text = statement[start:end]
    if len(text) > MAX_CHARACTERS:
        return None
    normalized = " ".join(text.split())
    parts = re.split(r"(\d+)", normalized)
    template = tuple(None if index % 2 else part for index, part in enumerate(parts))
    return (envelope, memory.get("world"), memory.get("claim_kind"),
            memory.get("derivation", {}).get("method"), template)


def diversify(rows):
    counts, first, later = {}, [], []
    for row in rows:
        signature = _signature(row)
        if signature is None:
            first.append(row)
            continue
        counts[signature] = counts.get(signature, 0) + 1
        (first if counts[signature] <= REPRESENTATIVES else later).append(row)
    return first + later
