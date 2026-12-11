"""Independent source agreement and age of telemetry."""
from __future__ import annotations

from math import exp

from mira.config import Profile
from mira.models import Evidence, RobotState, Violation


def gaussian_similarity(a: float, b: float, sigma: float) -> float:
    if sigma <= 0:
        raise ValueError("sigma must be positive")
    return exp(-((a - b) ** 2) / (2 * sigma ** 2))


def categorical_similarity(a: object, b: object, contradiction: float) -> float:
    return 1.0 if a == b else contradiction


def evaluate_freshness(profile: Profile, state: RobotState) -> tuple[list[Evidence], list[Violation]]:
    evidence: list[Evidence] = []
    violations: list[Violation] = []
    for component, config in profile["components"].items():
        updated = state.timestamps.get(component)
        age = (max(0.0, state.time - updated) if updated is not None
               else max(config["timeout"], config.get("hard_timeout", 0)) + 1.0)
        score = exp(-age / config["freshness_tau"])
        detail = f"{component} telemetry age={age:.1f}s; tau={config['freshness_tau']:.1f}s"
        evidence.append(Evidence(component, "freshness", score, detail))
        if age > config["timeout"]:
            violations.append(Violation(f"{component}_stale", "stale_telemetry", (component,), score, detail,
                                        {"age_seconds": age, "timeout_seconds": config["timeout"]}))
    return evidence, violations


def evaluate_consistency(profile: Profile, state: RobotState, prior_trust: dict[str, float]) -> tuple[list[Evidence], list[Violation]]:
    if state.process_phase != profile["process_rules"]["confirmation_phase"]:
        return [], []
    contradiction = profile["process_rules"]["categorical_contradiction_similarity"]
    # Each station is a separate physical proposition. Three independent sources
    # vote on whether the part is at that station.
    observations: dict[str, list[tuple[str, bool]]] = {}
    for sensor, sensor_config in profile["sensors"].items():
        station = sensor_config["station"]
        observations[sensor] = [
            ("controller", state.controller_destination == station),
            ("camera", state.camera_destination == station),
            (sensor, state.sensors[sensor]),
        ]
    scores: dict[str, list[float]] = {}
    violations: list[Violation] = []
    for sensor, sources in observations.items():
        values = {name: value for name, value in sources}
        for name, observed in sources:
            comparisons = [(prior_trust[other], categorical_similarity(observed, value, contradiction))
                           for other, value in sources if other != name]
            weight = sum(w for w, _ in comparisons)
            scores.setdefault(name, []).append(sum(w * s for w, s in comparisons) / weight if weight else 1.0)
        if len(set(values.values())) > 1:
            dissent = tuple(name for name, observed in sources if sum(v == observed for v in values.values()) == 1)
            violations.append(Violation(f"{sensor}_disagreement", "source_disagreement", dissent,
                                        contradiction, f"{sensor}: controller={values['controller']}, camera={values['camera']}, sensor={values[sensor]}",
                                        {"station": profile["sensors"][sensor]["station"], "observations": values}))
    evidence = [Evidence(component, "consistency", sum(values) / len(values),
                         f"weighted source agreement across {len(values)} station proposition(s)")
                for component, values in scores.items()]
    return evidence, violations
