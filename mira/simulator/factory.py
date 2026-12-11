"""Deterministic workcell process; injected faults alter measurements only."""
from __future__ import annotations

from dataclasses import dataclass

from mira.config import Profile
from mira.models import JointState, RobotState


@dataclass
class FailureState:
    overspeed_joint: str | None = None
    overspeed_multiplier: float = 1.4
    corrupted_sensor: str | None = None
    controller_loss: bool = False


class FactorySimulator:
    PHASES = ("ARRIVAL", "CLASSIFIED", "CONVEYING", "MOVING", "CONFIRMING")

    def __init__(self, profile: Profile):
        self.profile = profile
        self.time = 0.0
        self.tick = 0
        self.part_number = 0
        self.destination: str | None = None
        self.controller_destination: str | None = None
        self.controller_command = "IDLE"
        self.commanded_velocities = {name: 0.0 for name in profile["joints"]}
        self.timestamps = {name: 0.0 for name in profile["components"]}
        self.failures = FailureState()
        self.emergency_stop = False

    def step(self) -> RobotState:
        self.time += 1.0
        phase = self.PHASES[self.tick % len(self.PHASES)]
        if phase == "ARRIVAL":
            self.part_number += 1
            self.destination = "A" if self.part_number % 2 else "B"
        nominal = {
            "ARRIVAL": ((-20, -45), (0, -35), (0, -20), 0.0, False, "WAIT_FOR_PART"),
            "CLASSIFIED": ((-20, 0), (0, 0), (0, 0), 0.0, False, "CLASSIFY"),
            "CONVEYING": ((-25, -5), (0, 0), (0, 0), 0.8, False, "CONVEY"),
            "MOVING": ((20, 45), (35, 35), (20, 20), 0.0, True, "PLACE"),
            "CONFIRMING": ((25, 5), (35, 0), (20, 0), 0.0, False, "CONFIRM"),
        }
        shoulder, elbow, wrist, conveyor, gripper, command = nominal[phase]
        joints = {"shoulder": JointState(*shoulder), "elbow": JointState(*elbow), "wrist": JointState(*wrist)}
        if self.failures.overspeed_joint:
            joint = self.failures.overspeed_joint
            old = joints[joint]
            maximum = self.profile["joints"][joint]["max_velocity"]
            joints[joint] = JointState(old.angle, maximum * self.failures.overspeed_multiplier)
        if not self.failures.controller_loss:
            self.controller_destination = self.destination
            self.controller_command = command
            self.commanded_velocities = {"shoulder": shoulder[1], "elbow": elbow[1], "wrist": wrist[1]}
            self.timestamps["controller"] = self.time
        for component in self.timestamps:
            if component != "controller":
                self.timestamps[component] = self.time
        sensors = {name: phase == "CONFIRMING" and self.destination == spec["station"]
                   for name, spec in self.profile["sensors"].items()}
        if self.failures.corrupted_sensor and phase == "CONFIRMING":
            name = self.failures.corrupted_sensor
            sensors[name] = not sensors[name]
        state = RobotState(
            time=self.time, process_phase=phase, current_part=f"P{self.part_number:03d}",
            expected_destination=self.destination, controller_destination=self.controller_destination,
            controller_command=self.controller_command,
            commanded_velocities=dict(self.commanded_velocities),
            joints=joints, conveyor_speed=conveyor, gripper_closed=gripper,
            sensors=sensors, camera_destination=self.destination if phase == "CONFIRMING" else None,
            timestamps=dict(self.timestamps), emergency_stop=self.emergency_stop)
        self.tick += 1
        return state
