"""External robot configuration and validation. No operating limit lives in code."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Profile:
    data: dict[str, Any]

    @property
    def name(self) -> str:
        return self.data["name"]

    def __getitem__(self, key: str) -> Any:
        return self.data[key]


def load_profile(path: str | Path) -> Profile:
    with Path(path).open(encoding="utf-8") as handle:
        data = json.load(handle)
    required = {"name", "joints", "components", "rules", "capabilities", "trust", "modes", "process_rules", "sensors"}
    missing = required - data.keys()
    if missing:
        raise ValueError(f"Profile missing fields: {sorted(missing)}")
    components = set(data["components"])
    if not set(data["joints"]) <= components or not set(data["sensors"]) <= components:
        raise ValueError("Joints and sensors must be declared as components")
    for name, config in data["components"].items():
        if config["freshness_tau"] <= 0 or config["timeout"] <= 0:
            raise ValueError(f"Invalid freshness settings for {name}")
        if "hard_timeout" in config and config["hard_timeout"] <= config["timeout"]:
            raise ValueError(f"Hard timeout must exceed normal timeout for {name}")
    for rule in data["rules"]:
        if rule["component"] not in components or rule["kind"] not in {"range", "absolute_max"}:
            raise ValueError(f"Invalid rule: {rule}")
        if rule["lambda"] <= 0:
            raise ValueError(f"Invalid compliance decay for {rule['id']}")
        if rule["kind"] == "range" and rule["min"] >= rule["max"]:
            raise ValueError(f"Invalid range rule: {rule['id']}")
        if rule["kind"] == "absolute_max" and rule["max"] <= 0:
            raise ValueError(f"Invalid maximum rule: {rule['id']}")
    for name, spec in data["capabilities"].items():
        dependencies = set(spec.get("all", [])) | {part for group in spec.get("any", []) for part in group}
        if not dependencies or dependencies - components:
            raise ValueError(f"Invalid dependencies for {name}: {sorted(dependencies - components)}")
    process = data["process_rules"]
    phases = process["phase_order"]
    if not phases or len(phases) != len(set(phases)) or set(process["command_by_phase"]) != set(phases):
        raise ValueError("Process phases and phase commands must match uniquely")
    if process["confirmation_phase"] not in phases or not set(process["conveyor_moving_phases"]) <= set(phases):
        raise ValueError("Invalid process phase reference")
    if (process["phase_owner"] not in components or process["conveyor_stopped_tolerance"] < 0 or
            process["conveyor_stop_lambda"] <= 0):
        raise ValueError("Invalid process owner or conveyor tolerance")
    modes = data["modes"]
    if not 0 < modes["restricted"] < modes["degraded"] < modes["normal"] < 1:
        raise ValueError("Mode thresholds must increase from restricted to normal")
    trust = data["trust"]
    if not all(0 < trust[key] < 1 for key in ("initial", "failure_transition", "repair_transition",
                                              "degradation_rate", "recovery_rate", "neutral_score")):
        raise ValueError("Trust probabilities and rates must be between zero and one")
    if trust["degradation_rate"] <= trust["recovery_rate"]:
        raise ValueError("Trust degradation must be faster than recovery")
    if any(trust["evidence_strength"][category] <= 0 for category in ("rule", "consistency", "freshness")):
        raise ValueError("Evidence strengths must be positive")
    return Profile(data)
