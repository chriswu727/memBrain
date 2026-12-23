"""Disposable interpretations of the user's own choices, from literal reports or the host.

Literal spans verify the words, not their interpretation. Never promote these hints into facts.
"""
import re
import unicodedata
from collections import Counter, defaultdict

from . import cognition
from .choices import (
    argument_text,
    attributed_request,
    choice,
    report,
    report_spans,
    review_candidate,
)
from .helpers import digest
from .note_lineage import overruled_messages
from .privacy import CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK, scrub
from .relationship import _boundary_view, _state, kept_out

FIELDS = ("purpose", "action", "value")
MODES = ("use", "switch", "stop", "exception")
MAX_REPORT = 600  # The unabridged default host handout.
VERSION = 1
RECENT_EVENTS = 128
MAX_HISTORY_REPORTS = 8
MAX_ANCHORED_REPORTS = 16  # One-hit expansion. Never truncate a longer history.
REVIEW_WINDOW = 64  # Indexed reports, independent of unrelated traffic.


def source_key(params, event_id, sequence):
    """Bind a cue-only handout to the original without retaining any text in the host."""
    return digest([*params, event_id, sequence])


def review_token(brain):
    return {key: brain[key] for key in ("scope_generation", "recording_revision")}


def eligible_text(event):
    """Source checks common to the handout, write and read. Policy is checked again under the lock."""
    from .host import is_command

    observed, scope = event["observed"], event["scope"]
    text = observed["content"].get("text")
    if (event["origin"] != "user_statement" or observed["actor_role"] != "user"
            or observed["event_kind"] != "message" or observed["delivery_state"] != "received"
            or observed["content"]["media_type"] != "text/plain" or observed.get("parent_source_event_keys")
            or observed.get("source_references") or observed["producer_ref"].startswith("membrain-import:")
            or observed["producer_ref"] in ("membrain-memory-page", "archive-import")
            or scope["visibility"] != "private" or not scope.get("conversation_id")
            or scope["conversation_id"].startswith("membrain-") or not text or len(text) > MAX_REPORT
            or text != " ".join(text.split()) or scrub(text) != text or is_command(text) or attributed_request(text)
            or any(mark in text for mark in (CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK))
            or cognition._world(observed, text) != "real_world"):
        return None
    return text


def _evidence(event, boundaries, proposal):
    text = eligible_text(event)
    if not text or kept_out(text, boundaries) or not isinstance(proposal.get("purpose"), str):
        return None
    # Locate all three roles together. A repeated value in surrounding prose
    # is fine, but another mention of the purpose can contradict the chosen sentence.
    result = None
    for part in cognition.evidence_segments(event):
        if part["act"] != "direct_statement" or "span" not in part:
            return None
        start = part["span"]["start"]
        sentence = text[start:part["span"]["end"]]
        if not (spans := report_spans(sentence, proposal)):
            if proposal["purpose"].casefold() in sentence.casefold():
                return None
            continue
        if result:
            return None
        # Check the matched sentence even when the whole message is not a literal choice.
        literal = choice(sentence)
        if literal and (literal.preference or literal.mode != proposal["mode"]):
            return None
        if reading := report(sentence):
            # The host can separate the activity and tool from incidental context.
            # A refinement must stay inside each original role, including the NEW
            # choice on a switch. Never move words between roles.
            bounds = report_spans(sentence, reading)
            for key, (left, right) in spans.items():
                start_of_role, end_of_role = bounds[key]
                if start_of_role <= left < right <= end_of_role:
                    continue
                # A full verb phrase may include the connector before the next
                # argument. Keep only the verified predicate, never any part of
                # another role. The message and mode have already been checked.
                if key == "action":
                    if left != start_of_role or any(left < bounds[k][1] and right > bounds[k][0]
                                                    for k in ("purpose", "value")):
                        return None
                # A full argument may include an article the literal reader omitted.
                elif right != end_of_role or argument_text(sentence[left:right]) != reading[key]:
                    return None
                spans[key] = bounds[key]
        elif literal and literal.value != proposal["value"]:
            return None
        result = {name: [start + left, start + right] for name, (left, right) in spans.items()}
        # A literal reading may shorten a verified verb phrase in one word
        # order but leave it intact in another. Preserve the host's end offset
        # so both readings can be checked against the same original on read.
        quote_end = result["action"][0] + len(proposal["action"])
        if quote_end > result["action"][1]:
            result["quoted_action_end"] = quote_end
    return result


def _scope(event):
    observed = event["observed"]
    return observed["actor_ref"], observed.get("workspace_ref"), event["scope"].get("branch_id")


def _key(event, purpose):
    return digest([*_scope(event), purpose.casefold()])


def _protected(conn, params, keys):
    """A hidden, erased or sensitive dependent note must not become a source of new hints."""
    from .notes import NOTES_CONVERSATION

    return {r["input_event_id"] for r in conn.execute(
        "SELECT DISTINCT d.input_event_id FROM memory_event_dependencies d JOIN memory_events n "
        "ON n.tenant_id=d.tenant_id AND n.owner_id=d.owner_id AND n.brain_id=d.brain_id AND n.id=d.output_event_id "
        "WHERE d.tenant_id=%s AND d.owner_id=%s AND d.brain_id=%s AND d.input_event_id=ANY(%s::text[]) "
        "AND n.conversation_id=%s AND (n.deleted OR n.suppressed OR n.retired OR n.document IS NULL "
        "OR position('sensitive' in split_part(n.document #>> '{observed,content,text}',']',1))>0)",
        (*params, sorted(keys), NOTES_CONVERSATION))}


def _reviewable(service, conn, principal, brain, by_sequence, keys, previous):
    """Verify the original source and recording authority under the cue write lock."""
    if not keys:
        return
    params = service._params(principal, brain["id"])
    keys = keys - _protected(conn, params, keys)
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    if not keys:
        return
    for event in service._events(conn, principal, brain, event_ids=sorted(keys), limit=len(keys)):
        proposal = by_sequence.get(event["sequence"])
        if not proposal or event["sequence"] <= previous:
            continue
        if any(type(proposal.get(k)) is not int or proposal[k] != v for k, v in review_token(brain).items()):
            continue
        if "source" in proposal:
            source = source_key(params, event["event_id"], event["sequence"])
            allowed = {"source", *review_token(brain)}
            if "outcome" in proposal:
                allowed.update(("outcome", "prior_source", "comparison_source"))
            elif "feedback" in proposal:
                allowed.update(("feedback", "prior_source"))
            else:
                allowed.update(("confirmation", "semantic"))
            if proposal["source"] != source or set(proposal) - allowed:
                continue
            if "semantic" in proposal and ("confirmation" in proposal or type(proposal["semantic"]) is not bool):
                continue
        elif set(proposal).intersection(("semantic", "confirmation", "feedback", "outcome", "comparison_source")):
            continue
        yield event, proposal, boundaries


def _recent_reviewed(conn, params, *, linked):
    """Two independent index windows. Busy tasks cannot displace every first report."""
    predicate = ("experience->>'review_pair' IS NOT NULL" if linked else
                 "experience IS NOT NULL AND NOT (experience ?| ARRAY['automatic','review_pair']) "
                 "AND experience->>'mode' IN ('use','switch','stop')")
    return conn.execute(
        "SELECT e.document,c.cue_text,c.criterion FROM (SELECT event_id,event_revision,cue_text,"
        "experience->>'criterion_key' AS criterion FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND " + predicate + " "
        "ORDER BY created_at DESC,event_id LIMIT %s) c "
        "JOIN memory_events e ON e.tenant_id=%s AND e.owner_id=%s AND e.brain_id=%s "
        "AND e.id=c.event_id AND e.revision=c.event_revision AND e.is_current AND NOT e.deleted "
        "AND NOT e.suppressed AND NOT e.retired AND e.document IS NOT NULL",
        (*params, REVIEW_WINDOW, *params)).fetchall()


def _binding(root, member):
    return digest([[event["event_id"], event["revision"]] for event in (root, member)])


def _anchored(reports):
    """The first two establish the pair. Every subsequent member must cite the first directly."""
    if not 2 <= len(reports) <= REVIEW_WINDOW:
        return False
    root, initial, *later = reports
    pair = _binding(root[0], initial[0])
    if (root[1]["group"] == initial[1]["group"] or
            any(f["mode"] == "exception" or "anchor_proof" in f for _, f, _ in (root, initial))):
        return False
    return (all(not f.get("automatic") and f.get("review_pair") == pair and _scope(e) == _scope(root[0])
                for e, f, _ in reports)
            and all(e["scope"]["conversation_id"] != root[0]["scope"]["conversation_id"] for e, _, _ in reports[1:])
            and all(f.get("anchor_proof") == _binding(root[0], e) for e, f, _ in later))


def _terms(text):
    words, pairs, _ = cognition._terms(text)
    # Preserve whole words in other scripts as well as the existing stems and
    # character pairs. An earlier host cue can be in any language.
    if not text.isascii():
        normalized = unicodedata.normalize("NFKC", text).casefold()
        words.update(word for word in re.findall(r"[^\W_]+", normalized) if not word.isascii() and len(word) > 1)
    return words | pairs


def _discovery_order(candidates, queries, rows, previous, outcomes, search=None):
    """Suggest originals for human or host comparison. Scores never establish membership."""
    cues = {row["document"]["event_id"]: row["cue_text"] for row in rows if "cue_text" in row}
    documents, choices, frequency = {}, {}, defaultdict(Counter)
    effects = {}
    for latest, root, fields, reports in candidates:
        # A change can refer to a later tool or use an alternate description the
        # host supplied earlier. Never present a cue or a later member as the original.
        terms = set()
        for event, _, _ in reports:
            terms.update(_terms(event["observed"]["content"]["text"]))
            terms.update(_terms(cues[event["event_id"]]))
        # A named choice is more specific than shared phrasing around a change.
        # Match its whole term set, including values found only in a later report.
        choices[latest] = [_terms(value) for _, fields, value in reports if fields["mode"] in ("use", "switch")]
        documents[latest] = terms
        # A new task may share only a consequence with a past choice.
        # Count each term at most once per candidate, even after repeated reports.
        evidence = set()
        for effect in outcomes.get(fields.get("criterion_key"), ()):
            if effect.choice == root["sequence"]:
                evidence.update(_terms(effect.text))
                evidence.update(_terms(effect.cue))
        effects[latest] = evidence
        frequency[_scope(root)].update(terms | evidence)

    # A host may translate a task or abstract a consequence after seeing a batch.
    # Only the search terms change. Scopes and evidence always come from the originals.
    query_terms = {}
    for batch in queries.values():
        for q in batch:
            seq = q["sequence"]
            phrases = search[seq] if search is not None else [q["observed"]["content"]["text"]]
            query_terms[seq] = set().union(*(_terms(phrase) for phrase in phrases))
    matches, mentions, continuations, consequences, fallback = [], [], [], [], []
    by_latest = {candidate[0]: candidate for candidate in candidates}
    for latest, root, fields, _ in candidates:
        scope = _scope(root)
        best = 0
        if search is None and "same_session_as" in fields:
            continuations.append((0, latest, fields["same_session_as"]))
        for query in queries[scope]:
            if (query["scope"]["conversation_id"] == root["scope"]["conversation_id"]
                    and not fields.get("criterion_key")):
                continue
            terms = query_terms[query["sequence"]]
            related = effects[latest] & terms
            if related:
                score = sum(1 / frequency[scope][term] for term in sorted(related))
                consequences.append((score, latest, query["sequence"]))
                best = max(best, score)
            common = documents[latest] & terms
            if common:
                score = sum(1 / frequency[scope][term] for term in sorted(common))
                match = (score, latest, query["sequence"])
                matches.append(match)
                if any(value and value <= terms for value in choices[latest]):
                    mentions.append(match)
                best = max(best, score)
        # Do not surface a long-dormant singleton without a matching signal.
        if best or (search is None and (fields.get("review_pair") or fields.get("outcome_root")
                                        or latest > previous - RECENT_EVENTS)):
            fallback.append((best, latest))

    # Give a different pending message a chance before filling spare places
    # with alternate matches for an already represented message.
    # Preserve the strongest task matches first. A popular tool shared by
    # unrelated tasks must not crowd out the original for a new switch.
    used = set()
    # Preserve strong direct task and named-choice matches. Give a relevant
    # effect its own place ahead of alternate matches or recency alone.
    rankings = ((matches, mentions, continuations, consequences) if search is None
                else (matches, consequences, mentions))
    for ranking in rankings:
        represented = set()
        for _, latest, seq in sorted(ranking, reverse=True):
            if seq not in represented and latest not in used:
                yield by_latest[latest]
                represented.add(seq)
                used.add(latest)
    for _, latest in sorted(fallback, reverse=True):
        if latest not in used:
            yield by_latest[latest]


def prior_reports(service, conn, principal, brain, fresh, through, *, previous=None, search=None):
    """Read-only comparison candidates for one bounded review, never additional pending messages."""
    params = service._params(principal, brain["id"])
    if not fresh:
        return {}
    presenting = previous is None
    if presenting:
        cursor = conn.execute(
            "SELECT reviewed_through_sequence AS seq FROM memory_cue_progress "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params).fetchone()
        previous = cursor["seq"] if cursor else 0
    if not previous or not through or previous >= through:
        return {}
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    protected = _protected(conn, params, [event["event_id"] for event in fresh])
    queries = defaultdict(list)
    for event in fresh:
        if search is not None and event["sequence"] not in search:
            continue
        if (event["event_id"] not in protected and (text := eligible_text(event))
                and not kept_out(text, boundaries)):
            queries[_scope(event)].append(event)
    if not queries:
        return {}
    rows = [row for linked in (False, True) for row in _recent_reviewed(conn, params, linked=linked)
            if row["document"]["sequence"] <= previous and _scope(row["document"]) in queries]
    if not rows:
        return {}
    from .decision_criteria import (
        include_review_evidence,
        is_root,
        order_for_feedback,
        reviewed_outcomes,
    )

    # Extra sources can verify a candidate, never become new discovery candidates.
    original_ids = {row["document"]["event_id"] for row in rows}
    members = include_review_evidence(service, conn, principal, brain, rows, previous)
    groups, _ = groups_for_read(service, conn, principal, brain, rows, None, singletons=True,
                                pending=(previous, through))
    outcomes = reviewed_outcomes(members, groups)
    # Another reported activity in the same conversation is not independent.
    # A later statement can still describe the result of this choice.
    sessions = {(_scope(r["document"]), r["document"]["scope"]["conversation_id"]) for r in rows}
    result_sessions = {}
    for scope, batch in queries.items():
        for q in batch:
            session = scope, q["scope"]["conversation_id"]
            if session not in sessions or session in result_sessions:
                continue
            text = q["observed"]["content"]["text"]
            if len(text) <= 120 and not report(text) and not review_candidate(text):
                parts = cognition.evidence_segments(q)
                if len(parts) == 1 and parts[0]["act"] == "direct_statement":
                    result_sessions[session] = q["sequence"]
    candidates = []
    for _, _, reports in groups.values():
        event, fields, _ = reports[0]
        if event["event_id"] not in original_ids or (not fields.get("review_pair") and len(reports) != 1):
            continue
        if "outcome_root" in fields:
            history = outcomes.get(fields["criterion_key"])
            if not history:
                continue
            if fields["outcome_root"] == event["sequence"]:
                fields = dict(fields, first_outcome=history[0].text,
                              later_outcomes=[{"choice": r.choice, "text": r.text} for r in history[1:]])
                conditions = [{"result": r.sequence, "position": n, **r.setting}
                              for n, r in enumerate(history, 1) if r.setting]
                if conditions:
                    fields["conditions"] = conditions
                    fields["setting_roots"] = {c["root"] for c in conditions if c["root"] == c["result"]}
        session = _scope(event), event["scope"]["conversation_id"]
        if (session in result_sessions and not fields.get("review_pair") and fields["mode"] in ("use", "switch")
                and ("criterion_key" not in fields or "outcome_root" in fields)):
            fields = dict(fields, same_session_as=result_sessions[session])
        elif not is_root(event, fields) and all(q["scope"]["conversation_id"] == session[1]
                                               for q in queries[session[0]]):
            continue
        candidates.append((reports[-1][0]["sequence"], event, fields, reports))
    # The submitted subset can change ranking. Revalidate all eligible
    # identities on write, independent of display order or character limits.
    if presenting:
        ranked = list(_discovery_order(candidates, queries, rows, previous, outcomes, search))
        if search is not None:
            # Only hits, plus the other choices needed to show a matched history
            # intact. Never fill spare places with unrelated recent or dormant roots.
            keys = {f["criterion_key"] for _, _, f, _ in ranked if "criterion_key" in f}
            seen = {r[0] for r in ranked}
            ranked.extend(r for r in candidates if r[0] not in seen and r[2].get("criterion_key") in keys)
            candidates = ranked
        candidates = order_for_feedback(members, candidates, ranked, groups) if members else ranked
    offered = {}
    for _, event, fields, reports in candidates:
        seq = event["sequence"]
        identity = [*params, previous, through, review_token(brain), event["event_id"], event["revision"], seq]
        if fields.get("review_pair"):
            identity.append([[e["event_id"], e["revision"]] for e, _, _ in reports])
        if fields.get("criterion_proof"):
            identity.append(fields["criterion_proof"])
        if "outcome_root" in fields:
            history = outcomes[fields["criterion_key"]]
            identity.append([(r.choice, r.text) for r in history])
            if settings := [(r.sequence, r.setting) for r in history if r.setting]:
                identity.append(settings)
        offered[seq] = event, fields, digest(identity)
    return offered


def prepare(service, conn, principal, brain, by_sequence, keys, previous, through, submitted):
    """Recheck original event, revision and policy under the write lock after cue preparation."""
    from . import choice_outcomes, decision_criteria

    result, checked, feedback, outcomes = {}, {}, {}, {}
    for event, proposal, boundaries in _reviewable(service, conn, principal, brain, by_sequence, keys, previous):
        if "outcome" in proposal:
            if fields := choice_outcomes.result_fields(event, proposal["outcome"], boundaries):
                outcomes[event["sequence"]] = event, fields
            continue
        if "feedback" in proposal:
            if fields := decision_criteria.feedback_fields(event, proposal["feedback"], boundaries):
                feedback[event["sequence"]] = event, fields
            continue
        automatic = "source" in proposal and "confirmation" not in proposal
        if automatic:
            # Legacy semantic requests are compatible only with the literal fallback.
            proposal = report(event["observed"]["content"].get("text"))
        elif "source" in proposal:
            text = eligible_text(event)
            candidate = review_candidate(text) if text else None
            if not candidate or proposal["confirmation"] != digest([proposal["source"], candidate]):
                continue
            proposal = candidate
        if not proposal or proposal.get("mode") not in MODES:
            continue
        spans = _evidence(event, boundaries, proposal)
        if spans:
            purpose = event["observed"]["content"]["text"][slice(*spans["purpose"])]
            result[event["event_id"]] = {
                "version": VERSION, "mode": proposal["mode"], "group": _key(event, purpose), **spans,
                **({"automatic": True} if automatic else {})}
            if "source" not in by_sequence[event["sequence"]]:
                checked[event["sequence"]] = event, result[event["event_id"]]
    prior = {}
    proposed = {**checked, **feedback, **outcomes}
    if any(type(ref) is int and 0 < ref <= previous for s in proposed
           for ref in (by_sequence[s].get("same_purpose_as"), decision_criteria.reference(by_sequence[s]),
                       by_sequence[s].get("outcome", {}).get("choice"),
                       by_sequence[s].get("outcome", {}).get("compare_to"))):
        prior = prior_reports(service, conn, principal, brain, [event for event, _ in proposed.values()],
                              through, previous=previous)
    updates = _link_reviewed(checked, by_sequence, prior, submitted)
    decision_criteria.attach(checked, by_sequence, prior, submitted)
    result.update(decision_criteria.attach_feedback(feedback, checked, by_sequence, prior, submitted))
    choice_outcomes.attach(conn, service._params(principal, brain["id"]), outcomes, checked, by_sequence,
                           prior, submitted, updates, result)
    return result, updates


def _review_series(checked, proposals):
    """Validate a whole new series before assigning any links. No inferred or transitive membership."""
    series, reserved, claims = {}, set(), Counter()
    for seq, proposal in proposals.items():
        if "same_purpose_as" in proposal:
            claims[seq] += 1
            if type(other := proposal["same_purpose_as"]) is int:
                claims[other] += 1
        if "same_task" not in proposal:
            continue
        reserved.add(seq)
        claims[seq] += 1
        members = proposal["same_task"]
        if not isinstance(members, list) or len(members) >= REVIEW_WINDOW:
            continue
        for member in members:
            if type(member) is int:
                reserved.add(member)
                claims[member] += 1
        if len(members) >= 2 and all(type(member) is int and member > seq for member in members):
            series[seq] = [seq, *sorted(members)]

    for root, ids in series.items():
        if any(seq not in checked or claims[seq] != 1 for seq in ids):
            continue
        original = checked[root][0]
        pair = _binding(original, checked[ids[1]][0])
        staged = []
        for seq in ids:
            event, fields = checked[seq]
            linked = dict(fields, review_pair=pair)
            if seq > ids[1]:
                linked["anchor_proof"] = _binding(original, event)
            staged.append((event, linked, None))
        if _anchored(staged):
            for seq, (_, linked, _) in zip(ids, staged, strict=True):
                checked[seq][1].update(linked)
    return reserved


def _link_reviewed(checked, proposals, prior, submitted):
    """Keep legacy pairs and extensions disjoint from explicit new series."""
    reserved = _review_series(checked, proposals)
    edges = []
    for newer in checked:
        older = proposals[newer].get("same_purpose_as")
        if type(older) is not int or older >= newer or newer in reserved or older in reserved:
            continue
        if older in checked or (older in prior and older not in submitted
                                and proposals[newer].get("prior_source") == prior[older][2]):
            edges.append((older, newer))
    counts = Counter(key for edge in edges for key in edge)
    updates = {}
    for left, right in edges:
        if counts[right] != 1:
            continue
        a, old = checked[left] if left in checked else prior[left][:2]
        b, new = checked[right]
        if _scope(a) != _scope(b) or a["scope"]["conversation_id"] == b["scope"]["conversation_id"]:
            continue
        if left in prior and old.get("review_pair"):
            # Bind every valid report even when the batch exceeds the read
            # budget. Otherwise an older prefix could survive a newer stop.
            new.update(review_pair=old["review_pair"], anchor_proof=_binding(a, b))
            continue
        if counts[left] != 1 or old["group"] == new["group"] or "exception" in (old["mode"], new["mode"]):
            continue
        pair = _binding(a, b)
        new["review_pair"] = pair
        if left in checked:
            old["review_pair"] = pair
        else:
            updates[b["event_id"]] = a["event_id"], a["revision"], pair
    return updates


def finish_pair(conn, params, update):
    """Only after the new row was written. A failed compare-and-set rolls back both endpoints."""
    from .helpers import DomainError

    old_id, revision, pair = update
    changed = conn.execute(
        "UPDATE memory_message_cues SET experience=experience || jsonb_build_object('review_pair',%s::text) "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND event_id=%s AND event_revision=%s "
        "AND experience IS NOT NULL AND NOT (experience ? 'review_pair')",
        (pair, *params, old_id, revision)).rowcount
    if changed != 1:
        raise DomainError("validation_failed", "The earlier experience changed before linking.")


def _choice_evidence(votes, one_off, decision=None):
    """Cite examples by sequence only. No strength can come from repeating a session."""
    uses = [sorted(sessions.values())[-2:] for sessions in votes.values()]
    if not any(len(group) == 2 for group in uses):
        return None
    if len(uses) == 1:
        if not one_off or one_off[0] in votes or decision is not None:
            return None
        return {"uses": uses, "exception": one_off[1]}
    return {"uses": uses, **({"decision": decision} if decision is not None else {})}


def _evolution(ordered):
    """Reconstruct changes from current sources in sequence order. Never persist the projection."""
    seen, support = set(), {}
    # Keep only the latest unambiguous use of each choice. These sequence
    # numbers refer to the current verified selection, never a stored summary.
    used = {}
    # Track each alternative independently during an unresolved period. Mixing
    # choices must not pool their support or erase evidence of either one's use.
    reviewed = all(not fields.get("automatic") for _, fields, _ in ordered)
    votes = defaultdict(dict)
    one_off = decision = None
    anchor = stop_session = active = earlier = None
    conflict = exception = matched_stop = stopped = False
    changes = []
    for event, fields, value in ordered:
        mode = fields["mode"]
        sequence = event["sequence"]
        conversation = event["scope"]["conversation_id"]
        if mode == "exception":
            exception = True
            one_off = value, sequence
        else:
            decision = None
            seen.add(conversation)
            if anchor is None or mode in ("switch", "stop"):
                # Repeating an unsupported stop must never turn it into proof
                # of prior use, even if the first stop reset the conflict flag.
                # An explicit stop can resolve use of ONE disputed choice.
                # Do not infer a replacement or borrow support across a reset.
                disputed = (mode == "stop" and reviewed and conflict and stop_session is None
                            and len(votes.get(value, {}).keys() - {conversation}) >= 2)
                if disputed:
                    votes[value].pop(conversation, None)
                    # Co-use does not show that the other choices were ever abandoned.
                    used.clear()
                matched_stop = mode == "stop" and (active == value or disputed)
                if reviewed and stop_session is None and mode in ("switch", "stop"):
                    decision = _choice_evidence(votes, one_off, sequence)
                votes.clear()
                one_off = None
                if not matched_stop:
                    active = None
                support.clear()
                anchor = value
                conflict = exception = False
                stop_session = conversation if mode == "stop" else None
                stop_sequence = sequence if mode == "stop" else None
                earlier = None
            elif stopped and matched_stop:
                # A different tool after a stop is ambiguous unless its use is
                # independently documented before the stopped choice. Only the
                # first non-exception can open this period. Never skip a conflict.
                exception = False
                if value != anchor and value in used:
                    earlier = used[value]
                    anchor = value
            stopped = mode == "stop"
            conflict |= anchor != value
            if not stopped:
                active = None
                if conversation != stop_session:
                    support.setdefault(conversation, sequence)
                    if reviewed and stop_session is None:
                        votes[value][conversation] = sequence
                if not conflict and (stop_session is None or matched_stop and len(support) >= 2):
                    active = value
                    used[value] = sequence

        if len(seen) < 2:
            continue
        count = len(support)
        if stopped and matched_stop:
            state = "stopped"
        elif conflict or (stop_session is not None and (not matched_stop or count < 2)):
            state = "uncertain"
        elif count < 2:
            state = "changed"
        else:
            state = "exception" if exception else "pattern"
        if not changes or state != changes[-1]["state"]:
            changes.append({"sequence": sequence, "state": state})
    result = {"state": state, "conversations": max(count, 1)}
    if reviewed:
        contrast = decision if decision else _choice_evidence(votes, one_off)
        if contrast:
            result["choice_evidence"] = contrast
    if len(changes) > 1:
        result["evolution"] = changes
    if stop_session is not None and state in ("pattern", "exception"):
        result["resumed"] = True
        if earlier is not None:
            first, confirmed, *_ = support.values()
            result["return_evidence"] = {"earlier": earlier, "stop": stop_sequence,
                                         "first": first, "confirmed": confirmed}
    return result


def _history(reports):
    """One vote per conversation. Keep exceptions in the evidence, out of routine support."""
    ordered = sorted(reports, key=lambda item: item[0]["sequence"])
    regular = [(event, fields, value) for event, fields, value in ordered if fields["mode"] != "exception"]
    if len({event["scope"]["conversation_id"] for event, _, _ in regular}) < 2:
        return None
    # In "I recorded X with Y" the object alone cannot distinguish recording from editing.
    # Apply the same constraint to host interpretations and literal reports.
    actions, quotes = set(), set()
    for event, fields, _ in regular:
        if fields["mode"] == "use":
            text = event["observed"]["content"]["text"]
            start, end = fields["action"]
            action = text[start:end].casefold()
            actions.add("use" if action in ("use", "used", "使用", "用") else action)
            quotes.add(text[start:fields.get("quoted_action_end", end)].casefold())
    # Require one reading shared by every report. Pairwise matches cannot
    # transitively connect different actions on the same object.
    if len(actions) > 1 and len(quotes) > 1:
        return None
    return {**_evolution(ordered),
            "sources": [{**{k: event[k] for k in ("event_id", "revision", "sequence")},
                         **{k: fields[k] for k in ("mode", *FIELDS)},
                         **({"automatic": True} if fields.get("automatic") else {})} for event, fields, _ in ordered]}


def _mentions(conn, params, brain, events, pending):
    """A missing annotation can veto a hint, never supply evidence or additional context."""
    mentions = defaultdict(dict)
    for event_id, event in events.items():
        text = event["observed"]["content"].get("text") or ""
        if len(text) > 20_000:  # Even the largest item budget cannot show the complete page.
            return None
        mentions[_scope(event)][event_id] = text.casefold()
    # Also catch a recent counterexample that missed retrieval altogether. The unique
    # brain sequence index bounds the range even when every row is unrelated or hidden.
    after = max(brain["durable_sequence"] - RECENT_EVENTS, min(e["sequence"] for e in events.values()))
    rows = conn.execute(
        "SELECT id,sequence,branch_id,document #>> '{observed,actor_ref}' AS actor,"
        "document #>> '{observed,workspace_ref}' AS project,"
        "left(document #>> '{observed,content,text}',%s) AS content FROM memory_events "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND sequence>%s AND sequence<=%s "
        "AND is_current AND NOT deleted AND NOT suppressed AND NOT retired AND document IS NOT NULL "
        "AND NOT (id=ANY(%s::text[])) AND document->>'origin'='user_statement' "
        "AND document #>> '{scope,visibility}'='private' AND document #>> '{observed,actor_role}'='user' "
        "AND document #>> '{observed,event_kind}'='message' AND document #>> '{observed,delivery_state}'='received' "
        "AND document->'utterance_segments' @> '[{\"act\":\"direct_statement\"}]'::jsonb",
        (MAX_REPORT, *params, after, brain["durable_sequence"], sorted(events)))
    for row in rows:
        # The review cursor, not the subset of submitted annotations, defines
        # the offer. Ordinary reads still check every relevant mention.
        if pending and pending[0] < row["sequence"] <= pending[1]:
            continue
        scope = row["actor"], row["project"], row["branch_id"]
        if scope in mentions and row["content"]:
            mentions[scope][row["id"]] = row["content"].casefold()
    return mentions


def groups_for_read(service, conn, principal, brain, rows, note_overrides, *, singletons=False, incomplete=None, pending=(),
                    criteria=None):
    """Compare only whole indexed groups visible in this exact source selection."""
    params = service._params(principal, brain["id"])
    events = {row["document"]["event_id"]: row["document"] for row in rows
              if row["document"]["observed"]["actor_role"] == "user"}
    if len(events) < (1 if singletons or incomplete is not None else 2):
        return {}, False
    # Only the review needs the semantic cues. They rank eligible evidence
    # locally and must never appear in an original, a handout or a write token.
    columns = ",cue_text" if pending else ""
    indexed = conn.execute(
        f"SELECT event_id,event_revision,experience{columns} FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience IS NOT NULL "
        "AND event_id=ANY(%s::text[])", (*params, sorted(events))).fetchall()
    if len(indexed) < (1 if singletons or incomplete is not None else 2):
        return {}, False
    groups, owners = defaultdict(list), defaultdict(set)
    pairs = set()
    for row in indexed:
        fields = row["experience"]
        key = fields.get("review_pair") or fields["group"]
        groups[key].append(row)
        if criteria is not None and fields.get("criterion_key"):
            criteria[events[row["event_id"]]["sequence"]] = fields["criterion_key"]
        owners[fields["group"]].add(key)
        if fields.get("review_pair"):
            pairs.add(key)
    from .experience_comparisons import MAX_PURPOSES, enabled

    compare = not singletons and 2 <= len(groups) <= MAX_PURPOSES and enabled(service.embedding_provider)
    candidates = {key for key, group in groups.items()
                  if singletons or compare or len(group) > 1 or key in pairs
                  or (criteria and group[0]["experience"].get("criterion_key"))}
    targeted = set(candidates)
    if incomplete is not None:
        targeted.update(key for key, group in groups.items() if not group[0]["experience"].get("automatic"))
    if not targeted:
        return {}, False
    # Every literal purpose and every explicit link must be complete. Never
    # merge two separate histories just because they share some wording.
    purposes = {key for key, tasks in owners.items() if tasks & targeted}
    missing = set()
    for key in purposes:
        if len(owners[key]) > 1:
            missing.update(owners[key])
    for row in conn.execute(
            "SELECT key FROM unnest(%s::text[]) AS g(key) WHERE EXISTS ("
            "SELECT 1 FROM memory_message_cues c WHERE c.tenant_id=%s AND c.owner_id=%s AND c.brain_id=%s "
            "AND c.experience IS NOT NULL AND c.experience->>'group'=g.key AND NOT (c.event_id=ANY(%s::text[])))",
            (sorted(purposes), *params, sorted(events))):
        missing.update(owners[row["key"]])
    if pairs:
        missing.update(row["key"] for row in conn.execute(
            "SELECT key FROM unnest(%s::text[]) AS g(key) WHERE EXISTS ("
            "SELECT 1 FROM memory_message_cues c WHERE c.tenant_id=%s AND c.owner_id=%s AND c.brain_id=%s "
            "AND c.experience->>'review_pair'=g.key AND NOT (c.event_id=ANY(%s::text[])))",
            (sorted(pairs), *params, sorted(events))))
    if incomplete is not None:
        for key in missing:
            group = groups[key]
            bound = MAX_ANCHORED_REPORTS if key in pairs else MAX_HISTORY_REPORTS
            if len(group) < bound and all(not r["experience"].get("automatic") for r in group):
                incomplete.append((key in pairs, max(events[r["event_id"]]["sequence"] for r in group), key))
    candidates.difference_update(missing)
    if not candidates:
        return {}, False
    blocked = overruled_messages(service, conn, principal, brain, events, note_overrides=note_overrides)
    blocked.update(_protected(conn, params, events))
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    mentions = _mentions(conn, params, brain, events, pending)
    if mentions is None:
        return {}, False
    from .choice_outcomes import valid_result
    from .decision_criteria import valid_feedback

    result, clarifications = {}, defaultdict(set)
    for key in list(candidates):
        row = groups[key][0]
        fields = row["experience"]
        if fields.get("mode") not in ("feedback", "outcome"):
            continue
        validate = valid_feedback if fields["mode"] == "feedback" else valid_result
        candidates.remove(key)
        event = events[row["event_id"]]
        if (len(groups[key]) == 1 and row["event_id"] not in blocked
                and row["event_revision"] == event["revision"] and validate(event, fields, boundaries)):
            clarifications[fields["criterion_key"]].add(row["event_id"])
            result[key] = _scope(event), "", [(event, fields, row.get("cue_text") or "")]
    for key in sorted(candidates):
        ids = {r["event_id"] for r in groups[key]}
        if ids & blocked:
            continue
        reports, phrases = [], set()
        for row in groups[key]:
            event, fields = events[row["event_id"]], row["experience"]
            # Preserve old inferred offsets on disk. They cannot count as host-reviewed evidence.
            if row["event_revision"] != event["revision"] or fields["version"] != VERSION:
                break
            text = event["observed"]["content"]["text"]
            quotes = {name: text[slice(*fields[name])] for name in FIELDS}
            expected = {k: fields[k] for k in FIELDS}
            if "quoted_action_end" in fields:
                end = fields["quoted_action_end"]
                if type(end) is not int or not fields["action"][1] < end <= len(text):
                    break
                quotes["action"] = text[fields["action"][0]:end]
                expected["quoted_action_end"] = end
            spans = _evidence(event, boundaries, {**quotes, "mode": fields["mode"]})
            if fields.get("automatic") and report(text) != {**quotes, "mode": fields["mode"]}:
                break
            if _key(event, quotes["purpose"]) != fields["group"] or spans != expected:
                break
            phrases.add(quotes["purpose"].casefold())
            reports.append((event, fields, quotes["value"]))
        else:
            reports.sort(key=lambda r: r[0]["sequence"])
            if key in pairs and not _anchored(reports):
                continue
            # A verified clarification can name the original task. It is itself
            # required evidence when reconstructing this exact criterion.
            if len(reports) == 1 and fields.get("criterion_key"):
                ids.update(clarifications[fields["criterion_key"]])
            if any(phrase in content for event_id, content in mentions[_scope(event)].items()
                   if event_id not in ids for phrase in phrases):
                continue
            result[key] = _scope(event), min(phrases), reports
    return result, compare and len(result) == len(groups)


def _original(event):
    observed = event["observed"]
    original = {key: event[key] for key in ("event_id", "revision", "sequence")}
    original.update(text=observed["content"]["text"], actor_role="user",
                    conversation_id=event["scope"]["conversation_id"], recorded_at=event["system_time"]["recorded_at"])
    if observed.get("workspace_ref"):
        original["workspaces"] = [observed["workspace_ref"]]
    return original


def _comparison(history, by_host):
    return {"possible_state": history["state"], "sources": history["sources"],
            **({"reviewed_by_host": True} if by_host else {}),
            **({"choice_evidence": history["choice_evidence"]} if by_host and "choice_evidence" in history else {}),
            **{k: history[k] for k in ("evolution", "resumed", "return_evidence") if k in history}}


def history_for_read(service, conn, principal, brain, incomplete, selected, remaining):
    """Complete just one selected task. Never follow an edge to another task."""
    if not incomplete:
        return None
    anchored, _, key = max(incomplete)
    params = service._params(principal, brain["id"])
    bound = MAX_ANCHORED_REPORTS if anchored else MAX_HISTORY_REPORTS
    # Both predicates use existing partial indexes. One extra result detects overflow.
    match = "c.experience->>'review_pair'=%s" if anchored else "c.experience IS NOT NULL AND c.experience->>'group'=%s"
    rows = conn.execute(
        "SELECT e.document FROM memory_message_cues c JOIN memory_events e "
        "ON (e.tenant_id,e.owner_id,e.brain_id,e.id,e.revision)="
        "(c.tenant_id,c.owner_id,c.brain_id,c.event_id,c.event_revision) "
        "WHERE c.tenant_id=%s AND c.owner_id=%s AND c.brain_id=%s AND " + match +
        " AND e.is_current AND NOT e.deleted AND NOT e.suppressed AND NOT e.retired "
        "AND e.document IS NOT NULL LIMIT %s", (*params, key, bound + 1)).fetchall()
    direct = {r["document"]["event_id"] for r in selected}
    extra = [r for r in rows if r["document"]["event_id"] not in direct]
    if len(rows) > bound or not 0 < len(extra) <= remaining:
        return None
    verified, _ = groups_for_read(service, conn, principal, brain, [*selected, *extra], None, singletons=True)
    if key not in verified:
        return None
    reports = verified[key][2]
    if len(reports) != len(rows) or any(f.get("automatic") for _, f, _ in reports):
        return None
    history = _history(reports)
    if not history or ("choice_evidence" not in history
                       and not any(f["mode"] in ("switch", "stop") for _, f, _ in reports)):
        return None
    originals = [_original(e) for e, _, _ in reports if e["event_id"] not in direct]
    if not anchored:
        return {"history": history, "originals": originals}
    if len(reports) == 2:
        if history["state"] not in ("changed", "stopped"):
            return None
        return {"comparison": _comparison(history, True), "original": originals[0]}
    return {"comparison": _comparison(history, True), "originals": originals}


def describe(snapshot, provider):
    """Run the optional standalone comparison on unlinked tasks only, outside the brain lock."""
    from .experience_comparisons import pairs

    groups, compare = snapshot
    result, unpaired = {}, {}
    histories, comparisons = [], []
    for key, group in groups.items():
        reports = group[2]
        if reports[0][1]["mode"] in ("feedback", "outcome"):
            continue
        linked = bool(reports[0][1].get("review_pair"))
        if not linked:
            unpaired[key] = group
        if history := _history(reports):
            if linked:
                comparisons.append(_comparison(history, True))
            else:
                histories.append(history)
    if compare and len(unpaired) >= 2:
        for a, b in pairs(provider, unpaired):
            # The host explicitly distinguished these tasks. A similar purpose
            # cannot turn them back into an inferred same-task change.
            criterion = unpaired[a][2][0][1].get("criterion_key")
            if criterion and criterion == unpaired[b][2][0][1].get("criterion_key"):
                continue
            if unpaired[a][0] == unpaired[b][0] and (history := _history(unpaired[a][2] + unpaired[b][2])):
                comparisons.append(_comparison(history, False))
    if histories:
        result["experience_histories"] = sorted(histories, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    if comparisons:
        result["experience_comparisons"] = sorted(
            comparisons, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    return result
