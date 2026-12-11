"""Transport-neutral state and diagnostic result types."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class JointState:
    angle: float
    velocity: float


@dataclass(frozen=True)
class RobotState:
    time: float
    process_phase: str
    current_part: str | None
    expected_destination: str | None
    controller_destination: str | None
    controller_command: str
    commanded_velocities: dict[str, float]
    joints: dict[str, JointState]
    conveyor_speed: float
    gripper_closed: bool
    sensors: dict[str, bool]
    camera_destination: str | None
    timestamps: dict[str, float]
    emergency_stop: bool = False

    def value(self, component: str, field_name: str) -> float:
        if component in self.joints:
            return float(getattr(self.joints[component], field_name))
        if component == "conveyor" and field_name == "speed":
            return self.conveyor_speed
        raise KeyError(f"Unknown state field {component}.{field_name}")


@dataclass(frozen=True)
class Violation:
    id: str
    kind: str
    components: tuple[str, ...]
    score: float
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)
    hard: bool = False


@dataclass(frozen=True)
class Evidence:
    component: str
    category: str
    score: float
    detail: str


@dataclass(frozen=True)
class Assessment:
    state: RobotState
    component_trust: dict[str, float]
    capability_trust: dict[str, float]
    mode: str
    system_trust: float
    violations: tuple[Violation, ...]
    likely_unreliable: tuple[str, ...]
    response: str
