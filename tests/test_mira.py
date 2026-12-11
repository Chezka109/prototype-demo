from __future__ import annotations

import copy
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mira.config import Profile, load_profile
from mira.engine.capabilities import evaluate_capabilities, hard_gated_capabilities
from mira.engine.core import Mira
from mira.engine.evidence import evaluate_consistency, evaluate_freshness, gaussian_similarity
from mira.engine.modes import mode_for_score, select_mode
from mira.engine.rules import evaluate_process_rules, evaluate_rules
from mira.engine.safety import evaluate_safety
from mira.engine.trust import TrustEstimator
from mira.events import EventLogger
from mira.injection.failures import apply_failure
from mira.models import Evidence, JointState
from mira.simulator.factory import FactorySimulator


PROFILE_PATH = Path(__file__).resolve().parent.parent / "profiles" / "test_robot.json"


class MiraTests(unittest.TestCase):
    def setUp(self):
        self.profile = load_profile(PROFILE_PATH)
        self.simulator = FactorySimulator(self.profile)

    def state_at_phase(self, phase: str):
        for _ in range(10):
            state = self.simulator.step()
            if state.process_phase == phase:
                return state
        self.fail(f"Phase {phase} not reached")

    def test_profile_parses_rules_and_rejects_invalid_range(self):
        self.assertEqual(len(self.profile["rules"]), 7)
        data = copy.deepcopy(self.profile.data)
        data["rules"][0]["min"] = 100
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_profile(path)

    def test_joint_angle_and_velocity_rules(self):
        state = self.state_at_phase("MOVING")
        joints = dict(state.joints)
        joints["shoulder"] = JointState(95, 84)
        evidence, violations = evaluate_rules(self.profile, replace(state, joints=joints))
        self.assertEqual({v.id for v in violations}, {"shoulder_angle", "shoulder_velocity"})
        self.assertTrue(all(0 < v.score < 1 for v in violations))
        self.assertEqual(next(e.score for e in evidence if e.detail.startswith("shoulder.velocity")),
                         violations[1].score)

    def test_profile_driven_process_rules(self):
        state = self.state_at_phase("ARRIVAL")
        evidence, violations = evaluate_process_rules(self.profile, state, "CONFIRMING")
        self.assertFalse(violations)
        self.assertTrue(evidence)
        bad = replace(state, controller_command="PLACE", conveyor_speed=0.8)
        _, violations = evaluate_process_rules(self.profile, bad, "MOVING")
        self.assertEqual({v.id for v in violations},
                         {"process_phase_transition", "process_command", "unexpected_conveyor_motion"})

    def test_freshness_exponential_decay_and_timeout(self):
        state = self.state_at_phase("ARRIVAL")
        stale = replace(state, time=state.time + 4)
        evidence, violations = evaluate_freshness(self.profile, stale)
        controller = next(e for e in evidence if e.component == "controller")
        self.assertAlmostEqual(controller.score, 0.2018965, places=5)
        self.assertIn("controller_stale", {v.id for v in violations})

    def test_numeric_and_categorical_consistency(self):
        self.assertAlmostEqual(gaussian_similarity(0, 2, 2), 0.60653066, places=6)
        with self.assertRaises(ValueError):
            gaussian_similarity(0, 1, 0)
        apply_failure(self.simulator, {"action": "sensor", "sensor": "station_a_sensor"})
        state = self.state_at_phase("CONFIRMING")
        prior = {name: 0.98 for name in self.profile["components"]}
        evidence, violations = evaluate_consistency(self.profile, state, prior)
        self.assertIn("station_a_sensor_disagreement", {v.id for v in violations})
        scores = {e.component: e.score for e in evidence}
        self.assertLess(scores["station_a_sensor"], scores["camera"])
        self.assertEqual(violations[0].components, ("station_a_sensor",))

    def test_trust_degrades_fast_and_recovers_slowly(self):
        estimator = TrustEstimator(self.profile)
        good = [Evidence("shoulder", "rule", 1, "good"), Evidence("shoulder", "freshness", 1, "fresh")]
        bad = [Evidence("shoulder", "rule", 0.2, "overspeed"), Evidence("shoulder", "freshness", 1, "fresh")]
        for _ in range(15):
            estimator.update(good)
        before = estimator.values["shoulder"]
        estimator.update(bad)
        after_bad = estimator.values["shoulder"]
        estimator.update(good)
        after_one_good = estimator.values["shoulder"]
        self.assertLess(after_bad, before - 0.1)
        self.assertLess(after_one_good - after_bad, before - after_bad)
        for _ in range(80):
            estimator.update(good)
        self.assertGreater(estimator.values["shoulder"], 0.95)

    def test_capability_series_and_parallel_propagation(self):
        trust = {name: 0.99 for name in self.profile["components"]}
        baseline = evaluate_capabilities(self.profile, trust, set())
        trust["station_a_sensor"] = 0.2
        damaged = evaluate_capabilities(self.profile, trust, set())
        self.assertAlmostEqual(damaged["station_a"], baseline["station_a"] * 0.2 / 0.99)
        self.assertEqual(damaged["station_b"], baseline["station_b"])
        self.assertEqual(damaged["pick_and_place"], baseline["pick_and_place"])
        self.assertLess(damaged["placement_confirmation"], baseline["placement_confirmation"])
        self.assertGreater(damaged["placement_confirmation"], damaged["station_a"])
        self.assertNotIn("placement_confirmation", hard_gated_capabilities(self.profile, {"camera"}))
        self.assertIn("placement_confirmation", hard_gated_capabilities(
            self.profile, {"camera", "station_a_sensor", "station_b_sensor"}))
        effective = dict(trust)
        effective["camera"] = 0
        self.assertGreater(evaluate_capabilities(self.profile, effective, set())["placement_confirmation"], 0)

    def test_hard_safety_gates(self):
        state = self.state_at_phase("MOVING")
        joints = dict(state.joints)
        joints["shoulder"] = JointState(110, 0)
        violations, gated = evaluate_safety(self.profile, replace(state, joints=joints))
        self.assertIn("shoulder_physical_limit", {v.id for v in violations})
        self.assertIn("pick_and_place", gated)
        self.assertNotIn("station_b", gated)
        commands = dict(state.commanded_velocities)
        commands["elbow"] = 100
        violations, gated = evaluate_safety(self.profile, replace(state, commanded_velocities=commands))
        self.assertIn("elbow_impossible_command", {v.id for v in violations})
        self.assertIn("pick_and_place", gated)
        violations, gated = evaluate_safety(self.profile, replace(state, emergency_stop=True))
        self.assertEqual(gated, set(self.profile["capabilities"]))

    def test_mode_thresholds_and_isolated_station(self):
        self.assertEqual(mode_for_score(self.profile, 0.9), "NORMAL")
        self.assertEqual(mode_for_score(self.profile, 0.65), "DEGRADED")
        self.assertEqual(mode_for_score(self.profile, 0.4), "RESTRICTED")
        self.assertEqual(mode_for_score(self.profile, 0.39), "DISABLED")
        capabilities = {name: 0.95 for name in self.profile["capabilities"]}
        capabilities["station_a"] = 0
        mode, score = select_mode(self.profile, capabilities)
        self.assertEqual(mode, "RESTRICTED")
        self.assertEqual(score, 0)
        capabilities["pick_and_place"] = 0
        self.assertEqual(select_mode(self.profile, capabilities)[0], "DISABLED")

    def test_injector_only_changes_state_core_infers_failure(self):
        monitor = Mira(self.profile)
        for _ in range(30):
            monitor.assess(self.simulator.step())
        self.assertEqual(monitor.previous_mode, "NORMAL")
        message = apply_failure(self.simulator, {"action": "overspeed", "joint": "shoulder"})
        self.assertIn("Injected", message)
        state = self.simulator.step()
        self.assertFalse(hasattr(state, "diagnosis"))
        assessment = monitor.assess(state)
        self.assertIn("shoulder_velocity", {v.id for v in assessment.violations})
        self.assertLess(assessment.component_trust["shoulder"], assessment.component_trust["elbow"])
        self.assertLess(assessment.capability_trust["pick_and_place"], assessment.capability_trust["station_b"])
        apply_failure(self.simulator, {"action": "restore"})
        first = monitor.assess(self.simulator.step()).component_trust["shoulder"]
        for _ in range(60):
            last = monitor.assess(self.simulator.step()).component_trust["shoulder"]
        self.assertGreater(last, first)

    def test_controller_loss_and_structured_events(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            logger = EventLogger(path)
            monitor = Mira(self.profile, logger)
            for _ in range(20):
                monitor.assess(self.simulator.step())
            apply_failure(self.simulator, {"action": "controller_loss"})
            assessment = None
            for _ in range(10):
                assessment = monitor.assess(self.simulator.step())
            self.assertIsNotNone(assessment)
            self.assertEqual(assessment.mode, "DISABLED")
            self.assertIn("controller_hard_timeout", {v.id for v in assessment.violations})
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            stale = next(row for row in records if row["violation_type"] == "stale_telemetry")
            for key in ("timestamp", "event_id", "evidence", "trust_before", "trust_after",
                        "affected_capabilities", "mode_before", "mode_after", "recommended_response"):
                self.assertIn(key, stale)
            self.assertEqual(stale["affected_components"], ["controller"])


if __name__ == "__main__":
    unittest.main()
