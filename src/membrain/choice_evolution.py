"""Derive a reversible history of choices from active notes and their verified sources."""
from collections import defaultdict
from dataclasses import dataclass

from .choice_changes import declaration, repeat_marker
from .choices import Choice, choice
from .note_patterns import similar


@dataclass(frozen=True)
class Witness:
    reference: dict
    conversation: str
    sentence: str
    places: tuple
    sequence: int
    choice: Choice | None


@dataclass(frozen=True)
class Episode:
    note_id: str
    event_id: str
    sequence: int
    conversation: str
    choice: Choice


def _history(episodes):
    """Use recording order, never a summary's creation time or a majority vote."""
    ordered = sorted(episodes, key=lambda e: e.sequence)
    if len({e.conversation for e in ordered}) < 2:
        return None
    start = max((i for i, e in enumerate(ordered) if e.choice.mode != "use"), default=0)
    period = ordered[start:]
    first = period[0].choice
    conversations = len({e.conversation for e in period})
    prior = first.value if first.mode == "stop" else first.previous
    if start and prior and prior != ordered[start - 1].choice.value:
        # A change about a different option cannot retire the preceding evidence.
        start, state = 0, "uncertain"
        conversations = len({e.conversation for e in ordered})
    elif first.mode == "stop":
        # Stopping one option does not imply adopting another, or resuming the old one.
        state = "stopped" if len(period) == 1 else "uncertain"
    elif any(e.choice.value != first.value for e in period):
        state = "uncertain"
    elif conversations >= 2:
        state = "pattern"
    else:
        state = "changed"
    return {
        "state": state,
        "conversations": conversations,
        "earlier_count": start,
        "sources": [{"note_id": e.note_id, "event_id": e.event_id} for e in ordered],
    }


class Choices:
    """Keep the whole topic or abstain. A missing source might be a retraction."""

    def __init__(self):
        self.groups = defaultdict(dict)
        self.other = defaultdict(list)
        self.reports = defaultdict(list)
        self.context = defaultdict(list)

    def add(self, fields, sentence, places, note_id, sources, refs, eligible):
        if fields.get("about"):
            return
        scope = tuple(sorted(places))
        self.context[scope].append((note_id, sentence))
        if eligible and len(sources) == 1:
            self.reports[scope].append((note_id, sentence, sources[0], refs[0]))
        parsed = choice(sentence)
        if not eligible or not parsed:
            self.other[scope].append(sentence)
            return
        key = (scope, parsed.topic.casefold())
        self.groups[key][note_id] = (parsed, sentence, sources, refs)

    def links(self, needed, limit):
        for scope, entries in self.reports.items():
            if len(entries) < 2 or not any(declaration(text) or repeat_marker(text) for _, text, _, _ in entries):
                continue
            ids = {key for _, _, key, _ in entries}
            if len(needed | ids) <= limit:
                needed.update(ids)
                yield scope, entries, self.context[scope]

    def candidates(self, needed, limit):
        for (scope, topic), entries in self.groups.items():
            ids = {key for _, _, sources, _ in entries.values() for key in sources}
            if len(ids) < 2 or len(needed | ids) > limit:
                continue
            others = (other for place, other in self.groups if place == scope and other != topic)
            if any(similar(topic, other) or topic.rstrip("s") == other.rstrip("s") for other in others):
                continue
            if any(topic in other.casefold() or similar(topic, other)
                   or any(similar(other, s) or (parsed.value in other and declaration(other))
                          for parsed, s, _, _ in entries.values())
                   for other in self.other[scope]):
                continue
            needed.update(ids)
            yield scope, entries

    @staticmethod
    def _verified(scope, entries, valid):
        episodes = {}
        for note_id, (parsed, _, sources, refs) in entries.items():
            for key in sources:
                witness = valid.get(key)
                if (not witness or witness.places != scope or witness.choice != parsed
                        or witness.reference not in refs):
                    return None
                episodes.setdefault(key, Episode(note_id, key, witness.sequence, witness.conversation, parsed))
        return _history(episodes.values())

    @classmethod
    def histories(cls, candidates, valid):
        result = {}
        for scope, entries in candidates:
            if history := cls._verified(scope, entries, valid):
                anchor = history["earlier_count"] if history["state"] == "changed" else -1
                result[history["sources"][anchor]["note_id"]] = history
        return result
