"""First-pass trust monitor, kept independent from the simulator."""
from __future__ import annotations

from dataclasses import dataclass
from math import exp, log, prod
from typing import Any

from demo.simulator import Snapshot


@dataclass(frozen=True)
class Finding:
    id: str
    kind: str
    components: tuple[str, ...]
    detail: str
    evidence: dict[str, Any]
    hard: bool = False


@dataclass(frozen=True)
class Assessment:
    snapshot: Snapshot
    trust: dict[str, float]
    capabilities: dict[str, float]
    mode: str
    system_trust: float
    findings: tuple[Finding, ...]
    likely_source: tuple[str, ...]
    response: str
    new_events: tuple[dict[str, Any], ...]


def gaussian_similarity(a: float, b: float, sigma: float) -> float:
    if sigma <= 0:
        raise ValueError("sigma must be positive")
    return exp(-((a - b) ** 2) / (2 * sigma ** 2))


def mode_for(profile: dict, score: float) -> str:
    thresholds = profile["modes"]
    if score >= thresholds["normal"]:
        return "NORMAL"
    if score >= thresholds["degraded"]:
        return "DEGRADED"
    if score >= thresholds["restricted"]:
        return "RESTRICTED"
    return "DISABLED"


class Monitor:
    def __init__(self, profile: dict):
        self.profile = profile
        self.trust = {name: profile["trust"]["initial"] for name in profile["sources"]}
        self.previous_mode = "NORMAL"
        self.previous_phase: str | None = None
        self.active_finding_ids: set[str] = set()

    def assess(self, state: Snapshot) -> Assessment:
        before = dict(self.trust)
        evidence: dict[str, dict[str, list[float]]] = {
            name: {"rule": [], "agreement": [], "freshness": []} for name in before
        }
        findings: list[Finding] = []
        settings = self.profile["trust"]

        def add(component: str, category: str, score: float) -> None:
            evidence[component][category].append(max(0.0, min(1.0, score)))

        def rule(component: str, name: str, observed: float, excess: float, detail: str) -> None:
            score = exp(-settings["rule_decay"] * excess)
            add(component, "rule", score)
            if excess > 0:
                findings.append(Finding(name, "rule_violation", (component,), detail,
                                        {"observed": observed, "normalized_excess": excess, "score": score}))

        for name, config in self.profile["joints"].items():
            angle, velocity = state.joints[name]
            low, high = config["angle"]
            angle_excess = max(low - angle, 0, angle - high) / max(abs(low), abs(high), 1)
            speed_excess = max(abs(velocity) - config["velocity"], 0) / config["velocity"]
            rule(name, f"{name}_angle", angle, angle_excess, f"{name} angle {angle:.1f} outside [{low}, {high}]")
            rule(name, f"{name}_velocity", velocity, speed_excess,
                 f"{name} velocity {velocity:.1f} exceeds ±{config['velocity']}")
        conveyor_excess = max(abs(state.conveyor_speed) - self.profile["conveyor_max_speed"], 0) / self.profile["conveyor_max_speed"]
        rule("conveyor", "conveyor_speed", state.conveyor_speed, conveyor_excess, "Conveyor overspeed")

        phases = self.profile["process"]["phases"]
        if state.phase not in phases:
            add("controller", "rule", settings["contradiction_similarity"])
            findings.append(Finding("unknown_phase", "process_violation", ("controller",),
                                    f"Unknown process phase {state.phase}", {"phase": state.phase}))
        else:
            if self.previous_phase in phases:
                next_phase = phases[(phases.index(self.previous_phase) + 1) % len(phases)]
                if state.phase not in {self.previous_phase, next_phase}:
                    add("controller", "rule", settings["contradiction_similarity"])
                    findings.append(Finding("phase_jump", "process_violation", ("controller",),
                                            f"Process jumped from {self.previous_phase} to {state.phase}",
                                            {"previous": self.previous_phase, "current": state.phase}))
            if state.updated_at.get("controller") == state.time:
                expected = self.profile["process"]["commands"][phases.index(state.phase)]
                score = 1.0 if state.controller_command == expected else settings["contradiction_similarity"]
                add("controller", "rule", score)
                if score < 1:
                    findings.append(Finding("wrong_command", "process_violation", ("controller",),
                                            f"Command {state.controller_command} during {state.phase}; expected {expected}",
                                            {"observed": state.controller_command, "expected": expected}))

        for name, config in self.profile["sources"].items():
            timestamp = state.updated_at.get(name)
            age = max(0.0, state.time - timestamp) if timestamp is not None else config.get("hard_timeout", config["timeout"]) + 1
            add(name, "freshness", exp(-age / config["tau"]))
            if age > config["timeout"]:
                findings.append(Finding(f"{name}_stale", "stale_telemetry", (name,),
                                        f"{name} update is {age:.1f}s old", {"age": age, "timeout": config["timeout"]}))

        if state.phase == self.profile["process"]["confirmation_phase"]:
            agreement: dict[str, list[float]] = {}
            for sensor, station in self.profile["sensors"].items():
                sources = {
                    "controller": state.controller_destination == station,
                    "camera": state.camera_destination == station,
                    sensor: state.sensors[sensor],
                }
                for name, value in sources.items():
                    comparisons = [(before[other], 1.0 if value == other_value else settings["contradiction_similarity"])
                                   for other, other_value in sources.items() if other != name]
                    agreement.setdefault(name, []).append(
                        sum(weight * similarity for weight, similarity in comparisons) / sum(weight for weight, _ in comparisons))
                if len(set(sources.values())) > 1:
                    dissent = tuple(name for name, value in sources.items()
                                    if sum(other_value == value for other_value in sources.values()) == 1)
                    findings.append(Finding(f"{sensor}_disagreement", "source_disagreement", dissent,
                                            f"{station}: controller={sources['controller']}, camera={sources['camera']}, {sensor}={sources[sensor]}",
                                            {"station": station, "observations": sources}))
            for name, scores in agreement.items():
                add(name, "agreement", sum(scores) / len(scores))

        hard_failed: set[str] = set()
        stop_all = state.emergency_stop
        if stop_all:
            findings.append(Finding("emergency_stop", "hard_safety", tuple(before), "Emergency stop active",
                                    {"emergency_stop": True}, True))
        for name, config in self.profile["joints"].items():
            angle = state.joints[name][0]
            low, high = config["physical_angle"]
            if not low <= angle <= high:
                hard_failed.add(name)
                findings.append(Finding(f"{name}_physical_limit", "hard_safety", (name,),
                                        f"{name} angle exceeds physical range", {"angle": angle}, True))
            commanded = state.command_velocities.get(name, 0)
            if abs(commanded) > config["command_velocity"]:
                hard_failed.update({"controller", name})
                findings.append(Finding(f"{name}_impossible_command", "hard_safety", ("controller", name),
                                        f"{name} command exceeds physical velocity", {"command": commanded}, True))
        for name, config in self.profile["sources"].items():
            if "hard_timeout" in config:
                timestamp = state.updated_at.get(name)
                age = state.time - timestamp if timestamp is not None else config["hard_timeout"] + 1
                if age > config["hard_timeout"]:
                    hard_failed.add(name)
                    findings.append(Finding(f"{name}_hard_timeout", "hard_safety", (name,),
                                            f"{name} missing for {age:.1f}s", {"age": age}, True))

        # Markov health prediction followed by a calibrated log likelihood update.
        updated: dict[str, float] = {}
        for name, old in before.items():
            predicted = old * (1 - settings["failure_chance"]) + (1 - old) * settings["repair_chance"]
            predicted = min(1 - 1e-9, max(1e-9, predicted))
            log_odds = log(predicted / (1 - predicted))
            for category, scores in evidence[name].items():
                if scores:
                    combined = min(scores) if category == "rule" else sum(scores) / len(scores)
                    log_odds += settings["weights"][category] * (combined - settings["neutral_evidence"])
            posterior = 1 / (1 + exp(-log_odds))
            rate = settings["fall_rate"] if posterior < old else settings["rise_rate"]
            updated[name] = old + rate * (posterior - old)
        self.trust = updated

        effective = {name: (0.0 if name in hard_failed or stop_all else value) for name, value in updated.items()}
        capabilities: dict[str, float] = {}
        for name, spec in self.profile["capabilities"].items():
            series = prod(effective[part] for part in spec["requires"])
            parallel = prod(1 - prod(1 - effective[part] for part in group) for group in spec.get("either", []))
            capabilities[name] = series * parallel

        critical = [capabilities[name] for name, spec in self.profile["capabilities"].items() if spec.get("critical")]
        critical_mode = mode_for(self.profile, min(critical) if critical else min(capabilities.values()))
        optional = [capabilities[name] for name, spec in self.profile["capabilities"].items() if not spec.get("critical")]
        optional_mode = mode_for(self.profile, min(optional)) if optional else "NORMAL"
        severity = {"NORMAL": 0, "DEGRADED": 1, "RESTRICTED": 2, "DISABLED": 3}
        mode = critical_mode
        if mode != "DISABLED" and severity[optional_mode] > severity[mode]:
            mode = "RESTRICTED" if optional_mode == "DISABLED" else optional_mode
        system_trust = min(capabilities.values())
        suspicious = {part for finding in findings for part in finding.components}
        suspicious.update(name for name, value in updated.items() if value < self.profile["modes"]["normal"])
        likely = tuple(sorted(suspicious, key=lambda name: (updated[name], name)))
        limited = [name for name, value in capabilities.items() if value < self.profile["modes"]["normal"]]
        if any(finding.hard for finding in findings):
            response = "Stop affected work and inspect the hard safety condition."
        elif limited:
            response = f"Limit {', '.join(limited)} until evidence recovers."
        else:
            response = "Continue monitoring."

        current_ids = {finding.id for finding in findings}
        events: list[dict[str, Any]] = []
        for finding in findings:
            if finding.id not in self.active_finding_ids:
                affected = [name for name, spec in self.profile["capabilities"].items()
                            if set(finding.components) & (set(spec["requires"]) |
                                                          {item for group in spec.get("either", []) for item in group})]
                events.append(self._event(state, finding.kind, finding.components,
                                          {"finding_id": finding.id, "detail": finding.detail, **finding.evidence},
                                          before, updated, affected, mode, response))
        for old_id in self.active_finding_ids - current_ids:
            events.append(self._event(state, "resolved", (), {"finding_id": old_id}, before, updated, [], mode, response))
        if mode != self.previous_mode and not (current_ids - self.active_finding_ids):
            events.append(self._event(state, "mode_transition", (), {"cause": "trust_or_recovery"},
                                      before, updated, list(capabilities), mode, response))
        self.active_finding_ids = current_ids
        self.previous_mode = mode
        self.previous_phase = state.phase
        return Assessment(state, updated, capabilities, mode, system_trust, tuple(findings), likely, response, tuple(events))

    def _event(self, state: Snapshot, kind: str, components: tuple[str, ...], evidence: dict[str, Any],
               before: dict[str, float], after: dict[str, float], affected: list[str], mode: str,
               response: str) -> dict[str, Any]:
        return {
            "simulation_time": state.time,
            "violation_type": kind,
            "affected_components": list(components),
            "evidence": evidence,
            "trust_before": {name: before[name] for name in components} if components else before,
            "trust_after": {name: after[name] for name in components} if components else after,
            "affected_capabilities": affected,
            "mode_before": self.previous_mode,
            "mode_after": mode,
            "recommended_response": response,
        }
