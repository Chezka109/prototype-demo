"""Actuators for faults. This module has no access to Mira diagnoses."""
from __future__ import annotations

from mira.simulator.factory import FactorySimulator


def apply_failure(simulator: FactorySimulator, command: dict[str, object]) -> str:
    action = command.get("action")
    if action == "overspeed":
        joint = str(command.get("joint", "shoulder"))
        if joint not in simulator.profile["joints"]:
            raise ValueError(f"Unknown joint: {joint}")
        multiplier = float(command.get("multiplier", 1.4))
        if multiplier <= 1:
            raise ValueError("Overspeed multiplier must exceed 1")
        simulator.failures.overspeed_joint = joint
        simulator.failures.overspeed_multiplier = multiplier
        return f"Injected {joint} overspeed at {multiplier:.2f} × profile limit"
    if action == "sensor":
        sensor = str(command.get("sensor", "station_a_sensor"))
        if sensor not in simulator.profile["sensors"]:
            raise ValueError(f"Unknown sensor: {sensor}")
        simulator.failures.corrupted_sensor = sensor
        return f"Corrupting {sensor} readings"
    if action == "controller_loss":
        simulator.failures.controller_loss = True
        return "Controller telemetry updates stopped"
    if action == "restore":
        simulator.failures.overspeed_joint = None
        simulator.failures.corrupted_sensor = None
        simulator.failures.controller_loss = False
        simulator.emergency_stop = False
        return "All injected failures restored"
    raise ValueError(f"Unknown injection action: {action}")
