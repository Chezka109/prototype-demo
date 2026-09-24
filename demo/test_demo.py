from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from demo.inject import parse, queue_command
from demo.main import EventLog, load_profile
from demo.shield import Monitor, gaussian_similarity
from demo.simulator import SimulatorAdapter, Snapshot, Workcell


PROFILE = Path(__file__).resolve().parent / "cell.json"


class EarlyDemoTests(unittest.TestCase):
    def setUp(self):
        self.profile = load_profile(PROFILE)
        self.workcell = Workcell(self.profile)
        self.adapter = SimulatorAdapter(self.workcell)
        self.monitor = Monitor(self.profile)

    def advance(self, count: int):
        result = None
        for _ in range(count):
            result = self.monitor.assess(self.adapter.read())
        return result

    def test_overspeed_is_inferred_and_trust_recovers_gradually(self):
        normal = self.advance(40)
        self.assertEqual(normal.mode, "NORMAL")
        self.workcell.inject(parse("overspeed shoulder 1.4"))
        state = self.adapter.read()
        self.assertFalse(hasattr(state, "diagnosis"))
        damaged = self.monitor.assess(state)
        self.assertIn("shoulder_velocity", {finding.id for finding in damaged.findings})
        self.assertEqual(damaged.mode, "RESTRICTED")
        self.assertLess(damaged.capabilities["pick_and_place"], damaged.capabilities["station_b"])
        self.workcell.inject(parse("restore"))
        first_good = self.advance(1)
        self.assertLess(first_good.trust["shoulder"], normal.trust["shoulder"])
        recovered = self.advance(60)
        self.assertEqual(recovered.mode, "NORMAL")

    def test_sensor_disagreement_is_localized(self):
        self.advance(40)
        self.workcell.inject(parse("sensor sensor_a"))
        result = self.advance(5)
        self.assertIn("sensor_a_disagreement", {finding.id for finding in result.findings})
        self.assertEqual(result.likely_source[0], "sensor_a")
        self.assertLess(result.capabilities["station_a"], result.capabilities["station_b"])

    def test_controller_timeout_gates_capabilities_and_logs_evidence(self):
        self.advance(40)
        self.workcell.inject(parse("controller"))
        result = self.advance(9)
        self.assertEqual(result.mode, "DISABLED")
        self.assertTrue(all(value == 0 for value in result.capabilities.values()))
        self.assertIn("controller_hard_timeout", {finding.id for finding in result.findings})
        with tempfile.TemporaryDirectory() as directory:
            log = EventLog(Path(directory) / "events.jsonl")
            log.record(result.new_events)
            events = [json.loads(line) for line in log.path.read_text().splitlines()]
            hard = next(event for event in events if event["violation_type"] == "hard_safety")
            self.assertEqual(hard["affected_components"], ["controller"])
            for field in ("event_id", "timestamp", "evidence", "trust_before", "trust_after",
                          "affected_capabilities", "mode_before", "mode_after", "recommended_response"):
                self.assertIn(field, hard)

    def test_injection_queue_and_numeric_similarity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "commands.jsonl"
            queue_command(path, parse("overspeed elbow 1.5"))
            self.assertEqual(json.loads(path.read_text())["joint"], "elbow")
        self.assertAlmostEqual(gaussian_similarity(0, 2, 2), 0.60653066, places=6)

    def test_monitor_detects_and_recovers_without_injection_commands(self):
        # Build raw readings directly, without the injector or Workcell simulator.
        baseline = Snapshot(
            time=40.0, phase="VERIFY", part="P008", expected_destination="B",
            controller_destination="B", controller_command="VERIFY",
            command_velocities={"shoulder": 5.0, "elbow": 0.0, "wrist": 0.0},
            joints={"shoulder": (25.0, 5.0), "elbow": (35.0, 0.0), "wrist": (20.0, 0.0)},
            conveyor_speed=0.0, gripper_closed=False,
            sensors={"sensor_a": False, "sensor_b": True}, camera_destination="B",
            updated_at={name: 40.0 for name in self.profile["sources"]},
        )

        def fresh_at(time: float):
            return replace(baseline, time=time,
                           updated_at={name: time for name in baseline.updated_at})

        # Supply a faulty reading directly. Neither the injector nor Workcell.inject
        # tells the monitor what failed or when to consider it repaired.
        faulty_joints = dict(baseline.joints)
        angle, _ = faulty_joints["shoulder"]
        faulty_joints["shoulder"] = (angle, 84.0)
        damaged = self.monitor.assess(replace(fresh_at(41), joints=faulty_joints))
        self.assertIn("shoulder_velocity", {finding.id for finding in damaged.findings})
        self.assertEqual(damaged.likely_source[0], "shoulder")

        first_good = self.monitor.assess(fresh_at(42))
        self.assertNotIn("shoulder_velocity", {finding.id for finding in first_good.findings})
        self.assertGreater(first_good.trust["shoulder"], damaged.trust["shoulder"])
        self.assertLess(first_good.trust["shoulder"], 0.9)
        for time in range(43, 102):
            recovered = self.monitor.assess(fresh_at(time))
        self.assertEqual(recovered.mode, "NORMAL")

        sensor_monitor = Monitor(self.profile)
        bad_sensors = dict(baseline.sensors)
        bad_sensors["sensor_a"] = not bad_sensors["sensor_a"]
        sensor_result = sensor_monitor.assess(replace(fresh_at(41), sensors=bad_sensors))
        self.assertIn("sensor_a_disagreement", {finding.id for finding in sensor_result.findings})
        self.assertEqual(sensor_result.likely_source[0], "sensor_a")

        controller_monitor = Monitor(self.profile)
        stale_timestamps = dict(fresh_at(49).updated_at)
        stale_timestamps["controller"] = 40.0
        controller_result = controller_monitor.assess(replace(fresh_at(49), updated_at=stale_timestamps))
        self.assertIn("controller_hard_timeout", {finding.id for finding in controller_result.findings})
        self.assertEqual(controller_result.mode, "DISABLED")


if __name__ == "__main__":
    unittest.main()
