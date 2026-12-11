"""Plain terminal dashboard, usable without optional terminal packages."""
from __future__ import annotations

from mira.config import Profile
from mira.engine.modes import mode_for_score
from mira.events import EventLogger
from mira.models import Assessment


def render(profile: Profile, assessment: Assessment, logger: EventLogger | None = None) -> str:
    state = assessment.state
    width = 67
    lines = ["═" * width, " MIRA  ·  runtime integrity monitor", "═" * width,
             f" Robot: {profile.name:<25} Tick: {state.time:>5.0f} s",
             f" Process: {state.process_phase:<21} Part: {state.current_part or '—'}",
             f" Expected: {state.expected_destination or '—':<20} Command: {state.controller_command}",
             f" MODE: {assessment.mode:<15} System trust: {assessment.system_trust:.3f}",
             "─" * width, " COMPONENT TRUST"]
    for name, score in assessment.component_trust.items():
        bar = "█" * round(score * 20) + "░" * (20 - round(score * 20))
        lines.append(f"  {name:<22} {bar}  {score:.3f}")
    lines.extend(["─" * width, " CAPABILITY TRUST"])
    for name, score in assessment.capability_trust.items():
        lines.append(f"  {name:<26} {score:.3f}  {mode_for_score(profile, score)}")
    lines.extend(["─" * width, " ACTIVE VIOLATIONS"])
    if assessment.violations:
        for violation in assessment.violations[:6]:
            lines.append(f"  {'HARD ' if violation.hard else ''}{violation.id}: {violation.detail}")
        if len(assessment.violations) > 6:
            lines.append(f"  … and {len(assessment.violations) - 6} more")
    else:
        lines.append("  None")
    lines.append(" LIKELY UNRELIABLE: " + (", ".join(assessment.likely_unreliable) or "none"))
    lines.append(" RESPONSE: " + assessment.response)
    if logger and logger.recent:
        lines.extend(["─" * width, " RECENT EVENTS"])
        for event in list(logger.recent)[:3]:
            lines.append(f"  t={event['simulation_time']:.0f}  {event['violation_type']}: {', '.join(event['affected_components']) or 'cell'}")
    lines.append("═" * width)
    return "\n".join(lines)
