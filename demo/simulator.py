"""A small workcell state machine. Faults change readings, never diagnoses."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Snapshot:
    time: float
    phase: str
    part: str
    expected_destination: str
    controller_destination: str | None
    controller_command: str
    command_velocities: dict[str, float]
    joints: dict[str, tuple[float, float]]  # angle, measured velocity
    conveyor_speed: float
    gripper_closed: bool
    sensors: dict[str, bool]
    camera_destination: str | None
    updated_at: dict[str, float]
    emergency_stop: bool = False


class Adapter(Protocol):
    def read(self) -> Snapshot: ...


class Workcell:
    def __init__(self, profile: dict):
        self.profile = profile
        self.time = 0.0
        self.step_number = 0
        self.part_number = 0
        self.destination = "A"
        self.controller_destination: str | None = None
        self.controller_command = "WAIT"
        self.command_velocities = {name: 0.0 for name in profile["joints"]}
        self.updated_at = {name: 0.0 for name in profile["sources"]}
        self.overspeed_joint: str | None = None
        self.overspeed_multiplier = 1.4
        self.bad_sensor: str | None = None
        self.controller_lost = False
        self.emergency_stop = False

    def inject(self, command: dict) -> str:
        action = command.get("action")
        if action == "overspeed":
            joint = command.get("joint", "shoulder")
            multiplier = float(command.get("multiplier", 1.4))
            if joint not in self.profile["joints"] or multiplier <= 1:
                raise ValueError("Choose a valid joint and a multiplier above 1")
            self.overspeed_joint, self.overspeed_multiplier = joint, multiplier
            return f"Overspeed applied to {joint}"
        if action == "sensor":
            sensor = command.get("sensor", "sensor_a")
            if sensor not in self.profile["sensors"]:
                raise ValueError("Unknown station sensor")
            self.bad_sensor = sensor
            return f"Corrupting {sensor} readings"
        if action == "controller":
            self.controller_lost = True
            return "Controller updates stopped"
        if action == "restore":
            self.overspeed_joint = None
            self.bad_sensor = None
            self.controller_lost = False
            self.emergency_stop = False
            return "Injected faults cleared"
        raise ValueError(f"Unknown action: {action}")

    def step(self) -> Snapshot:
        self.time += 1
        phases = self.profile["process"]["phases"]
        index = self.step_number % len(phases)
        phase = phases[index]
        if index == 0:
            self.part_number += 1
            self.destination = "A" if self.part_number % 2 else "B"
        # This motion is specific to the toy simulator. Safety limits are in JSON.
        motion = [
            {"shoulder": (-20, -45), "elbow": (0, -35), "wrist": (0, -20)},
            {"shoulder": (-20, 0), "elbow": (0, 0), "wrist": (0, 0)},
            {"shoulder": (-25, -5), "elbow": (0, 0), "wrist": (0, 0)},
            {"shoulder": (20, 45), "elbow": (35, 35), "wrist": (20, 20)},
            {"shoulder": (25, 5), "elbow": (35, 0), "wrist": (20, 0)},
        ][index]
        joints = dict(motion)
        if self.overspeed_joint:
            angle, _ = joints[self.overspeed_joint]
            limit = self.profile["joints"][self.overspeed_joint]["velocity"]
            joints[self.overspeed_joint] = angle, limit * self.overspeed_multiplier
        if not self.controller_lost:
            self.controller_destination = self.destination
            self.controller_command = self.profile["process"]["commands"][index]
            self.command_velocities = {name: value[1] for name, value in motion.items()}
            self.updated_at["controller"] = self.time
        for name in self.updated_at:
            if name != "controller":
                self.updated_at[name] = self.time
        verifying = phase == self.profile["process"]["confirmation_phase"]
        sensors = {name: verifying and self.destination == station
                   for name, station in self.profile["sensors"].items()}
        if self.bad_sensor and verifying:
            sensors[self.bad_sensor] = not sensors[self.bad_sensor]
        snapshot = Snapshot(
            self.time, phase, f"P{self.part_number:03d}", self.destination,
            self.controller_destination, self.controller_command, dict(self.command_velocities),
            joints, 0.8 if phase == "CONVEY" else 0.0, phase == "PLACE",
            sensors, self.destination if verifying else None, dict(self.updated_at), self.emergency_stop,
        )
        self.step_number += 1
        return snapshot


class SimulatorAdapter:
    def __init__(self, workcell: Workcell):
        self.workcell = workcell

    def read(self) -> Snapshot:
        return self.workcell.step()
