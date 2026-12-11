"""A two-state Bayesian health filter with asymmetric temporal smoothing.

T is P(component healthy | observations). A Markov prediction allows failure and
repair between samples. Each normalized evidence score contributes a calibrated
log likelihood ratio: strength * (score - neutral). Conditional independence is
assumed between categories; multiple rules for one component use their worst
score so a safe angle cannot conceal an unsafe velocity. The Bayesian posterior
is smoothed faster downward than upward, representing persistent health history.
The evidence interface is separate so another fusion method can replace this.
"""
from __future__ import annotations

from collections import defaultdict
from math import exp, log

from mira.config import Profile
from mira.models import Evidence


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1 / (1 + exp(-value))
    e = exp(value)
    return e / (1 + e)


class TrustEstimator:
    def __init__(self, profile: Profile):
        self.settings = profile["trust"]
        self.values = {name: self.settings["initial"] for name in profile["components"]}

    def update(self, evidence: list[Evidence]) -> dict[str, float]:
        grouped: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for item in evidence:
            grouped[item.component][item.category].append(max(0.0, min(1.0, item.score)))
        updated: dict[str, float] = {}
        for component, previous in self.values.items():
            predicted = previous * (1 - self.settings["failure_transition"]) + (1 - previous) * self.settings["repair_transition"]
            predicted = max(1e-9, min(1 - 1e-9, predicted))
            log_odds = log(predicted / (1 - predicted))
            for category, scores in grouped.get(component, {}).items():
                strength = self.settings["evidence_strength"][category]
                combined = min(scores) if category == "rule" else sum(scores) / len(scores)
                log_odds += strength * (combined - self.settings["neutral_score"])
            posterior = _sigmoid(log_odds)
            rate = self.settings["degradation_rate"] if posterior < previous else self.settings["recovery_rate"]
            updated[component] = max(0.0, min(1.0, previous + rate * (posterior - previous)))
        self.values = updated
        return dict(updated)
