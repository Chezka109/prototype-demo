"""Evaluate profile-defined continuous operating envelopes."""
from __future__ import annotations

from math import exp

from mira.config import Profile
from mira.models import Evidence, RobotState, Violation


def evaluate_rules(profile: Profile, state: RobotState) -> tuple[list[Evidence], list[Violation]]:
    evidence: list[Evidence] = []
    violations: list[Violation] = []
    for rule in profile["rules"]:
        value = state.value(rule["component"], rule["field"])
        if rule["kind"] == "range":
            distance = max(rule["min"] - value, 0, value - rule["max"])
            scale = max(abs(rule["min"]), abs(rule["max"]), 1)
            allowed = f"[{rule['min']}, {rule['max']}]"
        else:
            distance = max(0, abs(value) - rule["max"])
            scale = rule["max"]
            allowed = f"±{rule['max']}"
        normalized = distance / scale
        score = exp(-rule["lambda"] * normalized)
        detail = f"{rule['component']}.{rule['field']}={value:.2f}; allowed {allowed}; normalized excess={normalized:.3f}"
        evidence.append(Evidence(rule["component"], "rule", score, detail))
        if distance > 0:
            violations.append(Violation(rule["id"], "rule_violation", (rule["component"],), score, detail,
                                        {"observed": value, "allowed": allowed, "normalized_excess": normalized}))
    return evidence, violations


def evaluate_process_rules(profile: Profile, state: RobotState, previous_phase: str | None) -> tuple[list[Evidence], list[Violation]]:
    config = profile["process_rules"]
    owner = config["phase_owner"]
    phases = config["phase_order"]
    contradiction = config["categorical_contradiction_similarity"]
    evidence: list[Evidence] = []
    violations: list[Violation] = []
    if state.process_phase not in phases:
        detail = f"Unknown process phase {state.process_phase}"
        evidence.append(Evidence(owner, "rule", contradiction, detail))
        violations.append(Violation("unknown_process_phase", "process_violation", (owner,), contradiction, detail,
                                    {"phase": state.process_phase}))
        return evidence, violations
    if previous_phase is not None:
        expected_next = phases[(phases.index(previous_phase) + 1) % len(phases)] if previous_phase in phases else None
        if state.process_phase not in {previous_phase, expected_next}:
            detail = f"Process jumped from {previous_phase} to {state.process_phase}; expected {expected_next}"
            evidence.append(Evidence(owner, "rule", contradiction, detail))
            violations.append(Violation("process_phase_transition", "process_violation", (owner,), contradiction,
                                        detail, {"previous_phase": previous_phase, "current_phase": state.process_phase}))
    # Do not treat an old controller command as fresh process evidence. Its age
    # is already represented by the freshness model.
    if state.timestamps.get(owner) == state.time:
        expected_command = config["command_by_phase"][state.process_phase]
        score = 1.0 if state.controller_command == expected_command else contradiction
        detail = f"{state.process_phase} command={state.controller_command}; expected {expected_command}"
        evidence.append(Evidence(owner, "rule", score, detail))
        if score < 1:
            violations.append(Violation("process_command", "process_violation", (owner,), score, detail,
                                        {"observed": state.controller_command, "expected": expected_command}))
    if state.process_phase not in config["conveyor_moving_phases"]:
        speed = abs(state.conveyor_speed)
        tolerance = config["conveyor_stopped_tolerance"]
        excess = max(0.0, speed - tolerance) / max(profile["conveyor"]["max_speed"], 1e-9)
        score = exp(-config["conveyor_stop_lambda"] * excess)
        detail = f"conveyor speed={state.conveyor_speed:.2f} in {state.process_phase}; stop tolerance={tolerance:.2f}"
        evidence.append(Evidence("conveyor", "rule", score, detail))
        if excess > 0:
            violations.append(Violation("unexpected_conveyor_motion", "process_violation", ("conveyor",), score,
                                        detail, {"speed": state.conveyor_speed, "phase": state.process_phase}))
    return evidence, violations
