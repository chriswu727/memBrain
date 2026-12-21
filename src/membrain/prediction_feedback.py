"""Pending predictions live on one MCP connection. Reviewed outcomes are their only durable home."""
import secrets
from threading import Lock

from .helpers import digest


class Predictions:
    def __init__(self):
        self._lock = Lock()
        self._pending = {}

    def issue(self, target, window, root, setting, verdict, *, on_target=False):
        token = secrets.token_hex(12)
        via = "use_target" if on_target else verdict["action"]
        metadata = dict(direction=verdict["direction"], via=via, through=window["through"])
        binding = digest([target, root, setting, window["scope_generation"], window["recording_revision"]])
        with self._lock:
            if len(self._pending) >= 32:
                del self._pending[next(iter(self._pending))]
            self._pending[token] = (binding, metadata)
        return token

    def take(self, target, token, proposal):
        if not isinstance(token, str):
            return None
        with self._lock:
            pending = self._pending.pop(token, None)
        if not pending or not proposal or "outcome" not in proposal:
            return None
        binding, metadata = pending
        claim = proposal["outcome"]
        setting = claim.get("condition", {}).get("same_as")
        expected = digest([target, claim.get("compare_to"), setting,
                           proposal["scope_generation"], proposal["recording_revision"]])
        if expected == binding and metadata["through"] < claim["choice"]:
            return metadata


def feedback(reports, choices, items, check, summary):
    """Score once per actual choice. Only later, independent measurements can restore reliance."""
    from .choice_outcomes import _independent

    # Only the first result for a choice can settle a prediction. Later reports
    # still participate in the conflict and recovery rules, never add another hit.
    first = {}
    for report in reports:
        first.setdefault(report["choice"], report)
    scored = [r for r in first.values() if "prediction" in r]
    if not scored:
        return summary

    def missed(r):
        return r["prediction"]["direction"] != r["stance"]

    misses = [r for r in scored if missed(r)]
    check["feedback"] = dict(hits=len(scored) - len(misses), misses=len(misses))
    if not misses:
        return summary
    if check["basis"] in ("overlap", "unscoped_counterexample", "insufficient_trials"):
        return summary
    # History can look unchanged even when a pilot was misleading. Separate
    # repeated forecast errors from a single surprising observation.
    latest = reports[-1]["stance"]
    contrary = max((r["sequence"] for r in reports if r["stance"] != latest), default=0)
    after = max(misses[-1]["sequence"], contrary)
    confirmed = [r for r in scored if r["prediction"]["through"] >= after and not missed(r)]
    unreliable = []
    for r in reversed(scored):
        if r["prediction"]["via"] != "use_current":
            continue
        if not missed(r) or r["choice"] <= contrary:
            break
        unreliable.append(r)

    def separate(rows):
        return any(a["sequence"] <= b["prediction"]["through"]
                   and _independent((choices[a["choice"]], choices[b["choice"]]), items)
                   for a in rows for b in rows if a is not b)

    if separate(unreliable):
        check["unreliable_trials"] = True
        # A bad proxy is not evidence for its inverse. Only independently
        # observed outcomes following the surprise can restore a direction.
        restart = max(contrary, misses[0]["sequence"],
                      max((r["sequence"] for r in misses if r["prediction"]["via"] != "use_current"), default=0))
        actuals = [r for r in scored if r["prediction"]["through"] >= restart and r["stance"] == latest]
        if check.get("direction") == latest and separate(actuals):
            check.update(confidence="supported", basis="observed_recovery")
            return f"independent actual results support a {latest}. Earlier pilots repeatedly failed"
    elif check.get("direction") == latest and separate(confirmed):
        check.update(confidence="supported", basis="recalibrated")
        return f"later independent results confirmed a {latest} after a missed prediction. Keep earlier exceptions"
    check["confidence"] = "limited"
    check.pop("direction", None)
    check["basis"] = "prediction_error"
    if check.get("unreliable_trials"):
        return "repeated pilot predictions failed. Check the target directly or ask before deciding"
    return "a prediction failed. Check for changed conditions before relying on this history"
