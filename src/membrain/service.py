import contextvars
import copy
import hashlib
import json
import math
import re
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
from psycopg.types.json import Jsonb

from . import cognition, recall_deadline, source_scripts
from .contracts import CONTRACT_VERSION, validate
from .helpers import DomainError, deep_copy, digest, now, uid


def _moment(value):
    """A time with an offset, in UTC; None when it has no offset or cannot be represented in UTC (a valid date-time
    such as 0001-01-01T00:00:00+23:59 falls outside the range of dates)."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return moment.astimezone(UTC) if moment.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def original_recording(event: dict) -> str | None:
    """When the server first recorded an archived event: the earliest valid recording time the archive carries for
    it (an earlier restore's ``restored_from_recorded_at`` or its ``recorded_at``), never later than now. A recording
    time, never an occurrence time; None when the archive carries none."""
    system_time = event.get("system_time") if isinstance(event.get("system_time"), dict) else {}
    times = [moment for moment in (_moment(system_time.get(key)) for key in ("restored_from_recorded_at",
                                                                               "recorded_at")) if moment]
    if not times:
        return None
    return min(*times, _moment(now())).isoformat().replace("+00:00", "Z")


def _vector(text):
    pieces = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]", text.casefold())
    pieces += [a + b for a, b in zip(pieces, pieces[1:])]
    values = [0.0] * 256
    for piece in pieces:
        hashed = hashlib.blake2s(piece.encode(), digest_size=4).digest()
        values[int.from_bytes(hashed[:2], "big") % 256] += 1 if hashed[2] % 2 else -1
    norm = math.sqrt(sum(v * v for v in values)) or 1
    return "[" + ",".join(str(v / norm) for v in values) + "]"


TIMELINE_ROLES = frozenset({"user", "assistant", "operator", "tool"})
READ_ACTIONS = frozenset({"recall", "inspect"})
_READING = contextvars.ContextVar("membrain_reading", default=False)


@contextmanager
def reading():
    """Mark the brain accesses in this block as reads: they share the brain row instead of locking it exclusively.

    Readers then run side by side, while every writer (and erasure, recovery and job leases, which all take the row
    ``FOR UPDATE``) still waits for them and they for it. A write attempted inside the block fails loudly.
    """
    token = _READING.set(True)
    try:
        yield
    finally:
        _READING.reset(token)


def _writable():
    if _READING.get():
        raise RuntimeError("A read-only memory request tried to change memory.")


@contextmanager
def _same():
    yield


class MemoryService:
    def __init__(self, database, *, embedding_provider=None, access_time_provider=None, recall_runner=None):
        if access_time_provider is not None and not callable(access_time_provider):
            raise ValueError("The access time provider must be callable.")
        if recall_runner is not None and not callable(recall_runner):
            raise ValueError("The recall runner must be callable.")
        self.database = database
        self.embedding_provider = embedding_provider
        self.access_time_provider = access_time_provider
        self.recall_runner = recall_runner
        self.request_runner = None

    @property
    def embedding_provider(self):
        """The embedding provider when it can embed now, otherwise ``None``.

        Every caller decides on embeddings through this property, so readiness, not presence, enables them. A local
        model is configured before its download finishes; until the provider reports ``ready`` the service behaves
        exactly as without a provider (keyword recall, no embedding jobs, no embedding budget). Readiness only ever
        moves from false to true, so a caller that saw no provider never meets a half-enabled one later.
        """
        provider = self._embedding_provider
        return provider if provider is not None and getattr(provider, "ready", True) else None

    @embedding_provider.setter
    def embedding_provider(self, provider):
        self._embedding_provider = provider

    def _params(self, principal, brain_id):
        return principal.tenant_id, principal.principal_id, brain_id

    def _brain(self, conn, principal, brain_id):
        """Lock the brain row for this transaction and apply any erasure the recovery registry holds for it.

        Inside ``reading()`` the row is locked ``FOR SHARE``: reads of one brain no longer wait for each other, but
        still wait for, and hold off, every transaction that locks it ``FOR UPDATE`` (writes, erasure, restore,
        recovery and job leases). An erasure recorded in the registry but not yet in the database is never read
        around: the reader then takes the row exclusively and applies it first, as every other access does.

        A reader never waits for the exclusive lock while it holds the shared one: two readers doing that at once
        would each wait for the other (a deadlock PostgreSQL resolves by aborting one). The shared lock is taken in a
        savepoint, and a reader that finds a pending erasure rolls back to it, which gives the row up, before asking
        for it exclusively. It then applies the erasure, reads the row again and checks that nothing is left pending.
        Whether an erasure is pending cannot change while the row is held shared: intents are recorded, and applied,
        only by transactions holding it exclusively, so the check made under the shared lock stays true until commit.
        """
        from .recovery_authority import pending_erasure, reconcile_brain

        query = "SELECT * FROM memory_brains WHERE tenant_id=%s AND owner_id=%s AND id=%s FOR "
        params = self._params(principal, brain_id)
        reading = _READING.get()
        if reading:
            with conn.transaction() as shared:
                row = conn.execute(query + "SHARE", params).fetchone()
                if row is None:
                    raise DomainError("not_found_or_forbidden", "Brain is unavailable.")
                if not pending_erasure(self.database, conn, principal, row):
                    return row
                raise psycopg.Rollback(shared)  # Releases the shared row lock before the exclusive one is requested.
        row = conn.execute(query + "UPDATE", params).fetchone()
        if row is None:
            raise DomainError("not_found_or_forbidden", "Brain is unavailable.")
        token = _READING.set(False)
        try:
            reconcile_brain(self.database, conn, principal, row)
        finally:
            _READING.reset(token)
        if reading:
            # The row was given up and taken again (another reader may have applied the erasure in between), so
            # what was read under the shared lock is not trusted: read it again and verify nothing is pending.
            row = conn.execute(query + "UPDATE", params).fetchone()
            if row is None:
                raise DomainError("not_found_or_forbidden", "Brain is unavailable.")
            if pending_erasure(self.database, conn, principal, row):
                raise DomainError("deletion_in_progress", "A deletion is still being applied. Retry shortly.", True)
        return row

    def _scope(self, principal, brain, target=None):
        target = target or {}
        return {
            "tenant_id": principal.tenant_id,
            "brain_id": brain["id"],
            "principal_binding_id": principal.principal_id,
            "conversation_id": target.get("conversation_ref"),
            "branch_id": target.get("branch_ref"),
            "visibility": "private",
            "access_policy_id": f"owner:{brain['id']}",
            "policy_revision": 1,
            "scope_generation": brain["scope_generation"],
        }

    def _rebind(self, document, principal, brain):
        return self._bind_document(deep_copy(document), principal, brain)

    def _bind_document(self, result, principal, brain):
        """Bind a freshly decoded database document in place; borrowed records use _rebind instead."""
        old_scope = result["scope"]
        scope = self._scope(principal, brain, {
            "conversation_ref": old_scope.get("conversation_id"),
            "branch_ref": old_scope.get("branch_id"),
        })
        scope["visibility"] = old_scope["visibility"]
        result["scope"] = scope
        if "disclosure_basis" in result:
            basis = result["disclosure_basis"]
            basis["dependency_generation"] = brain["dependency_generation"]
            for path in basis["support_paths"]:
                previous = path["permitted_scope"]
                path["permitted_scope"] = {**scope, **{key: previous[key] for key in (
                    "visibility", "conversation_id", "branch_id")}}
                path["dependency_generation"] = brain["dependency_generation"]
        return result

    def _public_brain(self, brain):
        return {key: brain[key] for key in (
            "id", "name", "scope_generation", "dependency_generation", "durable_sequence", "indexed_sequence"
        )}

    def create_brain(self, principal, name):
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise DomainError("validation_failed", "Brain name must contain 1 to 200 characters.")
        with self.database.transaction(principal) as conn:
            row = conn.execute(
                "INSERT INTO memory_brains(id,tenant_id,owner_id,name) VALUES (%s,%s,%s,%s) RETURNING *",
                (uid(), principal.tenant_id, principal.principal_id, name.strip()),
            ).fetchone()
            return self._public_brain(row)

    def list_brains(self, principal):
        with self.database.transaction(principal) as conn:
            return [self._public_brain(row) for row in conn.execute(
                "SELECT * FROM memory_brains WHERE tenant_id=%s AND owner_id=%s ORDER BY created_at,id",
                (principal.tenant_id, principal.principal_id),
            )]

    def ensure_brain(self, principal, brain_id, name):
        if not isinstance(brain_id, str) or not brain_id.strip() or len(brain_id) > 256:
            raise DomainError("validation_failed", "A stable brain identity is required.")
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise DomainError("validation_failed", "Brain name must contain 1 to 200 characters.")
        with self.database.transaction(principal) as conn:
            conn.execute(
                "INSERT INTO memory_brains(id,tenant_id,owner_id,name) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (brain_id, principal.tenant_id, principal.principal_id, name.strip()),
            )
            return self._public_brain(self._brain(conn, principal, brain_id))

    def handle(self, principal, request):
        return self.respond(principal, request)[0]

    def respond(self, principal, request):
        """``handle``, plus whether the returned envelope is the very object this call validated as an
        ActionResponse, unchanged since. Inline cached responses and errors require caller validation; responses
        returned by a request worker are validated again in this process before returning a true flag."""
        return self._respond(principal, request)

    def _respond(self, principal, request, *, embedding=None):
        action = request.get("action", "observe")
        envelope = {
            "message_type": "response", "contract_version": CONTRACT_VERSION,
            "request_id": request.get("request_id", uid()), "action": action,
        }
        try:
            validate("ActionRequest", request)
            if request["target"].get("collection_refs"):
                raise DomainError("unsupported_capability", "Collection sharing is not configured.")
            from .vector_jobs import query_embedding

            vector, vector_snapshot, embedding_calls = (
                query_embedding(self, principal, request) if embedding is None else embedding)
            if self.request_runner is not None and action in {"recall", "prepare"}:
                provider = self.embedding_provider
                response, _ = self.request_runner(principal, request, (vector, vector_snapshot, embedding_calls),
                                                  provider.space if provider is not None else None,
                                                  access_at=self.access_time_provider() if self.access_time_provider else None)
                validate("ActionResponse", response)
                return response, True
            with self.database.transaction(principal) as conn, (reading() if action in READ_ACTIONS else _same()):
                deadline = recall_deadline.remaining(min(request["payload"].get("budget", {}).get("max_wall_time_ms", 10000), 30000))
                conn.execute("SELECT set_config('statement_timeout',%s,true), set_config('lock_timeout',%s,true)",
                             (str(deadline), str(deadline)))
                brain = self._brain(conn, principal, request["target"]["brain_ref"])
                params = self._params(principal, brain["id"])
                key = request["payload"].get("idempotency_key", request["request_id"])
                if action in READ_ACTIONS:
                    # Readers share the brain row, so requests with one idempotency key take turns here instead:
                    # the second finds the first one's stored response.
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                                 (digest(["request", *params, action, key]),))
                fingerprint = digest({"action": action, "target": request["target"], "payload": request["payload"]})
                cached_column = "NULL::jsonb" if action in READ_ACTIONS else "response"
                existing = conn.execute(
                    f"SELECT request_hash,{cached_column} AS response FROM memory_requests "
                    "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND action=%s AND key=%s",
                    (*params, action, key),
                ).fetchone()
                from .legacy_erasure import REDACTED_DIGEST

                if existing:
                    # Content erasure wipes fingerprints (erasure.apply_erasure): such a request is answered as one
                    # whose stored response is gone.
                    if existing["request_hash"] not in (fingerprint, REDACTED_DIGEST):
                        raise DomainError("idempotency_conflict", "Idempotency key has different content.")
                    if action in READ_ACTIONS:
                        from .read_cache import load

                        cached = load(conn, params, action, key)
                    else:
                        cached = existing["response"]
                    if cached is not None:
                        response = copy.deepcopy(cached)
                        response["request_id"] = request["request_id"]
                        return response, False
                    if action != "observe":
                        raise DomainError("version_conflict", "Cached response expired or was invalidated; use a new request ID.")
                    # An unrelated brain write invalidates replay responses, not the source events. Recheck the
                    # current recording fence and each event's identity/content through _observe. Its duplicate
                    # path does not re-run learning or append events. The brain lock serializes this replacement.
                    conn.execute(
                        "DELETE FROM memory_requests WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                        "AND action=%s AND key=%s", (*params, action, key),
                    )
                if vector_snapshot:
                    from .snapshots import validate_source_snapshot

                    validate_source_snapshot(conn, self, principal, brain, vector_snapshot)
                if action in {"prepare", "recall"}:
                    result = getattr(self, "_" + action)(conn, principal, brain, request, query_embedding=vector)
                else:
                    result = getattr(self, "_" + action)(conn, principal, brain, request)
                if embedding_calls:
                    result["usage"]["embedding_calls"] += embedding_calls
                    result["usage"]["actual_cost_microunits"] = None
                if action in {"recall", "prepare"}:
                    result["usage"]["elapsed_ms"] = recall_deadline.elapsed(result["usage"]["elapsed_ms"])
                envelope.update(outcome="completed", server_scope=self._scope(principal, brain, request["target"]), result=result)
                validate("ActionResponse", envelope)
                recall_deadline.remaining(deadline)
                # Passive recall diagnostics remain in the replay receipt. Only actual selections and
                # feedback need separate durable trace rows for learning.
                conn.execute(
                    "INSERT INTO memory_requests(tenant_id,owner_id,brain_id,action,key,request_hash,response) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                    (*params, action, key, fingerprint, None if action in READ_ACTIONS else Jsonb(envelope)),
                )
                if action in READ_ACTIONS:
                    from .read_cache import store

                    store(conn, params, action, key, envelope)
                recall_deadline.remaining(deadline)
            return envelope, True
        except DomainError as error:
            envelope.pop("result", None)
            envelope.pop("server_scope", None)
            envelope.update(outcome="conflict" if "conflict" in error.code else "rejected", error=error.as_dict())
        except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
            envelope.pop("result", None)
            envelope.pop("server_scope", None)
            envelope.update(outcome="failed", error={"code": "budget_exceeded", "message": "Database deadline exceeded.", "retryable": True})
        except psycopg.errors.TransactionRollback:
            # A deadlock or serialization failure aborted the whole transaction (including any response stored
            # with it), so nothing was read or changed: the request can simply be sent again.
            envelope.pop("result", None)
            envelope.pop("server_scope", None)
            envelope.update(outcome="failed", error={"code": "dependency_unavailable", "retryable": True,
                                                     "message": "Memory was busy with another request. Retry it."})
        except psycopg.OperationalError:
            envelope.pop("result", None)
            envelope.pop("server_scope", None)
            envelope.update(outcome="failed", error={"code": "dependency_unavailable", "message": "Database is unavailable.", "retryable": True})
        authority = getattr(self.database, "recovery_authority", None)
        if action == "forget" and authority is not None and authority.recorded_intent(principal, request):
            envelope.update(outcome="failed", error={
                "code": "deletion_in_progress", "retryable": True,
                "message": "A durable deletion intent was recorded. Reconcile it before treating deletion as complete.",
            })
        return envelope, False

    def _advance(self, conn, principal, brain, *, scope=False):
        _writable()
        brain["dependency_generation"] += 1
        if scope:
            brain["scope_generation"] += 1
        conn.execute(
            "UPDATE memory_brains SET dependency_generation=%s,scope_generation=%s "
            "WHERE tenant_id=%s AND owner_id=%s AND id=%s",
            (brain["dependency_generation"], brain["scope_generation"], *self._params(principal, brain["id"])),
        )
        conn.execute(
            "UPDATE memory_requests SET response=NULL WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND response IS NOT NULL",
            self._params(principal, brain["id"]),
        )
        conn.execute("DELETE FROM memory_read_cache WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s",
                     self._params(principal, brain["id"]))

    def _job(self, conn, principal, brain, kind, payload, state="queued"):
        _writable()
        job_id = uid()
        conn.execute(
            "INSERT INTO memory_jobs(tenant_id,owner_id,brain_id,id,kind,payload,state) VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (*self._params(principal, brain["id"]), job_id, kind, Jsonb(payload), state),
        )
        return {"job_id": job_id, "state": state, "revision": 1, "created_at": now(), "details": []}

    def _invalidate(self, conn, principal, brain, event_ids=(), memory_ids=()):
        rows = conn.execute(
            "WITH RECURSIVE affected(id) AS ("
            "SELECT id FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND (event_ids && %s::text[] OR id=ANY(%s::text[])) "
            "UNION SELECT a.id FROM memory_assertions a JOIN affected b ON b.id=ANY(a.memory_ids) "
            "WHERE a.tenant_id=%s AND a.owner_id=%s AND a.brain_id=%s) "
            "UPDATE memory_assertions SET invalidated=true WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND id IN (SELECT id FROM affected) RETURNING id",
            (*self._params(principal, brain["id"]), list(event_ids), list(memory_ids),
             *self._params(principal, brain["id"]), *self._params(principal, brain["id"])),
        ).fetchall()
        affected = sorted({row["id"] for row in rows})
        params = self._params(principal, brain["id"])
        from .legacy_erasure import (
            invalidate_belief_relations,
            invalidate_contributions,
            invalidate_pattern_views,
        )

        invalidate_pattern_views(conn, params, event_ids=event_ids, memory_ids=set(affected) | set(memory_ids))
        invalidate_belief_relations(conn, params, event_ids=event_ids, memory_ids=set(affected) | set(memory_ids))
        conn.execute(
            "UPDATE memory_jobs SET result=NULL,state='superseded',lease_token_digest=NULL,lease_expires_at=NULL "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND "
            "(source_event_ids && %s::text[] OR source_memory_ids && %s::text[])",
            (*params, list(event_ids), affected),
        )
        conn.execute(
            "UPDATE memory_episodes SET invalidated=true,state='invalidated',document=NULL "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND event_ids && %s::text[]",
            (*params, list(event_ids)),
        )
        conn.execute(
            "UPDATE memory_associations SET invalidated=true WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND (event_ids && %s::text[] OR source_id=ANY(%s::text[]) OR target_id=ANY(%s::text[]))",
            (*params, list(event_ids), affected, affected),
        )
        conn.execute("DELETE FROM memory_embeddings WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND memory_id=ANY(%s::text[])",
                     (*params, affected))
        from . import message_cues

        message_cues.erase(conn, params, event_ids)
        invalidate_contributions(conn, params, event_ids=event_ids, memory_ids=set(affected) | set(memory_ids))
        return affected

    def _dependent_events(self, conn, principal, brain, event_ids):
        from .erasure import dependent_events

        return dependent_events(conn, self._params(principal, brain["id"]), event_ids)

    def _retire_dependent_events(self, conn, principal, brain, event_ids):
        descendants = self._dependent_events(conn, principal, brain, event_ids) - set(event_ids)
        conn.execute(
            "UPDATE memory_events SET retired=true WHERE tenant_id=%s AND owner_id=%s "
            "AND brain_id=%s AND id=ANY(%s::text[])",
            (*self._params(principal, brain["id"]), list(descendants)),
        )
        return descendants

    def _append_event(self, conn, principal, brain, target, incoming, *, event_id=None, imported=False,
                      segmentation_rule_version=cognition.RULE_VERSION, restored_from_recorded_at=None):
        from .recording_control import require_recording

        _writable()
        require_recording(brain)
        cognition._range(incoming["occurred_time"])
        params = self._params(principal, brain["id"])
        previous = conn.execute(
            "SELECT * FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND producer_ref=%s AND source_key=%s ORDER BY source_revision DESC LIMIT 1",
            (*params, incoming["producer_ref"], incoming["source_event_key"]),
        ).fetchone()
        input_hash = digest(incoming)
        if previous and (previous["conversation_id"] != target.get("conversation_ref") or previous["branch_id"] != target.get("branch_ref")):
            raise DomainError("idempotency_conflict", "Source event key belongs to a different conversation or branch.")
        if len(json.dumps(incoming, ensure_ascii=False).encode()) > 262144:
            raise DomainError("validation_failed", "One event may contain at most 256 KiB.")
        if previous and previous["source_revision"] == incoming["source_revision"]:
            if previous["deleted"]:
                # Erased: its digests are gone, so it is not compared, and it is never brought back. The answer a
                # capture revoked by the erasure gets; hosts drop such a queued copy without reporting a failure.
                raise DomainError("recording_stale", "This message was erased; a copy captured before is not recorded.")
            if previous["input_hash"] != input_hash:
                raise DomainError("idempotency_conflict", "Source event version has different content.")
            return previous["id"], True, None
        if previous and (previous["deleted"] or previous["suppressed"]):
            raise DomainError("deletion_in_progress", "A deleted source cannot be reintroduced as an edit.")
        if previous and incoming["source_revision"] < previous["source_revision"]:
            raise DomainError("version_conflict", "Source revision is older than the recorded revision.")
        if previous:
            conn.execute(
                "UPDATE memory_events SET is_current=false WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
                (*params, previous["id"]),
            )
            descendants = self._retire_dependent_events(conn, principal, brain, [previous["id"]])
            invalidated = self._invalidate(conn, principal, brain, event_ids=[previous["id"], *descendants])
            # An undelivered draft is never evidence, so recording its delivery changes nothing derived from it.
            # Advancing here would make every other turn and cognitive job in the brain stale on each reply.
            draft = (previous["document"] or {}).get("observed", {}).get("delivery_state") == "draft"
            if descendants or invalidated or not draft:
                self._advance(conn, principal, brain)
        brain["durable_sequence"] += 1
        document = {
            "event_id": previous["id"] if previous else (event_id or uid()),
            "revision": previous["revision"] + 1 if previous else 1,
            "sequence": brain["durable_sequence"], "scope": self._scope(principal, brain, target),
            "observed": copy.deepcopy(incoming), "system_time": {
                "recorded_at": now(), "superseded_at": None,
                **({"restored_from_recorded_at": restored_from_recorded_at} if restored_from_recorded_at else {})},
            "content_sha256": digest(incoming["content"]),
            "origin": "document_import" if imported else {
                "user": "user_statement", "assistant": "assistant_output", "tool": "tool_observation",
                "operator": "operator_correction", "system": "system_observation", "external": "external_message",
            }[incoming["actor_role"]],
            "origin_verification": "unverified_import" if imported else "unknown",
            "previous_revision": previous["revision"] if previous else None,
            "segmentation_rule_version": segmentation_rule_version,
            "utterance_segments": cognition.classify_segments(
                incoming["content"], rule_version=segmentation_rule_version),
        }
        validate("Event", document)
        conn.execute(
            "INSERT INTO memory_events(tenant_id,owner_id,brain_id,id,revision,sequence,producer_ref,source_key,"
            "source_revision,conversation_id,branch_id,content_hash,input_hash,document) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (*params, document["event_id"], document["revision"], document["sequence"], incoming["producer_ref"],
             incoming["source_event_key"], incoming["source_revision"], target.get("conversation_ref"),
             target.get("branch_ref"), document["content_sha256"], input_hash, Jsonb(document)),
        )
        conn.execute(
            "UPDATE memory_brains SET durable_sequence=%s WHERE tenant_id=%s AND owner_id=%s AND id=%s",
            (brain["durable_sequence"], *params),
        )
        from .note_sources import link

        link(self, conn, principal, brain, document)
        job = self._job(conn, principal, brain, "extract", {"event_id": document["event_id"], "revision": document["revision"]})
        return document["event_id"], False, job["job_id"]

    def _observe(self, conn, principal, brain, request):
        from .recording_control import require_recording

        require_recording(brain, request["payload"].get("expected_recording_revision"))
        accepted, duplicates, jobs = [], [], []
        if len(request["payload"]["events"]) > 1000:
            raise DomainError("validation_failed", "An observation batch may contain at most 1000 events.")
        from .mood import MOOD_CONVERSATION
        from .persona import PERSONA_CONVERSATION

        if request["target"].get("conversation_ref") == PERSONA_CONVERSATION:
            raise DomainError("invalid_evidence", "Persona versions are written through the persona API.")
        from .relationship import RELATIONSHIP_CONVERSATION

        if request["target"].get("conversation_ref") == RELATIONSHIP_CONVERSATION:
            raise DomainError("invalid_evidence", "Relationship records are written through the relationship API.")
        if request["target"].get("conversation_ref") == MOOD_CONVERSATION:
            raise DomainError("invalid_evidence", "The companion's mood is set through the mood API.")
        from .affect import AFFECT_CONVERSATION

        if request["target"].get("conversation_ref") == AFFECT_CONVERSATION:
            # Otherwise any client could store "the user said they felt ..." with no note and no source behind it.
            raise DomainError("invalid_evidence", "Feelings are recorded with the note they belong to.")
        from .persona_growth import PROPOSALS_CONVERSATION
        from .persona_growth import observe_feedback as observe_persona_feedback

        if request["target"].get("conversation_ref") == PROPOSALS_CONVERSATION:
            raise DomainError("invalid_evidence", "Personality suggestions are made by memBrain from your feedback.")
        for event in request["payload"]["events"]:
            if event["producer_ref"] in ("memory-service", "archive-import") or event["event_kind"] == "source_correction":
                raise DomainError("invalid_evidence", "Correction audit records are created by the service.")
            event_id, duplicate, job_id = self._append_event(conn, principal, brain, request["target"], event)
            (duplicates if duplicate else accepted).append(event_id)
            if not duplicate and event["actor_role"] == "assistant" and event.get("parent_source_event_keys"):
                # A host-recorded reply restates what it answers. Recorded as depending on that message, it is
                # hidden, erased and exported with it, as a reply generated by the runtime already is.
                conn.execute(
                    "INSERT INTO memory_event_dependencies(tenant_id,owner_id,brain_id,input_event_id,output_event_id) "
                    "SELECT DISTINCT %s,%s,%s,p.id,%s FROM memory_events p WHERE p.tenant_id=%s AND p.owner_id=%s "
                    "AND p.brain_id=%s AND p.producer_ref=%s AND p.source_key=ANY(%s::text[]) AND p.id<>%s "
                    "ON CONFLICT DO NOTHING",
                    (*self._params(principal, brain["id"]), event_id, *self._params(principal, brain["id"]),
                     event["producer_ref"], list(event["parent_source_event_keys"]), event_id))
            if not duplicate and event["actor_role"] == "user" and event["delivery_state"] == "received":
                # Feedback on the companion's manner may bring a persona suggestion to its threshold (P2).
                observe_persona_feedback(self, conn, principal, brain, request["target"], event, event_id)
            if job_id:
                jobs.append(job_id)
        return {"accepted_event_ids": accepted, "duplicate_event_ids": duplicates,
                "durable_through_sequence": brain["durable_sequence"], "indexed_through_sequence": brain["indexed_sequence"],
                "consolidation_job_ids": jobs, "scope_generation": brain["scope_generation"]}

    def _events(self, conn, principal, brain, *, include_retired=False, event_ids=None,
                after_sequence=None, limit=512, descending=False):
        clauses, extra = [], []
        if event_ids is not None:
            clauses.append("id=ANY(%s::text[])")
            extra.append(list(event_ids))
        if after_sequence is not None:
            clauses.append("sequence>%s")
            extra.append(after_sequence)
        selection = " AND (" + " OR ".join(clauses) + ")" if clauses else ""
        ordering = " DESC" if descending else " ASC"
        return [self._bind_document(row["document"], principal, brain) for row in conn.execute(
            "SELECT document FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND is_current AND NOT deleted AND NOT suppressed AND document IS NOT NULL "
            "AND (%s OR NOT retired)" + selection + " ORDER BY sequence" + ordering + " LIMIT %s",
            (*self._params(principal, brain["id"]), include_retired, *extra, limit),
        )]

    def _evidence(self, refs, events):
        lookup = {(e["event_id"], e["revision"]): e for e in events}
        for reference in refs:
            event = lookup.get((reference["event_id"], reference["event_revision"]))
            if not event or event["content_sha256"] != reference["source_content_sha256"]:
                raise DomainError("invalid_evidence", "Evidence is unavailable or stale.")
            span = reference.get("span")
            if span and not (0 <= span["start"] < span["end"] <= len(event["observed"]["content"].get("text", ""))):
                raise DomainError("invalid_evidence", "Evidence span is outside the source.")
        return [lookup[(r["event_id"], r["event_revision"])] for r in refs]

    def _default_working(self, principal, brain, target):
        return {"scope": self._scope(principal, brain, target), "revision": 0, "through_sequence": 0,
                "items": [], "open_loops": [], "updated_at": now()}

    def _working(self, conn, principal, brain, target, events):
        row = conn.execute(
            "SELECT document FROM memory_working_states WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND conversation_id=%s AND branch_id=%s",
            (*self._params(principal, brain["id"]), target.get("conversation_ref", ""), target.get("branch_ref", "")),
        ).fetchone()
        state = self._rebind(row["document"], principal, brain) if row else self._default_working(principal, brain, target)
        return self._working_from_events(state, events) if events is not None else state

    def _working_from_events(self, state, events):
        state = copy.deepcopy(state)
        for field in ("items", "open_loops"):
            retained = []
            for item in state[field]:
                try:
                    self._evidence(item["evidence_refs"], events)
                    retained.append(item)
                except DomainError:
                    pass
            state[field] = retained
        return state

    def _working_save(self, conn, principal, brain, target, state):
        conn.execute(
            "INSERT INTO memory_working_states(tenant_id,owner_id,brain_id,conversation_id,branch_id,revision,document) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(tenant_id,brain_id,conversation_id,branch_id) "
            "DO UPDATE SET revision=EXCLUDED.revision,document=EXCLUDED.document",
            (*self._params(principal, brain["id"]), target["conversation_ref"], target["branch_ref"], state["revision"], Jsonb(state)),
        )

    def _state(self, conn, principal, brain, candidate_total):
        rebuilding = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM memory_jobs WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND kind='rebuild' AND state<>'completed') AS value", self._params(principal, brain["id"]),
        ).fetchone()["value"]
        return {"durable_sequence": brain["durable_sequence"], "indexed_sequence": brain["indexed_sequence"],
                "dependency_generation": brain["dependency_generation"], "scope_generation": brain["scope_generation"],
                "candidate_total": candidate_total, "rebuilding": rebuilding}

    def _superseded_evidence(self, conn, principal, brain, event_ids):
        if not event_ids:
            return []
        rows = conn.execute(
            "SELECT reference.value AS reference FROM memory_events e "
            "CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof("
            "e.document #> '{observed,content,structured,superseded_evidence_refs}')='array' THEN "
            "e.document #> '{observed,content,structured,superseded_evidence_refs}' ELSE '[]'::jsonb END) "
            "AS reference(value) WHERE e.tenant_id=%s AND e.owner_id=%s AND e.brain_id=%s "
            "AND e.is_current AND NOT e.deleted AND NOT e.suppressed "
            "AND e.producer_ref IN ('memory-service','archive-import') "
            "AND e.document #>> '{observed,event_kind}'='source_correction' "
            "AND reference.value->>'event_id'=ANY(%s::text[])",
            (*self._params(principal, brain["id"]), list(event_ids)),
        ).fetchall()
        references = []
        for row in rows:
            try:
                validate("EvidenceRef", row["reference"])
                references.append(row["reference"])
            except DomainError:
                continue
        return references

    def _current_captures(self, conn, principal, brain, event, *, rule_version=None):
        superseded = self._superseded_evidence(conn, principal, brain, [event["event_id"]])
        return [memory for memory in cognition.extract_event(event, rule_version=rule_version)
                if not any(cognition.evidence_overlaps(reference, old)
                           for reference in memory["evidence_refs"] for old in superseded)]

    def _retrieval(self, conn, principal, brain, target, query, recall_plan=None, query_embedding=None,
                   *, save_traces=True, with_working=False):
        params = self._params(principal, brain["id"])
        from .belief_resolution import frozen_relations, resolution_evidence
        from .belief_store import load_belief_relations
        from .candidates import collect_candidates, merge_belief_candidates

        access_at = cognition._stamp(
            self.access_time_provider() if self.access_time_provider is not None else now()
        ).isoformat()
        total = conn.execute(
            "SELECT count(*) AS value FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND is_current AND NOT invalidated AND NOT deleted AND NOT suppressed", params,
        ).fetchone()["value"]
        memories, candidate_state = collect_candidates(
            conn, self, principal, brain, target, query, recall_plan, query_embedding,
            access_at=access_at,
        )
        beliefs = load_belief_relations(
            conn, self, principal, brain, self._scope(principal, brain, target),
            candidate_state["candidate_versions"],
        )
        memories = merge_belief_candidates(memories, candidate_state, beliefs, selected=recall_plan is not None)
        # Recall does not read working state: only prepare shows it, because commit and checkpoint still write it.
        raw_working = (self._working(conn, principal, brain, target, None) if with_working
                       else self._default_working(principal, brain, target))
        source_ids = {r["event_id"] for memory in memories for r in memory["evidence_refs"]}
        source_ids.update(event_id for memory in memories for event_id in memory.get("root_event_ids", []))
        source_ids.update(event["event_id"] for event in beliefs["events"])
        source_ids.update(r["event_id"] for field in ("items", "open_loops") for item in raw_working[field] for r in item["evidence_refs"])
        source_ids.update(query.get("query_event_ids", []))
        source_ids.update(query["cue_event_ids"])
        if recall_plan is not None:
            source_ids.update(ref["event_id"] for ref in recall_plan["observed_event_refs"])
        if query.get("evidence_cutoff", {}).get("event_id"):
            source_ids.add(query["evidence_cutoff"]["event_id"])
        events = self._events(conn, principal, brain, event_ids=sorted(source_ids)[:1024], limit=1024)
        tail = self._events(conn, principal, brain, after_sequence=brain["indexed_sequence"], limit=129)
        truncated = len(source_ids) > 1024 or len(tail) > 128
        events = list({event["event_id"]: event for event in events + beliefs["events"] + tail[:128]}.values())
        working = self._working_from_events(raw_working, events)
        state = self._state(conn, principal, brain, total)
        state.update(candidate_state)
        state.update(belief_relations=beliefs["relations"], belief_incomplete_versions=beliefs["incomplete_versions"],
                     belief_memories=memories)
        # Whether every source the recall needed was read; conditions are judged unknown otherwise.
        state["context_observations_complete"] = len(source_ids) <= 1024
        if recall_plan is not None:
            lookup = {(event["event_id"], event["revision"]): event for event in events}
            scope = self._scope(principal, brain, target)
            for ref in recall_plan["observed_event_refs"]:
                source = lookup.get((ref["event_id"], ref["revision"]))
                if source is None or not cognition._scope_allows(source["scope"], scope):
                    raise DomainError("source_unavailable", "A source observed during recall is unavailable.")
            known = {(memory["memory_id"], memory["revision"]) for memory in memories}
            for event in events:
                for memory in self._current_captures(conn, principal, brain, event):
                    if (memory["memory_id"], memory["revision"]) not in known:
                        memories.append(self._rebind(memory, principal, brain))
            state["selected_versions"] = recall_plan["memory_versions"]
            state["candidate_versions"] = [(ref["memory_id"], ref["revision"]) for ref in recall_plan["memory_versions"]]
        state["source_truncated"] = truncated or candidate_state["source_truncated"]
        state["superseded_evidence_refs"] = self._superseded_evidence(
            conn, principal, brain, [event["event_id"] for event in events]
        )
        state["working_event_metadata"] = {
            event["event_id"]: event for event in events
            if not (event["scope"]["conversation_id"] == target.get("conversation_ref")
                    and event["scope"]["branch_id"] is not None
                    and event["scope"]["branch_id"] != target.get("branch_ref"))
        }
        state["verified_working_evidence_refs"] = [r for field in ("items", "open_loops") for item in working[field] for r in item["evidence_refs"]]
        # Both callers validate this result in full later, after their last change to it: _recall's as the result
        # of the ActionResponse that handle validates, _prepare's as cognition.prepare's RecallResult input. Until
        # then it is only read here, and the traces it carries are validated one by one before they are saved.
        runner = self.recall_runner or cognition.recall
        timed_query = {**query, "budget": {**query["budget"], "max_wall_time_ms": recall_deadline.remaining(query["budget"]["max_wall_time_ms"])}}
        result = runner(self._scope(principal, brain, target), timed_query, memories, events, state,
                        access_at=access_at, validate_result=False)
        if recall_plan is not None:
            frozen = sorted(recall_plan.get("belief_relation_refs", []),
                            key=lambda value: (value["relation_id"], value["revision"]))
            if frozen != frozen_relations(result["items"]):
                raise DomainError("context_stale", "Belief relations changed during recall planning.")
            expected = {(v["memory_id"], v["revision"]) for v in recall_plan["memory_versions"]}
            found = {(item["memory"]["memory_id"], item["memory"]["revision"]) for item in result["items"]}
            observed = {(ref["event_id"], ref["revision"]) for ref in recall_plan["observed_event_refs"]}
            if expected != found or any(
                (ref["event_id"], ref["event_revision"]) not in observed
                for item in result["items"] for ref in (
                    item["memory"]["evidence_refs"] + resolution_evidence(item.get("belief_resolution", {})))
            ):
                raise DomainError("invalid_evidence", "Selected memory versions are unavailable or unsupported.")
        if save_traces:
            self._save_traces(conn, principal, brain, result.get("recall_traces", []))
        return result, working, state

    def _recall(self, conn, principal, brain, request, query_embedding=None):
        # handle saves the traces once the response that contains them has been validated.
        return self._retrieval(conn, principal, brain, request["target"], request["payload"],
                               query_embedding=query_embedding, save_traces=False)[0]

    def _prepare(self, conn, principal, brain, request, query_embedding=None):
        payload = request["payload"]
        if ("expected_dependency_generation" in payload
                and payload["expected_dependency_generation"] != brain["dependency_generation"]):
            raise DomainError("context_stale", "Memory changed during recall planning.")
        if payload.get("assess_orientation"):
            # The assessment routed a turn of the removed runtime mode to its orientation step; it always needed
            # that turn. ``turn_id`` is only an identifier for this packet now, whatever turn it once named.
            raise DomainError("unsupported_capability", "Orientation assessment was part of the removed runtime mode.")
        events = self._events(conn, principal, brain, event_ids=payload["latest_input_event_ids"], limit=128)
        lookup = {e["event_id"]: e for e in events}
        if any(i not in lookup for i in payload["latest_input_event_ids"]):
            raise DomainError("invalid_evidence", "Latest input event is unavailable.")
        latest = [lookup[i]["observed"]["content"].get("text", "") for i in payload["latest_input_event_ids"]]
        query = {"query": "\n".join(latest) or "current conversation", "intent": "continue_conversation",
                 "cue_event_ids": payload["latest_input_event_ids"], "query_event_ids": payload["latest_input_event_ids"],
                 "additional_cues": [], "read_fence": payload["read_fence"], "budget": payload["budget"]}
        query["budget"] = {**payload["budget"], "max_context_tokens": 64000}
        for field in ("evidence_mode", "evidence_cutoff"):
            if field in payload:
                query[field] = payload[field]
        plan = payload.get("recall_plan")
        result, working, state = self._retrieval(conn, principal, brain, request["target"], query, plan, query_embedding,
                                                 with_working=True)
        state["recent_events"] = self._recent_context(conn, principal, brain, request["target"], payload)
        safe_payload = copy.deepcopy(payload)
        capabilities = safe_payload["capabilities"]
        capabilities["verification_state"] = "declared"
        capabilities["verified_at"] = None
        if capabilities["guarantee_level"] == "full_lifecycle":
            capabilities["guarantee_level"] = "partial_automation"
        capabilities["limitations"].append("Lifecycle guarantees have not been independently verified by this service.")
        packet = cognition.prepare(self._scope(principal, brain, request["target"]), safe_payload, working, result, state)
        self._save_traces(conn, principal, brain, packet.get("recall_traces", []))
        return packet

    def _recent_context(self, conn, principal, brain, target, payload):
        plan = payload.get("recall_plan")
        limit = payload.get("recent_event_limit", 0)
        if plan is None and not limit:
            return []
        params = self._params(principal, brain["id"])
        inputs = self._events(conn, principal, brain, event_ids=payload["latest_input_event_ids"], limit=128)
        cutoff = min((event["sequence"] for event in inputs), default=brain["durable_sequence"] + 1)
        if plan is None:
            rows = conn.execute(
                "SELECT document FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                "AND conversation_id=%s AND branch_id=%s AND is_current AND NOT deleted AND NOT suppressed "
                "AND NOT retired AND document IS NOT NULL AND sequence<%s AND NOT (id=ANY(%s::text[])) "
                "AND document #>> '{observed,event_kind}'='message' "
                "AND document #>> '{observed,actor_role}' IN ('user','assistant') "
                "AND document #>> '{observed,delivery_state}' IN ('received','delivered','partially_delivered') "
                "ORDER BY sequence DESC LIMIT %s",
                (*params, target.get("conversation_ref"), target.get("branch_ref"), cutoff,
                 payload["latest_input_event_ids"], limit),
            ).fetchall()
            events = [self._rebind(row["document"], principal, brain) for row in reversed(rows)]
        else:
            events = self._events(conn, principal, brain,
                                  event_ids=[ref["event_id"] for ref in plan["recent_event_refs"]], limit=8)
            lookup = {(event["event_id"], event["revision"]): event for event in events}
            events = []
            observed = {(ref["event_id"], ref["revision"]) for ref in plan["observed_event_refs"]}
            for ref in plan["recent_event_refs"]:
                key = (ref["event_id"], ref["revision"])
                event = lookup.get(key)
                if (event is None or key not in observed or event["event_id"] in payload["latest_input_event_ids"]
                        or event["sequence"] >= cutoff
                        or event["scope"]["conversation_id"] != target.get("conversation_ref")
                        or event["scope"]["branch_id"] != target.get("branch_ref")
                        or event["observed"]["event_kind"] != "message"
                        or event["observed"]["actor_role"] not in ("user", "assistant")
                        or event["observed"]["delivery_state"] not in ("received", "delivered", "partially_delivered")):
                    raise DomainError("source_unavailable", "Recent conversation context changed.")
                events.append(event)
        superseded = {ref["event_id"] for ref in self._superseded_evidence(
            conn, principal, brain, [event["event_id"] for event in events]
        )}
        if plan is not None and any(event["event_id"] in superseded for event in events):
            raise DomainError("context_stale", "Recent conversation context was corrected.")
        return sorted((event for event in events if event["event_id"] not in superseded),
                      key=lambda event: event["sequence"])

    def _usage(self, text, budget, elapsed=0):
        tokens = len(json.dumps(text, ensure_ascii=False, separators=(",", ":")).encode())
        if tokens > budget["max_context_tokens"]:
            raise DomainError("budget_exceeded", "Conservative context size exceeds the requested budget.")
        return {"context_tokens": tokens, "token_counting": "conservative_estimate", "model_calls": 0,
                "embedding_calls": 0, "expansion_steps": 0, "elapsed_ms": int(elapsed * 1000),
                "actual_cost_microunits": 0, "reserved_background_cost_microunits": 0,
                "currency": budget["currency"], "stopped_by": "completed"}

    def _inspect(self, conn, principal, brain, request):
        payload = request["payload"]
        params = self._params(principal, brain["id"])
        events = self._events(conn, principal, brain, include_retired=True,
                              event_ids=[r["event_id"] for r in payload["evidence_refs"]], limit=1024)
        memories, found_events, unavailable = [], {}, []
        for memory_id in payload["memory_ids"]:
            rows = conn.execute(
                "SELECT * FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s "
                "AND NOT deleted AND NOT suppressed AND document IS NOT NULL ORDER BY revision DESC",
                (*params, memory_id),
            ).fetchall()
            if not rows:
                unavailable.append({"requested_ref": memory_id, "reason": "not_found_or_forbidden"})
                continue
            for row in (rows if payload["include_corrections"] else rows[:1]):
                document = self._rebind(row["document"], principal, brain)
                if row["invalidated"]:
                    document["disclosure_basis"]["validation_state"] = "invalidated"
                    document["lifecycle"] = "superseded"
                memories.append(document)
        extra = self._events(conn, principal, brain, include_retired=True,
                             event_ids={r["event_id"] for m in memories for r in m["evidence_refs"]}, limit=1024)
        events = list({e["event_id"]: e for e in events + extra}.values())
        for reference in payload["evidence_refs"] + [r for m in memories for r in m["evidence_refs"]]:
            try:
                event = self._evidence([reference], events)[0]
                found_events[event["event_id"]] = event
                if payload["include_successors"]:
                    for following in self._events(conn, principal, brain, include_retired=True,
                                                   after_sequence=event["sequence"], limit=1):
                        found_events[following["event_id"]] = following
            except DomainError:
                unavailable.append({"requested_ref": reference["event_id"], "reason": "not_found_or_forbidden"})
        result = {"memories": memories, "events": list(found_events.values()), "unavailable_refs": unavailable}
        result["usage"] = self._usage(result, payload["budget"])
        return result

    def _publish(self, conn, principal, brain, memory):
        memory = self._rebind(memory, principal, brain)
        validate("MemoryAssertion", memory)
        conn.execute(
            "INSERT INTO memory_assertions(tenant_id,owner_id,brain_id,id,revision,document,event_ids,memory_ids,search_text,embedding,source_han_majority) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,%s) ON CONFLICT(tenant_id,brain_id,id,revision) DO NOTHING",
            (*self._params(principal, brain["id"]), memory["memory_id"], memory["revision"], Jsonb(memory),
             list({r["event_id"] for r in memory["evidence_refs"]} | set(memory.get("root_event_ids", []))),
             list({r["memory_id"] for r in memory["derivation"]["source_memory_versions"]}),
             memory["statement"], _vector(memory["statement"]), source_scripts.classify(memory)),
        )
        if self.embedding_provider:
            from .vector_jobs import embedding_job_id

            job_id = embedding_job_id(memory["memory_id"], memory["revision"], self.embedding_provider)
            conn.execute(
                "INSERT INTO memory_jobs(tenant_id,owner_id,brain_id,id,kind,payload,state,source_event_ids,source_memory_ids) "
                "VALUES(%s,%s,%s,%s,'embed',%s,'queued',%s,%s) ON CONFLICT DO NOTHING",
                (*self._params(principal, brain["id"]), job_id,
                 Jsonb({"memory_id": memory["memory_id"], "revision": memory["revision"]}),
                 list({r["event_id"] for r in memory["evidence_refs"]} | set(memory.get("root_event_ids", []))),
                 [memory["memory_id"]]),
            )
        return memory

    def _proposal(self, proposal, events):
        sources = self._evidence(proposal["evidence_refs"], events)
        if not sources:
            raise DomainError("invalid_evidence", "A published assertion requires source events.")
        candidates = [m for event in sources for m in cognition.extract_event(event)]
        for memory in candidates:
            source = next(e for e in sources if e["event_id"] == memory["evidence_refs"][0]["event_id"])
            raw = source["observed"]["content"].get("text", "")
            exact_capture = proposal["statement"] == memory["statement"]
            exact_direct_source = (
                proposal["statement"] == raw
                and source["observed"]["actor_role"] in ("user", "operator")
                and all(segment["act"] in ("direct_statement", "correction", "confirmation")
                        for segment in source["utterance_segments"])
            )
            if exact_capture or exact_direct_source:
                if proposal["memory_kind"] != memory["memory_kind"] or proposal["world_hint"] != memory["world"]:
                    raise DomainError("invalid_evidence", "A proposal must keep the memory kind and world of the statement it restates.")
                return memory
        raise DomainError("invalid_evidence", "A proposal must restate a statement captured from its source exactly.")

    def _save_traces(self, conn, principal, brain, traces, *, validated=False):
        """``validated`` only for traces already validated as RecallTraces, unchanged since. Every trace is
        validated before any is written."""
        if not validated:
            for trace in traces:
                validate("RecallTrace", trace)
        params = self._params(principal, brain["id"])
        if traces:
            conn.execute(
                "INSERT INTO memory_traces(tenant_id,owner_id,brain_id,id,document) "
                "SELECT %s,%s,%s,trace.document->>'trace_id',trace.document "
                "FROM jsonb_array_elements(%s::jsonb) WITH ORDINALITY AS trace(document,position) "
                "ORDER BY trace.position "
                "ON CONFLICT(tenant_id,brain_id,id) DO NOTHING",
                (*params, Jsonb(traces)),
            )

    def _feedback(self, conn, principal, brain, target, payload, events):
        from .feedback import record_feedback

        traces = []
        lookup = {e["event_id"]: e for e in events}
        for proposal in payload.get("recall_feedback", []):
            kind = proposal["kind"]
            if kind in ("candidate_hit", "context_selected", "quoted"):
                raise DomainError("invalid_evidence", "Internal trace kinds can only be emitted by service instrumentation.")
            memory = conn.execute(
                "SELECT id,revision,document FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s "
                "AND is_current AND NOT deleted AND NOT suppressed AND NOT invalidated",
                (*self._params(principal, brain["id"]), proposal["memory_id"]),
            ).fetchone()
            if not memory:
                raise DomainError("invalid_evidence", "Feedback memory is unavailable.")
            source = "model_estimate"
            if kind != "background_influence":
                event = lookup.get(proposal["feedback_event_id"])
                required_role = "tool" if kind == "observed_outcome" else "user"
                if not event or event["observed"]["actor_role"] != required_role:
                    raise DomainError("invalid_evidence", "Feedback requires the actual external source.")
                if (event["scope"]["conversation_id"] != target.get("conversation_ref")
                        or event["scope"]["branch_id"] != target.get("branch_ref")
                        or event["observed"]["delivery_state"] != "received"
                        or event["observed"]["interpretation_hint"] != "real_world_report"
                        or not event["utterance_segments"]
                        or cognition._world(event["observed"], cognition._content_text(event["observed"]["content"])) != "real_world"
                        or any(segment["act"] not in ({"direct_statement", "confirmation", "correction"}
                            | ({"not_applicable"} if required_role == "tool" else set())) for segment in event["utterance_segments"])):
                    raise DomainError("invalid_evidence", "Feedback must be an actual response in this context.")
                if required_role == "tool" and event["origin_verification"] != "verified_producer":
                    raise DomainError("invalid_evidence", "Tool outcomes require a registered, verified producer.")
                if required_role == "user" and (event["origin"] != "user_statement"
                                                 or event["origin_verification"] == "unverified_import"):
                    raise DomainError("invalid_evidence", "User feedback requires an original received statement.")
                self._evidence(proposal["evidence_refs"], events)
                if not any(r["event_id"] == event["event_id"] for r in proposal["evidence_refs"]):
                    raise DomainError("invalid_evidence", "Feedback evidence must refer to the external event.")
                text = event["observed"]["content"].get("text", "")
                if kind == "user_confirmed" and not re.fullmatch(r"\s*(yes|correct|confirmed|对|是的|没错|确认)[。.!！\s]*", text, re.I):
                    raise DomainError("invalid_evidence", "The source is not an explicit confirmation.")
                if kind == "user_corrected" and not re.fullmatch(r"\s*(不是|不对|错了|incorrect|wrong)[。.!！\s]*", text, re.I):
                    raise DomainError("invalid_evidence", "The source is not an explicit correction.")
                source = "tool_observation" if required_role == "tool" else "user_message"
            trace = {"trace_id": uid(), "recall_id": proposal["recall_id"], "retrieval_snapshot_id": "feedback:" + proposal["recall_id"],
                     "scope": self._scope(principal, brain, target), "turn_id": payload["turn_id"], "memory_id": proposal["memory_id"],
                     "memory_revision": memory["revision"],
                     "kind": kind, "source": source, "feedback_event_id": proposal["feedback_event_id"] if source != "model_estimate" else None,
                     "evidence_refs": proposal["evidence_refs"], "recorded_at": now(),
                     "allowed_effect": "none" if source == "model_estimate" else "external_reassessment"}
            traces.append(trace)
            if source != "model_estimate" and kind in {"user_confirmed", "user_corrected"}:
                params = self._params(principal, brain["id"])
                if record_feedback(conn, self, principal, brain, target,
                                   self._rebind(memory["document"], principal, brain), proposal, event):
                    self._save_traces(conn, principal, brain, [trace])
                    conn.execute("UPDATE memory_traces SET applied_at=now() WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
                                 (*params, trace["trace_id"]))
        self._save_traces(conn, principal, brain, traces)
        return traces

    def _grounded_working_value(self, item, events, target):
        sources = self._evidence(item["evidence_refs"], events)
        for event, reference in zip(sources, item["evidence_refs"], strict=True):
            observed = event["observed"]
            if (observed["actor_role"] not in ("user", "operator")
                    or observed["interpretation_hint"] != "real_world_report"
                    or event["scope"]["conversation_id"] != target.get("conversation_ref")
                    or event["scope"]["branch_id"] != target.get("branch_ref")
                    or not event["utterance_segments"]
                    or any(segment["act"] not in ("direct_statement", "correction", "confirmation")
                           for segment in event["utterance_segments"])):
                continue
            raw = observed["content"].get("text", "")
            span = reference.get("span")
            full_source = span is None or (span["start"] == 0 and span["end"] == len(raw))
            if full_source and item["value"] == raw:
                return "\n".join(memory["statement"] for memory in cognition.extract_event(event))
            for memory in cognition.extract_event(event):
                evidence_span = memory["evidence_refs"][0].get("span")
                covered = span is None or (evidence_span is not None
                    and span["start"] <= evidence_span["start"]
                    and span["end"] >= evidence_span["end"])
                if covered and item["value"] == memory["statement"]:
                    return memory["statement"]
        raise DomainError("invalid_evidence", "Grounded working content must preserve a supported source statement.")

    def _commit(self, conn, principal, brain, request):
        payload, target = request["payload"], request["target"]
        needed = set(payload["delivered_event_ids"])
        needed.update(r["event_id"] for item in payload["proposed_items"] + payload["proposed_open_loops"] + payload["assertion_proposals"] for r in item["evidence_refs"])
        needed.update(r["event_id"] for item in payload.get("recall_feedback", []) for r in item["evidence_refs"])
        if len(needed) > 1024:
            raise DomainError("validation_failed", "A commit may reference at most 1024 source events.")
        events = self._events(conn, principal, brain, event_ids=needed, limit=1024)
        state = self._working(conn, principal, brain, target, events)
        if state["revision"] != payload["expected_working_revision"]:
            raise DomainError("version_conflict", "Working state changed.", current_revision=state["revision"])
        lookup = {e["event_id"]: e for e in events}
        for event_id in payload["delivered_event_ids"]:
            event = lookup.get(event_id)
            if not event or event["observed"]["delivery_state"] not in ("delivered", "partially_delivered"):
                raise DomainError("invalid_evidence", "Only actual delivered events can be committed.")
        for item in payload["proposed_items"] + payload["proposed_open_loops"]:
            self._evidence(item["evidence_refs"], events)
        items = copy.deepcopy(payload["proposed_items"])
        for item in items:
            if item["knowledge_state"] == "grounded":
                item["value"] = self._grounded_working_value(item, events, target)
        if any(loop["state"] != "unknown" for loop in payload["proposed_open_loops"]):
            raise DomainError("unsupported_capability", "memBrain does not check an open loop's status; propose open loops with state unknown.")
        state.update(revision=state["revision"] + 1, through_sequence=brain["durable_sequence"],
                     items=items, open_loops=payload["proposed_open_loops"], updated_at=now())
        self._working_save(conn, principal, brain, target, state)
        accepted, rejected = 0, 0
        for proposal in payload["assertion_proposals"]:
            try:
                memory = self._proposal(proposal, events)
                memory["memory_id"] = uid()
                self._publish(conn, principal, brain, memory)
                accepted += 1
            except DomainError:
                rejected += 1
        traces = self._feedback(conn, principal, brain, target, payload, events)
        return {"working_state": state, "accepted_proposal_count": accepted, "rejected_proposal_count": rejected,
                "consolidation_job_ids": [], "recall_traces": traces}

    def _coverage(self, brain, through):
        return {"durable_through_sequence": brain["durable_sequence"], "indexed_through_sequence": brain["indexed_sequence"],
                "tail_covered_through_sequence": brain["durable_sequence"], "snapshot_revision": brain["dependency_generation"],
                "read_fence_satisfied": brain["durable_sequence"] >= through, "search_exhaustive": True, "limitations": [],
                "dependency_generation": brain["dependency_generation"], "projection_generation": brain["dependency_generation"], "rebuilding": False}

    def _checkpoint(self, conn, principal, brain, request):
        payload = request["payload"]
        raw = self._working(conn, principal, brain, request["target"], None)
        needed = {r["event_id"] for field in ("items", "open_loops") for item in raw[field] for r in item["evidence_refs"]}
        state = self._working(conn, principal, brain, request["target"],
                              self._events(conn, principal, brain, event_ids=needed, limit=1024))
        if state["revision"] != payload["expected_working_revision"]:
            raise DomainError("version_conflict", "Working state changed.", current_revision=state["revision"])
        self._working_save(conn, principal, brain, request["target"], state)
        safe = payload["through_sequence"] <= brain["durable_sequence"]
        return {"checkpoint_id": uid(), "working_revision": state["revision"], "coverage": self._coverage(brain, payload["through_sequence"]),
                "restore_strategy": ("indexed_state" if brain["indexed_sequence"] >= payload["through_sequence"] else "state_plus_unindexed_tail") if safe else "not_ready",
                "compaction_safe": safe, "created_at": now()}

    def _correct(self, conn, principal, brain, request):
        payload, target = request["payload"], request["target"]
        params = self._params(principal, brain["id"])
        row = conn.execute(
            "SELECT * FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s AND is_current "
            "AND NOT deleted AND NOT suppressed", (*params, payload["memory_id"]),
        ).fetchone()
        if not row:
            raise DomainError("not_found_or_forbidden", "Memory is unavailable.")
        if row["revision"] != payload["expected_revision"] or brain["dependency_generation"] != payload["expected_dependency_generation"]:
            raise DomainError("version_conflict", "Memory or dependency generation changed.", current_revision=row["revision"])
        needed = set(payload["correction_event_ids"])
        needed.update(r["event_id"] for r in payload.get("replacement", {}).get("evidence_refs", []))
        events = self._events(conn, principal, brain, event_ids=needed, limit=1024)
        lookup = {e["event_id"]: e for e in events}
        if any(i not in lookup for i in payload["correction_event_ids"]):
            raise DomainError("invalid_evidence", "Correction source is unavailable.")
        if any(lookup[i]["observed"]["actor_role"] not in ("user", "operator", "tool") for i in payload["correction_event_ids"]):
            raise DomainError("invalid_evidence", "Correction requires an external source.")
        updated = copy.deepcopy(row["document"])
        if payload["operation"] != "retract":
            updated = self._proposal(payload["replacement"], events)
            if not {r["event_id"] for r in updated["evidence_refs"]}.issubset(set(payload["correction_event_ids"])):
                raise DomainError("invalid_evidence", "Replacement must be supported by the correction sources.")
        old_generation = brain["dependency_generation"]
        self._advance(conn, principal, brain)
        old_evidence = copy.deepcopy(row["document"]["evidence_refs"])
        overlapping = conn.execute(
            "SELECT id,document FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s "
            "AND brain_id=%s AND is_current AND NOT deleted AND NOT suppressed "
            "AND document IS NOT NULL AND event_ids && %s::text[]",
            (*params, row["event_ids"]),
        ).fetchall()
        affected_ids = {row["id"]}
        for candidate in overlapping:
            if any(cognition.evidence_overlaps(reference, old)
                   for reference in candidate["document"]["evidence_refs"] for old in old_evidence):
                affected_ids.add(candidate["id"])
        descendants = self._retire_dependent_events(conn, principal, brain, row["event_ids"])
        invalidated = self._invalidate(conn, principal, brain, event_ids=descendants,
                                       memory_ids=sorted(affected_ids))
        conn.execute(
            "UPDATE memory_jobs SET result=NULL,state='superseded',lease_token_digest=NULL,lease_expires_at=NULL "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND kind IN ('orient','consolidate') "
            "AND source_event_ids && %s::text[]",
            (*params, sorted({reference["event_id"] for reference in old_evidence})),
        )
        from .legacy_erasure import invalidate_belief_relations

        invalidate_belief_relations(conn, params, event_ids={reference["event_id"] for reference in old_evidence})
        conn.execute(
            "UPDATE memory_assertions SET is_current=false WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
            (*params, row["id"]),
        )
        updated.update(memory_id=row["id"], revision=row["revision"] + 1,
                       lifecycle="retracted" if payload["operation"] == "retract" else "active",
                       system_time={"recorded_at": now(), "superseded_at": None})
        updated["derivation"]["method"] = "human_correction"
        updated = self._publish(conn, principal, brain, updated)
        if payload["operation"] == "retract":
            conn.execute(
                "UPDATE memory_assertions SET invalidated=true WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
                (*params, row["id"]),
            )
        audit = {"source_event_key": "correction:" + uid(), "source_revision": 1, "producer_ref": "memory-service",
                 "actor_ref": principal.principal_id, "actor_role": "operator", "event_kind": "source_correction",
                 "content": {"media_type": "application/json", "structured": {"memory_id": row["id"], "operation": payload["operation"], "source_event_ids": payload["correction_event_ids"], "superseded_evidence_refs": old_evidence}},
                 "occurred_time": {"start": now(), "end": None, "precision": "exact", "basis": "source_explicit"},
                 "interpretation_hint": "real_world_report", "delivery_state": "received"}
        correction_id, _, _ = self._append_event(conn, principal, brain, target, audit)
        job = self._job(conn, principal, brain, "rebuild", {"event_ids": payload["correction_event_ids"]})
        return {"updated_memory": updated, "invalidated_derivation_ids": invalidated, "rebuild_job": job,
                "transaction": {"correction_id": correction_id, "committed_at": now(), "correction_event_ids": payload["correction_event_ids"],
                                "durable_through_sequence": brain["durable_sequence"], "previous_dependency_generation": old_generation,
                                "dependency_generation": brain["dependency_generation"], "stale_projection_reads_blocked": True}}

    def _forget(self, conn, principal, brain, request, *, revoke_recording=True):
        from .erasure import apply_erasure, check_erasure_snapshot, resolve_targets

        self._archive_guard(conn, principal)
        authority = getattr(self.database, "recovery_authority", None)
        if authority is not None:
            return authority.forget(self, conn, principal, brain, request, revoke_recording=revoke_recording)
        payload = request["payload"]
        check_erasure_snapshot(brain, payload)
        event_ids, memory_ids = resolve_targets(self, conn, principal, brain, payload["selector"])
        return apply_erasure(self, conn, principal, brain, event_ids=event_ids,
                             memory_ids=memory_ids, mode=payload["mode"], revoke_recording=revoke_recording)

    def _archive_guard(self, conn, principal):
        key = digest([principal.tenant_id, principal.principal_id, "archive-erasure"])
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

    def _sanitize_archive(self, conn, principal, document):
        from .archive_views import (
            all_memories,
            archive_identities,
            memory_parents,
            memory_sources,
            sanitize_views,
        )

        data = copy.deepcopy(document)
        identities = {e["event_id"] for e in data["events"]}
        identities.update(archive_identities(data))
        identities.update(m["memory_id"] for m in data["memories"])
        identities.update(r["event_id"] for m in data["memories"] for r in m["evidence_refs"])
        identities.update(value for edge in data.get("event_dependencies", []) for value in edge.values())
        identities.update(r["event_id"] for m in data["memories"]
                          for path in m["disclosure_basis"]["support_paths"] for r in path["evidence_refs"])
        identities.update(r["event_id"] for state in data["working_states"] for field in ("items", "open_loops")
                          for item in state[field] for r in item["evidence_refs"])
        tombstones = [dict(row) for row in conn.execute(
            "SELECT object_kind,object_id,mode FROM memory_tombstones "
            "WHERE tenant_id=%s AND owner_id=%s AND object_id=ANY(%s::text[])",
            (principal.tenant_id, principal.principal_id, sorted(identities)),
        )] + data["tombstones"]
        erased_events = {t["object_id"] for t in tombstones
                         if t["object_kind"] == "event" and t["mode"] == "erase_content"}
        erased_memories = {t["object_id"] for t in tombstones
                           if t["object_kind"] == "memory" and t["mode"] == "erase_content"}
        edges = data.get("event_dependencies", [])
        while True:
            descendants = {edge["output_event_id"] for edge in edges if edge["input_event_id"] in erased_events}
            if descendants.issubset(erased_events):
                break
            erased_events.update(descendants)
        removed_events = {e["event_id"] for e in data["events"] if e["event_id"] in erased_events}
        while True:
            invalidated = {
                m["memory_id"] for m in all_memories(data)
                if memory_sources(m).intersection(erased_events)
                or any(key[0] in erased_memories for key in memory_parents(m))
            }
            if invalidated.issubset(erased_memories):
                break
            erased_memories.update(invalidated)
        original_memory_count = len(all_memories(data))
        from .persona import archived_event

        # An accepted suggestion's reason leaves without the dates of its messages (some may be deleted since):
        # an archive is the user's own copy of what is stored, and is read back through the same dated reason.
        data["events"] = [archived_event(e) for e in data["events"] if e["event_id"] not in erased_events]
        data["memories"] = [m for m in data["memories"] if m["memory_id"] not in erased_memories]
        sanitize_views(data, erased_events, erased_memories)
        working_affected = any(r["event_id"] in erased_events for state in data["working_states"]
                               for field in ("items", "open_loops") for item in state[field]
                               for r in item["evidence_refs"])
        if removed_events or len(all_memories(data)) != original_memory_count or working_affected:
            data["working_states"] = []
        data["excluded_deleted_event_ids"] = sorted(set(data.get("excluded_deleted_event_ids", [])) | removed_events)
        data["retired_event_ids"] = [i for i in data.get("retired_event_ids", []) if i not in erased_events]
        tombstones.extend({"object_kind": "event", "object_id": event_id, "mode": "erase_content"}
                          for event_id in removed_events)
        # Re-sanitizing an uploaded archive must not change its manifest through tombstone ordering alone.
        known = {(t["object_kind"], t["object_id"], t["mode"]): t for t in tombstones}
        data["tombstones"] = [known[key] for key in sorted(known)]
        return data

    def _archive(self, conn, principal, archive_id):
        from .recovery_authority import archive_barrier

        self._archive_guard(conn, principal)
        archive_barrier(self.database, conn, principal)
        row = conn.execute(
            "SELECT a.* FROM memory_archives a JOIN memory_brains b ON "
            "a.tenant_id=b.tenant_id AND a.owner_id=b.owner_id AND a.brain_id=b.id "
            "WHERE a.tenant_id=%s AND a.owner_id=%s AND a.id=%s",
            (principal.tenant_id, principal.principal_id, archive_id),
        ).fetchone()
        if not row:
            raise DomainError("not_found_or_forbidden", "Archive is unavailable.")
        sanitized = self._sanitize_archive(conn, principal, row["document"])
        if sanitized != row["document"]:
            row["document"], row["manifest_hash"] = sanitized, digest(sanitized)
            conn.execute(
                "UPDATE memory_archives SET document=%s,manifest_hash=%s "
                "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
                (Jsonb(sanitized), row["manifest_hash"], principal.tenant_id,
                 principal.principal_id, row["brain_id"], archive_id),
            )
        return row

    def _export(self, conn, principal, brain, request):
        from .archive_views import export_views
        from .recovery_authority import archive_barrier

        self._archive_guard(conn, principal)
        archive_barrier(self.database, conn, principal)
        payload = request["payload"]
        params = self._params(principal, brain["id"])
        memories = [self._rebind(row["document"], principal, brain) for row in conn.execute(
            "SELECT document FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND is_current AND NOT invalidated AND NOT suppressed AND NOT deleted AND document IS NOT NULL", params,
        )] if payload["include_assertions"] else []
        states = [self._rebind(row["document"], principal, brain) for row in conn.execute(
            "SELECT document FROM memory_working_states WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params,
        )] if payload["include_working_states"] else []
        tombstones = [dict(row) for row in conn.execute(
            "SELECT object_kind,object_id,mode FROM memory_tombstones WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params,
        )]
        data = {"format": "agent-memory-jsonl-bundle", "format_version": CONTRACT_VERSION,
                "events": self._events(conn, principal, brain, include_retired=True, limit=5001) if payload["include_events"] else [],
                "memories": memories, "working_states": states, "tombstones": tombstones,
                "source_brain_id": brain["id"], "created_at": now(), "archive_origin": "local_export"}
        data["retired_event_ids"] = [r["id"] for r in conn.execute(
            "SELECT DISTINCT id FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND retired", params)]
        data["event_dependencies"] = [dict(row) for row in conn.execute(
            "SELECT input_event_id,output_event_id FROM memory_event_dependencies "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params)]
        export_views(conn, self, principal, brain, data,
                     include_views=payload["include_assertions"] and payload["include_events"])
        self._validate_archive(data)
        data = self._sanitize_archive(conn, principal, data)
        archive_id, manifest = uid(), digest(data)
        conn.execute(
            "INSERT INTO memory_archives(tenant_id,owner_id,brain_id,id,manifest_hash,document) VALUES(%s,%s,%s,%s,%s,%s)",
            (*params, archive_id, manifest, Jsonb(data)),
        )
        job = self._job(conn, principal, brain, "export", {"archive_id": archive_id}, state="completed")
        includes = ["provenance", "tombstones", "model_versions"]
        if data.get("belief_relations") or any(data["cognitive_views"][field] for field in ("episodes", "members", "associations")):
            includes.append("relations")
        includes += [name for name, flag in (("events", "include_events"), ("assertions", "include_assertions"), ("working_states", "include_working_states")) if payload[flag]]
        return {"archive_id": archive_id, "format": data["format"], "format_version": CONTRACT_VERSION,
                "manifest_sha256": manifest, "status": "ready", "download_ref": archive_id,
                "expires_at": None, "includes": includes, "job": job}

    def download_archive(self, principal, archive_id):
        with self.database.transaction(principal) as conn:
            archive = self._archive(conn, principal, archive_id)
            return {"archive_id": archive["id"], "manifest_sha256": archive["manifest_hash"], "document": archive["document"]}

    def _validate_archive(self, document):
        if not isinstance(document, dict) or document.get("format") != "agent-memory-jsonl-bundle" or document.get("format_version") != CONTRACT_VERSION:
            raise DomainError("invalid_archive", "Unsupported archive format.")
        try:
            encoded_size = len(json.dumps(document, ensure_ascii=False, allow_nan=False).encode())
        except (ValueError, TypeError, UnicodeEncodeError, RecursionError):
            raise DomainError("invalid_archive", "Archive must contain bounded JSON values.") from None
        if encoded_size > 16_000_000:
            raise DomainError("invalid_archive", "Archive exceeds the 16 MB import limit.")
        for field, definition in (("events", "Event"), ("memories", "MemoryAssertion"), ("working_states", "WorkingState")):
            if not isinstance(document.get(field), list) or len(document[field]) > 5000:
                raise DomainError("invalid_archive", "Archive collection is invalid or too large.")
            for item in document[field]:
                validate(definition, item)
        if not isinstance(document.get("tombstones"), list):
            raise DomainError("invalid_archive", "Archive requires a deletion manifest.")
        for tombstone in document["tombstones"]:
            if set(tombstone) != {"object_kind", "object_id", "mode"} or tombstone["object_kind"] not in ("event", "memory") or tombstone["mode"] not in ("suppress_recall", "erase_content") or not isinstance(tombstone["object_id"], str):
                raise DomainError("invalid_archive", "Invalid deletion manifest.")
        for event in document["events"]:
            if digest(event["observed"]["content"]) != event["content_sha256"]:
                raise DomainError("invalid_archive", "Archive event hash does not match its content.")
            # A restore reads these recording times in UTC; one that has no UTC form makes the archive invalid.
            for key in ("recorded_at", "restored_from_recorded_at"):
                if key in event["system_time"] and _moment(event["system_time"][key]) is None:
                    raise DomainError("invalid_archive", "Archive event recording times must be representable in UTC.")
        if not isinstance(document.get("retired_event_ids", []), list) or not all(isinstance(x, str) for x in document.get("retired_event_ids", [])):
            raise DomainError("invalid_archive", "Invalid retired source manifest.")
        excluded = document.get("excluded_deleted_event_ids", [])
        if not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded):
            raise DomainError("invalid_archive", "Invalid excluded source manifest.")
        edges = document.get("event_dependencies", [])
        if not isinstance(edges, list) or len(edges) > 100000:
            raise DomainError("invalid_archive", "Invalid event dependency manifest.")
        for edge in edges:
            if (not isinstance(edge, dict) or set(edge) != {"input_event_id", "output_event_id"}
                    or any(not isinstance(value, str) or not 1 <= len(value) <= 256 for value in edge.values())
                    or edge["input_event_id"] == edge["output_event_id"]):
                raise DomainError("invalid_archive", "Invalid event dependency manifest.")
        from .archive_views import validate_extensions

        try:
            validate_extensions(document)
        except (TypeError, KeyError, ValueError, OverflowError, RecursionError):
            raise DomainError("invalid_archive", "Cognitive archive structure or source manifest is invalid.") from None

    def upload_archive(self, principal, brain_id, document):
        from .recording_control import require_recording

        document = copy.deepcopy(document)
        if isinstance(document, dict):
            document["archive_origin"] = "untrusted_upload"
        self._validate_archive(document)
        with self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            require_recording(brain)
            self._archive_guard(conn, principal)
            from .recovery_authority import archive_barrier

            archive_barrier(self.database, conn, principal)
            document = self._sanitize_archive(conn, principal, document)
            archive_id, manifest = uid(), digest(document)
            conn.execute(
                "INSERT INTO memory_archives(tenant_id,owner_id,brain_id,id,manifest_hash,document) VALUES(%s,%s,%s,%s,%s,%s)",
                (*self._params(principal, brain_id), archive_id, manifest, Jsonb(document)),
            )
            return {"archive_id": archive_id, "manifest_sha256": manifest, "brain_id": brain["id"]}

    def _restore(self, conn, principal, brain, request):
        from .archive_views import restore_memories, restore_views
        from .recording_control import require_recording

        require_recording(brain)
        payload = request["payload"]
        if brain["scope_generation"] != payload["expected_scope_generation"]:
            raise DomainError("version_conflict", "Scope generation changed.", current_revision=brain["scope_generation"])
        if payload["mode"] == "new_brain" and brain["durable_sequence"]:
            raise DomainError("version_conflict", "new_brain restore requires an empty target brain.")
        archive = self._archive(conn, principal, payload["uploaded_archive_ref"])
        data = archive["document"]
        if archive["manifest_hash"] != payload["expected_manifest_sha256"] or digest(data) != archive["manifest_hash"]:
            raise DomainError("invalid_archive", "Archive manifest does not match.")
        self._validate_archive(data)
        params = self._params(principal, brain["id"])
        tombstones = [dict(row) for row in conn.execute(
            "SELECT t.object_kind,t.object_id,t.mode FROM memory_tombstones t JOIN memory_brains b ON "
            "t.tenant_id=b.tenant_id AND t.owner_id=b.owner_id AND t.brain_id=b.id "
            "WHERE t.tenant_id=%s AND t.owner_id=%s", (principal.tenant_id, principal.principal_id),
        )] + data["tombstones"]
        blocked_events = {t["object_id"] for t in tombstones if t["object_kind"] == "event"}
        blocked_memories = {t["object_id"] for t in tombstones if t["object_kind"] == "memory"}
        while True:
            descendants = {edge["output_event_id"] for edge in data.get("event_dependencies", [])
                           if edge["input_event_id"] in blocked_events}
            if descendants.issubset(blocked_events):
                break
            blocked_events.update(descendants)
        self._advance(conn, principal, brain, scope=True)
        for tombstone in tombstones:
            conn.execute(
                "INSERT INTO memory_tombstones(tenant_id,owner_id,brain_id,object_kind,object_id,mode) VALUES(%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT(tenant_id,owner_id,brain_id,object_kind,object_id) DO NOTHING",
                (*params, tombstone["object_kind"], tombstone["object_id"], tombstone["mode"]),
            )
        imported, quarantined = 0, 0
        excluded = len(set(data.get("excluded_deleted_event_ids", [])))
        for event in sorted(data["events"], key=lambda e: e["sequence"]):
            if event["event_id"] in blocked_events:
                excluded += 1
                continue
            existing = conn.execute(
                "SELECT content_hash FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s AND is_current",
                (*params, event["event_id"]),
            ).fetchone()
            if existing:
                if existing["content_hash"] != event["content_sha256"]:
                    quarantined += 1
                continue
            incoming = copy.deepcopy(event["observed"])
            incoming["producer_ref"] = "archive-import"
            incoming["source_event_key"] = event["event_id"]
            target = {"conversation_ref": event["scope"]["conversation_id"], "branch_ref": event["scope"]["branch_id"]}
            # recorded_at stays the time of this ingestion; the archive's own recording time is kept beside it.
            self._append_event(conn, principal, brain, target, incoming, event_id=event["event_id"], imported=True,
                               segmentation_rule_version=cognition._literal_rule_version(event),
                               restored_from_recorded_at=original_recording(event))
            if event["event_id"] in data.get("retired_event_ids", []):
                conn.execute("UPDATE memory_events SET retired=true WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND id=%s",
                             (*params, event["event_id"]))
            imported += 1
        if data.get("event_dependencies"):
            conn.cursor().executemany(
                "INSERT INTO memory_event_dependencies(tenant_id,owner_id,brain_id,input_event_id,output_event_id) "
                "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                [(*params, edge["input_event_id"], edge["output_event_id"])
                 for edge in data["event_dependencies"]],
            )
        available = self._events(conn, principal, brain, event_ids=[e["event_id"] for e in data["events"]], limit=5000)
        restored_versions, rejected_memories, event_mapping = restore_memories(
            conn, self, principal, brain, data, available, blocked_events, blocked_memories,
        )
        quarantined += rejected_memories
        restored_views = restore_views(conn, self, principal, brain, data, restored_versions, event_mapping, blocked_events)
        for working in data["working_states"] if data.get("archive_origin") == "local_export" else []:
            updated = self._rebind(working, principal, brain)
            for field in ("items", "open_loops"):
                kept = []
                for item in updated[field]:
                    try:
                        self._evidence(item["evidence_refs"], available)
                        kept.append(item)
                    except DomainError:
                        pass
                updated[field] = kept
            target = {"conversation_ref": updated["scope"]["conversation_id"], "branch_ref": updated["scope"]["branch_id"]}
            if all(target.values()):
                current = self._working(conn, principal, brain, target, available)
                if current["revision"] == 0:
                    updated.update(revision=1, through_sequence=brain["durable_sequence"], updated_at=now())
                    self._working_save(conn, principal, brain, target, updated)
        job = self._job(conn, principal, brain, "restore", {"archive_id": archive["id"]}, state="completed")
        job["details"] = [
            "Embeddings rebuild from retained assertions; access counters and execution leases are not restored.",
            "Restored cognitive views: " + json.dumps(restored_views, sort_keys=True),
            f"Quarantined memory versions requiring source rebuild or semantic reverification: {rejected_memories}.",
            "Uploaded working state and inferred organization require rebuilding from imported sources.",
        ]
        return {"job": job, "scope_generation": brain["scope_generation"], "imported_event_count": imported,
                "quarantined_event_count": quarantined, "excluded_deleted_count": excluded, "read_enabled": True}

    def work_once(self, principal, brain_id):
        from . import capture_jobs

        result = capture_jobs.work_once(self, principal, brain_id)
        if not result:
            from .read_cache import maintain

            with reading(), self.database.transaction(principal) as conn:
                conn.execute("SET LOCAL statement_timeout='1000'")
                conn.execute("SET LOCAL lock_timeout='100'")
                brain = self._brain(conn, principal, brain_id)
                maintain(conn, self._params(principal, brain["id"]))
                source_scripts.maintain(conn, self._params(principal, brain["id"]))
        return result

    def source_messages(self, principal, brain_id, references):
        from .note_sources import reference, resolve

        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            documents = resolve(self, conn, principal, brain, references)
            return {"dependency_generation": brain["dependency_generation"],
                    "recording_revision": brain["recording_revision"], "recording_paused": brain["recording_paused"], "items": [
                {"reference": reference(item["observed"]), "event_id": item["event_id"],
                 "actor_role": item["observed"]["actor_role"], "text": item["observed"]["content"].get("text") or ""}
                for item in documents]}

    def recall_windows(self, principal, brain_id, windows, query, *, conversation_id=None, branch_id=None):
        from .recall_windows import read, validate_request

        target = {'brain_ref': brain_id, 'conversation_ref': conversation_id, 'branch_ref': branch_id}
        validate_request(windows, query, target)
        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            return read(self, conn, principal, brain, windows, query, target)

    def decision_examples(self, principal, brain_id, *, workspace=None):
        """Reviewed tradeoffs for a new task in this project, without a search term or a new observation."""
        from .decision_criteria import examples

        if workspace is not None and (not isinstance(workspace, str) or not 1 <= len(workspace) <= 256
                                      or "\0" in workspace):
            raise DomainError("validation_failed", "Invalid workspace label.")
        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            page = {"examples": examples(self, conn, principal, brain, workspace)}
            if page["examples"] and not brain["recording_paused"]:
                from .experience_index import review_token

                page["prediction_window"] = dict(review_token(brain), through=brain["durable_sequence"])
            return page

    def timeline(self, principal, brain_id, *, roles=("user",), max_characters=8000, max_item_characters=1500,
                 limit=200, exclude_conversation=None, event_ids=None, conversation_id=None, before_sequence=None,
                 erasure=False, experiences=False, experience_context=False):
        """Original messages, newest first, within a character budget.

        Deleted, suppressed, retired and superseded records are excluded. ``complete`` is true only when every
        matching message is returned in full, so a host may treat the result as the whole history. ``event_ids``
        restricts the result to those messages, for example the sources of recalled memories, and
        ``conversation_id`` to one conversation. With ``erasure`` each item carries ``erased_with``: what deleting it
        alone would erase as well (``erasure.erased_with``), for a question asked before deleting it.
        """
        partner = None
        if type(experience_context) is not bool:
            raise DomainError("validation_failed", "experience_context must be a boolean.")
        if type(experiences) is not bool:
            raise DomainError("validation_failed", "experiences must be a boolean.")
        if type(erasure) is not bool:
            raise DomainError("validation_failed", "erasure must be a boolean.")
        if before_sequence is not None and (type(before_sequence) is not int or not 1 <= before_sequence <= 2**63 - 1):
            raise DomainError("validation_failed", "Timeline cursor must be a positive sequence.")
        roles = tuple(roles)
        if not roles or any(role not in TIMELINE_ROLES for role in roles):
            raise DomainError("validation_failed", "Timeline roles must be user, assistant, operator or tool.")
        for value, low, high in ((max_characters, 1, 200_000), (max_item_characters, 1, 20_000), (limit, 1, 1000)):
            if type(value) is not int or not low <= value <= high:
                raise DomainError("validation_failed", "Timeline limits are outside the supported range.")
        if exclude_conversation is not None and (not isinstance(exclude_conversation, str)
                                                 or not 1 <= len(exclude_conversation) <= 256):
            raise DomainError("validation_failed", "Excluded conversation must be an identifier.")
        if conversation_id is not None and (not isinstance(conversation_id, str)
                                            or not 1 <= len(conversation_id) <= 256):
            raise DomainError("validation_failed", "Conversation must be an identifier.")
        if event_ids is not None:
            event_ids = list(event_ids)
            if not 1 <= len(event_ids) <= 100 or any(
                    not isinstance(value, str) or not 1 <= len(value) <= 256 for value in event_ids):
                raise DomainError("validation_failed", "Timeline event IDs must be 1 to 100 identifiers.")
        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            rows = conn.execute(
                "SELECT conversation_id, producer_ref, document, ARRAY(SELECT d.input_event_id FROM memory_event_dependencies d "
                "WHERE d.tenant_id=memory_events.tenant_id AND d.owner_id=memory_events.owner_id "
                "AND d.brain_id=memory_events.brain_id AND d.output_event_id=memory_events.id ORDER BY d.input_event_id) "
                "AS source_event_ids, ARRAY(SELECT DISTINCT s.document->'observed'->>'workspace_ref' "
                "FROM memory_event_dependencies d JOIN memory_events s ON s.tenant_id=d.tenant_id "
                "AND s.owner_id=d.owner_id AND s.brain_id=d.brain_id AND s.id=d.input_event_id "
                "WHERE d.tenant_id=memory_events.tenant_id AND d.owner_id=memory_events.owner_id "
                "AND d.brain_id=memory_events.brain_id AND d.output_event_id=memory_events.id AND s.is_current "
                "AND NOT s.deleted AND NOT s.suppressed AND s.document->'observed'->>'workspace_ref' IS NOT NULL) "
                "AS source_workspaces FROM memory_events WHERE tenant_id=%s AND owner_id=%s "
                "AND brain_id=%s AND is_current AND NOT deleted AND NOT suppressed AND NOT retired "
                "AND document IS NOT NULL AND document->'observed'->>'event_kind'='message' "
                "AND document->'observed'->>'actor_role'=ANY(%s::text[]) "
                "AND (%s::text IS NULL OR conversation_id IS DISTINCT FROM %s) "
                "AND (%s::text[] IS NULL OR id=ANY(%s::text[])) AND (%s::text IS NULL OR conversation_id=%s) "
                "AND (%s::bigint IS NULL OR sequence<%s) ORDER BY sequence DESC LIMIT %s",
                (*self._params(principal, brain["id"]), list(roles), exclude_conversation, exclude_conversation,
                 event_ids, event_ids, conversation_id, conversation_id, before_sequence, before_sequence, limit + 1),
            ).fetchall()
            from .note_lineage import replaced_notes, superseded
            from .notes import NOTES_CONVERSATION

            # Read from the replaced records each time, never stored with the note or the message: one query each.
            params = self._params(principal, brain["id"])
            lineage = replaced_notes(conn, params, [row["document"]["event_id"] for row in rows[:limit]
                                                    if row["conversation_id"] == NOTES_CONVERSATION],
                                     max_characters=max_item_characters)
            overruled = superseded(conn, params, [
                row["document"]["event_id"] for row in rows[:limit] if row["conversation_id"] != NOTES_CONVERSATION
                and row["document"]["observed"]["actor_role"] == "user"])
            # Derive evidence only for the notes listing, never for arbitrary event lookups.
            statement_matches, histories = {}, {}
            if conversation_id == NOTES_CONVERSATION and event_ids is None and not erasure:
                from .note_pattern_sources import statement_sources

                # Evolution needs the whole history of active notes in a single snapshot.
                full_page = (before_sequence is None and len(rows) <= min(200, limit)
                             and {"assistant", "user"}.issubset(roles))
                statement_matches, histories = statement_sources(
                    self, conn, principal, brain, rows[:limit], lineage, full_page=full_page)
            reports, criteria = None, []
            # A short, complete session handoff can reuse the same snapshot as the original lines.
            handoff = (exclude_conversation is not None and roles == ("user",) and before_sequence is None
                       and conversation_id is None and len(rows) <= 100)
            if experiences and (event_ids or handoff) and not erasure and len(rows) <= limit:
                from . import experience_index

                expand = bool(experience_context and event_ids and "user" in roles and len(rows) < limit
                              and exclude_conversation is None and before_sequence is None and conversation_id is None)
                incomplete = [] if expand else None
                keys = {}
                reports = experience_index.groups_for_read(self, conn, principal, brain, rows, overruled,
                                                           incomplete=incomplete, criteria=keys)
                if expand:
                    partner = experience_index.history_for_read(
                        self, conn, principal, brain, incomplete, rows, limit - len(rows))
                if keys:
                    from . import decision_criteria

                    criteria, context = decision_criteria.read(
                        self, conn, principal, brain, keys, reports[0], rows,
                        limit - len(rows) if expand and not partner else 0)
                    partner = partner or context
            if erasure:
                from .erasure import erased_with

                reaches = erased_with(conn, params, [row["document"]["event_id"] for row in rows[:limit]])
        items, used, complete = [], 0, len(rows) <= limit
        for row in rows[:limit]:
            document = row["document"]
            text = document["observed"]["content"].get("text") or ""
            if not text.strip():
                continue
            if len(text) > max_item_characters:
                text, complete = text[:max_item_characters - 1] + "…", False
            if used + len(text) > max_characters:
                complete = False
                break
            used += len(text)
            items.append({"event_id": document["event_id"], "sequence": document["sequence"], "conversation_id": row["conversation_id"],
                          "actor_role": document["observed"]["actor_role"], "producer": row["producer_ref"],
                          "recorded_at": document["system_time"]["recorded_at"], "text": text,
                          "source_event_ids": row["source_event_ids"],
                          "pending_source_count": max(0, len(document["observed"].get("source_references", [])) - len(row["source_event_ids"]))})
            # Where it was said (``membrain.workspace``): a message's own project; a note's, read each time from the
            # messages it was written from, so nothing about it is stored with the note or outlives those messages.
            places = (sorted(row["source_workspaces"]) if row["conversation_id"] == NOTES_CONVERSATION
                      else [document["observed"]["workspace_ref"]] if document["observed"].get("workspace_ref") else [])
            if places:
                items[-1]["workspaces"] = places
            # A note's replaced notes, newest first; a user message's current note that overruled it.
            if document["event_id"] in lineage:
                items[-1]["replaced"] = lineage[document["event_id"]]
            if document["event_id"] in overruled:
                items[-1]["superseded_by"] = overruled[document["event_id"]]
            if erasure:
                items[-1]["erased_with"] = reaches.get(document["event_id"], [])
        if histories and complete:
            for item in items:
                if history := histories.get(item["event_id"]):
                    item["choice_evolution"] = history
        if statement_matches:
            # Character limits can trim the page after the evidence query. Never cite a missing note.
            returned = {item["event_id"] for item in items}
            for item in items:
                evidence = statement_matches.get(item["event_id"])
                if evidence and all(ref["note_id"] in returned for ref in evidence):
                    item["statement_sources"] = evidence
        result = {"items": items, "complete": complete, "characters": used,
                  "next_before_sequence": items[-1]["sequence"] if items and not complete else None}
        if reports and complete:
            result.update(experience_index.describe(reports, self.embedding_provider))
            if criteria:
                result["decision_criteria"] = criteria
            if partner:
                originals = partner["originals"] if "originals" in partner else [partner["original"]]
                sizes = [len(item["text"]) for item in originals]
                if max(sizes) <= max_item_characters and sum(sizes) <= max_characters - used:
                    result["experience_context"] = partner
                    result["characters"] += sum(sizes)
        if erasure:
            result["erasure_snapshot"] = {"expected_scope_generation": brain["scope_generation"],
                                          "expected_durable_sequence": brain["durable_sequence"]}
        return result

    def following(self, principal, brain_id, event_ids):
        if not 1 <= len(event_ids) <= 12 or any(not isinstance(value, str) or not 1 <= len(value) <= 256
                                              for value in event_ids):
            raise DomainError("validation_failed", "Choose 1 to 12 source messages.")
        with reading(), self.database.transaction(principal) as conn:
            self._brain(conn, principal, brain_id)
            rows = conn.execute(
                "SELECT origin.id AS source_event_id, reply.document, reply.conversation_id FROM memory_events origin "
                "CROSS JOIN LATERAL (SELECT document,conversation_id FROM memory_events next "
                "WHERE next.tenant_id=origin.tenant_id AND next.owner_id=origin.owner_id AND next.brain_id=origin.brain_id "
                "AND next.conversation_id IS NOT DISTINCT FROM origin.conversation_id "
                "AND next.branch_id IS NOT DISTINCT FROM origin.branch_id AND next.sequence>origin.sequence "
                "AND next.is_current AND NOT next.deleted AND NOT next.suppressed AND NOT next.retired "
                "AND next.document IS NOT NULL AND next.document->'observed'->>'event_kind'='message' "
                "AND next.document->'observed'->>'actor_role' IN ('user','assistant') ORDER BY next.sequence LIMIT 1) reply "
                "WHERE origin.tenant_id=%s AND origin.owner_id=%s AND origin.brain_id=%s AND origin.id=ANY(%s::text[]) "
                "AND origin.is_current AND NOT origin.deleted AND NOT origin.suppressed AND NOT origin.retired "
                "AND origin.document IS NOT NULL", (*self._params(principal, brain_id), event_ids)).fetchall()
        return {"items": [{"source_event_id": row["source_event_id"], "event_id": row["document"]["event_id"],
                           "conversation_id": row["conversation_id"],
                           "actor_role": row["document"]["observed"]["actor_role"],
                           "text": (row["document"]["observed"]["content"].get("text") or "")[:20000],
                           "recorded_at": row["document"]["system_time"]["recorded_at"]} for row in rows]}

    def memory_status(self, principal, brain_id):
        from .notes import NOTES_CONVERSATION

        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            # Learning jobs an older runtime left (orient, consolidate) are never run again and are not counted.
            jobs = conn.execute(
                "SELECT count(*) FILTER (WHERE state IN ('queued','running','failed')) AS pending_jobs, "
                "count(*) FILTER (WHERE state='failed') AS failed_jobs, "
                "count(*) FILTER (WHERE kind='embed' AND state IN ('queued','running','failed')) AS embedding_pending "
                "FROM memory_jobs WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                "AND kind NOT IN ('orient','consolidate')",
                self._params(principal, brain_id)).fetchone()
            messages = conn.execute(
                "SELECT count(*) AS recorded_messages, max(sequence) AS last_sequence "
                "FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND is_current "
                "AND NOT deleted AND NOT suppressed AND NOT retired AND document IS NOT NULL "
                "AND conversation_id IS DISTINCT FROM %s AND producer_ref <> 'membrain-memory-page' "
                "AND document #>> '{observed,event_kind}'='message' "
                "AND document #>> '{observed,actor_role}' IN ('user','assistant')",
                (*self._params(principal, brain_id), NOTES_CONVERSATION)).fetchone()
            latest = conn.execute(
                "SELECT producer_ref, document #>> '{system_time,recorded_at}' AS recorded_at "
                "FROM memory_events WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND sequence=%s",
                (*self._params(principal, brain_id), messages["last_sequence"])).fetchone()
            return {"brain_id": brain_id, "durable_sequence": brain["durable_sequence"],
                    "indexed_sequence": brain["indexed_sequence"],
                    "index_lag": max(0, brain["durable_sequence"] - brain["indexed_sequence"]), **jobs,
                    "recorded_messages": messages["recorded_messages"],
                    "last_message_at": latest["recorded_at"] if latest else None,
                    "last_message_producer": latest["producer_ref"] if latest else None}

    def dashboard(self, principal, brain_id):
        from .dynamics import DEFAULT_POLICY

        with reading(), self.database.transaction(principal) as conn:
            brain = self._brain(conn, principal, brain_id)
            params = self._params(principal, brain_id)
            events = list(reversed(self._events(conn, principal, brain, limit=100, descending=True)))
            memories = [self._rebind(row["document"], principal, brain) for row in conn.execute(
                "SELECT document FROM memory_assertions WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                "AND is_current AND NOT invalidated AND NOT deleted AND NOT suppressed AND document IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 100", params,
            )]
            jobs = [dict(row) for row in conn.execute(
                "SELECT id,kind,state,attempts,last_error FROM memory_jobs WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                "ORDER BY created_at DESC LIMIT 100", params,
            )]
            pending = conn.execute(
                "SELECT count(*) AS count FROM memory_jobs WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
                "AND state IN ('queued','running','failed') AND kind NOT IN ('orient','consolidate')", params,
            ).fetchone()["count"]
            return {"brain": self._public_brain(brain), "events": events[-100:], "memories": memories, "jobs": jobs,
                    "status": {"pending_jobs": pending,
                               "index_lag": brain["durable_sequence"] - brain["indexed_sequence"],
                               "extraction": "deterministic_source_capture",
                               "candidate_index": "hybrid-semantic-and-lexical" if self.embedding_provider else "lexical-and-structural-cues",
                               "access_policy": DEFAULT_POLICY.version}}
