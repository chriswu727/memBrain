"""Opt-in, one-hop links between directly recorded user statements.

Reuse the lexical candidate pool and probe the full-text index only if it was truncated. An association
is a reason to inspect an original message, never new evidence for the seed's claim.
"""
import re
from collections import Counter
from itertools import combinations
from math import log, sqrt

from . import cognition
from .source_scripts import source_text

VERSION = "shared-user-terms-v1"
MAX_ANCHORS = 6
MAX_STATEMENTS = 256
MAX_EXTRA = 32
MAX_CHARACTERS = 700


def _terms(text):
    words, pairs, _ = cognition._terms(text)
    return {word for word in words if 3 <= len(word) <= 48 and not word.isdecimal()} | pairs


def _eligible(memory):
    refs = memory["evidence_refs"]
    return (memory["world"] == "real_world" and memory["lifecycle"] == "active"
            and memory["derivation"]["method"] == "direct_capture"
            and memory["statement"].startswith("user ")
            and memory["statement"].removesuffix(source_text(memory)).endswith(" (direct_statement): ")
            and len(refs) == 1 and refs[0]["relationship"] == "supports" and "span" in refs[0]
            and memory["scope"].get("conversation_id") is not None
            and len(memory["statement"]) <= MAX_CHARACTERS
            and not source_text(memory).lstrip().startswith("/membrain:"))


def _index_matches(conn, params, target, anchors, frequency, represented):
    """Probe the existing GIN projection for a pair, dropping the whole probe on overflow.

    PostgreSQL's simple dictionary and the character pairs used for Chinese are different.
    Only query whole ASCII lexemes here. Recheck all matches against literal source text below.
    """
    from .candidates import _eligible as permitted
    from .candidates import _scope_clause

    pairs = set()
    for anchor, terms in anchors:
        words = {word for word in re.findall(r"(?<![a-z0-9_])[a-z]{3,48}(?![a-z0-9_])", source_text(anchor).lower())
                 if cognition._stem(word) in terms}
        chosen = sorted(words, key=lambda w: (frequency[cognition._stem(w)], -len(w), w))[:4]
        pairs.update(f"({left} & {right})" for left, right in combinations(chosen, 2))
    if not pairs:
        return []
    scope, scope_params = _scope_clause("a", target)
    matches = conn.execute(
        "SELECT a.document FROM memory_assertions a WHERE " + permitted(include_speech=False) + scope
        + "AND a.search_lexemes @@ to_tsquery('simple',%s) "
        "AND a.document #>> '{derivation,method}'='direct_capture' "
        "AND NOT (a.event_ids && %s::text[]) LIMIT %s",
        (*params, *scope_params, " | ".join(sorted(pairs)), sorted(represented), MAX_EXTRA + 1),
    ).fetchall()
    if len(matches) > MAX_EXTRA:
        return []
    return sorted(matches, key=lambda row: row["document"]["memory_id"])


def find_link(conn, params, target, query, roots, documents, signals, rows, truncated):
    """Propose at most one missing statement. Never chain links or promote another ranking route."""
    ignored = _terms(query)
    anchors = []
    represented = set()
    for key in roots:
        memory = documents[key]
        represented.update(ref["event_id"] for ref in memory["evidence_refs"])
        if len(anchors) >= MAX_ANCHORS or not _eligible(memory):
            continue
        if not any(s["method"] == "keyword" and s["score"] > 0 for s in signals[key]):
            continue
        terms = _terms(source_text(memory))
        if terms & ignored and len(terms - ignored) >= 2:
            anchors.append((memory, terms - ignored))
    if not anchors:
        return None
    pool = []
    seen = set()
    frequency = Counter()

    def include(candidates):
        for row in candidates:
            memory = row["document"]
            key = (memory["memory_id"], memory["revision"])
            if key in seen or not _eligible(memory):
                continue
            seen.add(key)
            terms = _terms(source_text(memory)) - ignored
            frequency.update(terms)
            if memory["evidence_refs"][0]["event_id"] not in represented:
                pool.append((row, terms))

    include(rows[:MAX_STATEMENTS])
    if truncated:
        include(_index_matches(conn, params, target, anchors, frequency, represented))
    weights = {term: log(1 + len(pool) / count) ** 2 for term, count in frequency.items()}

    def weight(terms):
        return sum(weights.get(term, 0) for term in sorted(terms))

    best, choice = 0, None
    for anchor, terms in anchors:
        for row, other in pool:
            if row["document"]["scope"]["conversation_id"] == anchor["scope"]["conversation_id"]:
                continue
            shared = terms & other
            if len(shared) < 2 or min(frequency[word] for word in shared) > max(2, len(pool) // 5):
                continue
            strength = weight(shared) / sqrt(weight(terms) * weight(other))
            if strength > best:
                best, choice = strength, (anchor, row)
    return choice


def validated_links(scored, events):
    """Require both original messages to survive the ordinary evidence checks in this snapshot."""
    anchors = {}
    kept, links = [], {}
    for row in scored:
        memory, signals = row[3], row[4]
        parent = next((s["linked_from_memory_id"] for s in signals if "linked_from_memory_id" in s), None)
        if not parent:
            kept.append(row)
            if _eligible(memory):
                anchors[memory["memory_id"]] = memory
            continue
        anchor = anchors.get(parent)
        if not anchor or not _eligible(memory):
            continue
        original, related = [events[m["evidence_refs"][0]["event_id"]]["observed"] for m in (anchor, memory)]
        if (any(event["actor_role"] != "user" or event["event_kind"] != "message"
                or event["delivery_state"] != "received" or event["content"]["media_type"] != "text/plain"
                or event["content"]["text"].lstrip().startswith("/membrain:") for event in (original, related))
                or original.get("workspace_ref") != related.get("workspace_ref")):
            continue
        links[memory["memory_id"]] = parent
        kept.append(row)
    return kept, links
