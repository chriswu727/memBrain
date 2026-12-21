"""Transient comparisons for the current decision. Never run a probe or train on its result."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Metric = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-1e100, le=1e100)]


class Environment(BaseModel):
    """One relevant, comparable reading in the same units across settings, e.g. ambient temperature."""
    model_config = ConfigDict(extra="forbid", strict=True)
    current: Metric
    previous: Annotated[list[Metric], Field(min_length=1, max_length=12,
                                            description="Readings from the cited historical setting.")]
    tolerance: Annotated[Metric, Field(ge=0, description="Largest applicable absolute difference.")]

    def matches(self, reading):
        gap = Decimal(str(self.current)) - Decimal(str(reading))
        return abs(gap) <= Decimal(str(self.tolerance))


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    trial: Annotated[int, Field(ge=1, le=2**31 - 1, description="Distinct local trial number.")]
    baseline: Metric
    option: Metric
    condition: Annotated[Metric | None, Field(description="Trial reading for the supplied environment.")] = None


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    on_target: Annotated[bool, Field(description="Both options measured directly under the target conditions, "
                                                "not on a proxy or smaller pilot.")] = False
    goal: Literal["minimize", "maximize"]
    margin: Annotated[Metric, Field(ge=0, description="Minimum meaningful absolute difference, in metric units.")]
    pairs: Annotated[list[Pair], Field(min_length=1, max_length=6,
                                      description="Independent current comparisons, same metric and conditions.")]


class DecisionCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ref: Annotated[str, Field(pattern="^[0-9a-f]{24}$")]
    fit: Literal["match", "changed", "unknown"]
    stakes: Literal["routine", "consequential"]
    recording_capture: Annotated[str | None, Field(max_length=160)] = None
    environment: Environment | None = None
    observation: Observation | None = None


def evaluate(history, check: DecisionCheck):
    """Distinguish evidence for a current option from confidence in the original lesson."""
    impact = check.stakes == "consequential"
    result = {"history_confidence": history["confidence"], "fit": check.fit}
    # An observed difference can challenge a claimed match, never establish one.
    env = check.environment
    if env and not all(env.matches(reading) for reading in env.previous):
        result.update(fit="changed", environment_shift=True)
    if (not impact and history.get("unreliable_trials")
            and not (check.observation and check.observation.on_target)):
        if result["fit"] == "match" and history["basis"] == "observed_recovery" and not check.observation:
            return dict(result, action="use_history", reason="observed_recovery", direction=history["direction"],
                        guidance="Use the later actual results as a tie-breaker. Previous pilot predictions failed.")
        return dict(result, action="reassess", reason="unreliable_trials",
                    guidance="Previous pilots repeatedly failed. Check the target directly or ask. "
                             "Do not repeat the same pilot.")
    if observation := check.observation:
        if env:
            if any(p.condition is None or not env.matches(p.condition) for p in observation.pairs):
                return dict(result, action="reassess", reason="unrepresentative_comparison",
                            guidance="The trials lack comparable conditions. Do not extrapolate from them.")
        elif any(p.condition is not None for p in observation.pairs):
            return dict(result, action="reassess", reason="missing_environment",
                        guidance="Supply the current and historical readings and tolerance for comparison.")
        # One contrary reading blocks reuse. Avoid averaging away a disagreement
        # or treating a small, inconclusive difference as a win.
        if len({p.trial for p in observation.pairs}) != len(observation.pairs):
            return dict(result, action="reassess", reason="duplicate_trial",
                        guidance="Do not count the same trial twice. Use current constraints.")
        # Compare decimal measurements at the stated threshold without a
        # binary rounding error turning an exact tie into a win.
        margin = Decimal(str(observation.margin))
        deltas = [Decimal(str(p.option)) - Decimal(str(p.baseline)) for p in observation.pairs]
        if observation.goal == "minimize":
            deltas = [-delta for delta in deltas]
        signs = ["benefit" if n > margin else "cost" if n < -margin else "unclear"
                 for n in deltas]
        earlier = history.get("direction")
        changed = any(s != earlier and s != "unclear" for s in signs) if earlier else False
        if changed:
            result["contradicts_history"] = True
        if len(signs) < 2 or "unclear" in signs or len(set(signs)) != 1:
            return dict(result, action="reassess", reason="inconclusive_comparison",
                        guidance="Hold the earlier advice. Check the differing conditions or ask what matters.")
        if not impact:
            return dict(result, action="use_current", direction=signs[0],
                        reason="contrary_measurements" if changed else "consistent_measurements",
                        guidance="Use only for this comparison if representative. Keep the history unchanged.")
    if impact:
        return dict(result, action="reassess", reason="consequential",
                    guidance="Confirm current constraints and obtain appropriate review before relying on a trial.")
    if history["confidence"] == "supported" and result["fit"] == "match":
        return dict(result, action="use_history", direction=history["direction"], reason="consistent_conditions",
                    guidance="Use as a tie-breaker only. Current instructions take priority.")
    reason = result["fit"] if result["fit"] != "match" else history["basis"]
    return dict(result, action="verify", reason=reason,
                guidance="Use two independent, representative comparisons if safe and authorized. "
                         "Otherwise set history aside and decide from current evidence.")
