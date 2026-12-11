"""Mira consumes only normalized RobotState and a declarative profile."""
from __future__ import annotations

from mira.config import Profile
from mira.engine.capabilities import affected_capabilities, evaluate_capabilities
from mira.engine.evidence import evaluate_consistency, evaluate_freshness
from mira.engine.modes import select_mode
from mira.engine.response import recommend
from mira.engine.rules import evaluate_process_rules, evaluate_rules
from mira.engine.safety import evaluate_safety
from mira.engine.trust import TrustEstimator
from mira.events import EventLogger
from mira.models import Assessment, RobotState, Violation


class Mira:
    def __init__(self, profile: Profile, logger: EventLogger | None = None):
        self.profile = profile
        self.trust = TrustEstimator(profile)
        self.logger = logger or EventLogger()
        self.previous_mode = "NORMAL"
        self.previous_phase: str | None = None
        self.active_ids: set[str] = set()

    def assess(self, state: RobotState) -> Assessment:
        before = dict(self.trust.values)
        rule_evidence, rule_violations = evaluate_rules(self.profile, state)
        process_evidence, process_violations = evaluate_process_rules(self.profile, state, self.previous_phase)
        freshness_evidence, freshness_violations = evaluate_freshness(self.profile, state)
        consistency_evidence, consistency_violations = evaluate_consistency(self.profile, state, before)
        hard_violations, gated = evaluate_safety(self.profile, state)
        violations = rule_violations + process_violations + freshness_violations + consistency_violations + hard_violations
        after = self.trust.update(rule_evidence + process_evidence + freshness_evidence + consistency_evidence)
        hard_failed = {part for violation in hard_violations for part in violation.components}
        effective_trust = {part: 0.0 if part in hard_failed else value for part, value in after.items()}
        capability_trust = evaluate_capabilities(self.profile, effective_trust, gated)
        mode, system_trust = select_mode(self.profile, capability_trust)
        suspicious = {part for violation in violations for part in violation.components}
        suspicious.update(part for part, value in after.items() if value < self.profile["modes"]["normal"])
        likely = tuple(sorted(suspicious, key=lambda part: (after[part], part)))
        response = recommend(self.profile, violations, capability_trust, likely)
        assessment = Assessment(state, after, capability_trust, mode, system_trust, tuple(violations), likely, response)
        self._record_events(state, violations, before, after, mode, response)
        self.previous_phase = state.process_phase
        return assessment

    def _record_events(self, state: RobotState, violations: list[Violation], before: dict[str, float],
                       after: dict[str, float], mode: str, response: str) -> None:
        current = {v.id for v in violations}
        for violation in violations:
            if violation.id not in self.active_ids:
                affected = affected_capabilities(self.profile, set(violation.components))
                self.logger.write(
                    violation_type=violation.kind,
                    affected_components=list(violation.components),
                    evidence={"rule_or_event_id": violation.id, "detail": violation.detail, **violation.evidence},
                    trust_before={name: before[name] for name in violation.components},
                    trust_after={name: after[name] for name in violation.components},
                    affected_capabilities=sorted(affected),
                    mode_before=self.previous_mode, mode_after=mode,
                    recommended_response=response, simulation_time=state.time)
        for resolved_id in self.active_ids - current:
            self.logger.write(
                violation_type="resolved", affected_components=[], evidence={"resolved_id": resolved_id},
                trust_before=before, trust_after=after, affected_capabilities=[],
                mode_before=self.previous_mode, mode_after=mode,
                recommended_response=response, simulation_time=state.time)
        if mode != self.previous_mode and not (current - self.active_ids):
            self.logger.write(
                violation_type="mode_transition", affected_components=[], evidence={"cause": "trust_or_recovery"},
                trust_before=before, trust_after=after, affected_capabilities=list(self.profile["capabilities"]),
                mode_before=self.previous_mode, mode_after=mode,
                recommended_response=response, simulation_time=state.time)
        self.active_ids = current
        self.previous_mode = mode
