"""Deterministic hard interlocks, separate from probabilistic inference."""
from __future__ import annotations

from mira.config import Profile
from mira.engine.capabilities import hard_gated_capabilities
from mira.models import RobotState, Violation


def evaluate_safety(profile: Profile, state: RobotState) -> tuple[list[Violation], set[str]]:
    violations: list[Violation] = []
    failed_components: set[str] = set()
    stop_all = False
    if state.emergency_stop:
        violations.append(Violation("emergency_stop", "hard_safety", tuple(profile["components"]), 0,
                                    "Emergency stop active", {"emergency_stop": True}, True))
        stop_all = True
    for joint, settings in profile["joints"].items():
        angle = state.joints[joint].angle
        low, high = settings["hard_angle_limits"]
        if not low <= angle <= high:
            violations.append(Violation(f"{joint}_physical_limit", "hard_safety", (joint,), 0,
                                        f"{joint} angle {angle:.2f} outside physical limits [{low}, {high}]",
                                        {"angle": angle, "hard_limits": [low, high]}, True))
            failed_components.add(joint)
        target = state.commanded_velocities.get(joint, 0)
        if abs(target) > settings["max_command_velocity"]:
            violations.append(Violation(f"{joint}_impossible_command", "hard_safety", ("controller", joint), 0,
                                        f"{joint} commanded velocity {target:.2f} exceeds command limit",
                                        {"target_velocity": target, "maximum": settings["max_command_velocity"]}, True))
            failed_components.update({"controller", joint})
    for component, settings in profile["components"].items():
        if "hard_timeout" in settings:
            updated = state.timestamps.get(component)
            age = state.time - updated if updated is not None else settings["hard_timeout"] + 1.0
            if age > settings["hard_timeout"]:
                violations.append(Violation(f"{component}_hard_timeout", "hard_safety", (component,), 0,
                                            f"{component} telemetry absent for {age:.1f}s",
                                            {"age_seconds": age, "hard_timeout_seconds": settings["hard_timeout"]}, True))
                failed_components.add(component)
    gated = set(profile["capabilities"]) if stop_all else hard_gated_capabilities(profile, failed_components)
    return violations, gated
