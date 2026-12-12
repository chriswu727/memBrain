"""Render optional recurrence and wording hints from visible notes, without fetching any sources."""
from __future__ import annotations

import re
from collections import defaultdict

KINDS = {"preference", "routine"}


def _sentence(text):
    return " ".join(text.split()).removesuffix(".").removesuffix("。")


def _topic(fields, places):
    return fields.get("kind"), fields.get("about"), tuple(sorted(places or ()))


def _tokens(text):
    words = re.findall(r"[a-z0-9]+", text.casefold())
    pairs = [run[i:i + 2] for run in re.findall(r"[\u3400-\u9fff]+", text) for i in range(len(run) - 1)]
    return set(words + pairs)


def similar(first, second):
    """A reason to check wording, never a decision that two notes agree or contradict."""
    left, right = _tokens(first), _tokens(second)
    shared = len(left & right)
    return shared >= 2 and shared >= 0.6 * min(len(left), len(right))


def annotations(parsed, *, complete, comparisons=None):
    """Count only visible witnesses. Check other eligible notes even when a search ranks them lower."""
    by_topic = defaultdict(lambda: defaultdict(list))
    for item, fields, sentence in parsed:
        if fields.get("kind") in KINDS and not fields.get("sensitive"):
            by_topic[_topic(fields, item.get("workspaces"))][_sentence(sentence)].append(item)
    if not by_topic:
        return {}
    variants = defaultdict(set)
    for item, fields, sentence in parsed if comparisons is None else comparisons:
        if fields.get("kind") in KINDS | {"constraint"} and not fields.get("sensitive"):
            variants[_topic(fields, item.get("workspaces"))[1:]].add(_sentence(sentence))
    labels = {}
    for topic, statements in by_topic.items():
        for sentence, notes in statements.items():
            if any(other != sentence and similar(sentence, other) for other in variants[topic[1:]]):
                for item in notes:
                    labels[item["event_id"]] = "wording differs across notes, check the sources before relying on it"
                continue
            if not complete:
                continue
            visible = {item["event_id"]: item.get("source_event_ids", []) for item in notes}
            for item in notes:
                evidence = item.get("statement_sources", [])
                if len(evidence) >= 2 and all(ref["event_id"] in visible.get(ref["note_id"], ()) for ref in evidence):
                    labels[item["event_id"]] = (
                        f"user stated this in {len(evidence)} conversations, a possible pattern only")
                    break
    return labels
