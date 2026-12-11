"""Recommendations derived from assessed state and dependency impact."""
from __future__ import annotations

from mira.config import Profile
from mira.engine.capabilities import affected_capabilities
from mira.engine.modes import mode_for_score
from mira.models import Violation


def recommend(profile: Profile, violations: list[Violation], capabilities: dict[str, float], likely: tuple[str, ...]) -> str:
    if any(v.id == "emergency_stop" for v in violations):
        return "Keep the cell stopped; inspect the emergency stop before restart."
    hard = [v for v in violations if v.hard]
    if hard:
        names = sorted({v.id for v in hard})
        return f"Stop affected capabilities and inspect hard safety condition: {', '.join(names)}."
    if not violations:
        limited = sorted(name for name, value in capabilities.items() if value < profile["modes"]["normal"])
        if limited:
            return f"Keep {', '.join(limited)} limited while trust recovers through clean observations."
        return "Continue normal monitoring."
    affected = affected_capabilities(profile, {part for v in violations for part in v.components})
    limited = sorted(name for name in affected if capabilities[name] < profile["modes"]["normal"])
    healthy = sorted(name for name, value in capabilities.items() if name not in limited and value >= profile["modes"]["normal"])
    source = f" Inspect {', '.join(likely)}." if likely else ""
    disabled = [name for name in limited if mode_for_score(profile, capabilities[name]) == "DISABLED"]
    restricted = [name for name in limited if name not in disabled]
    actions = []
    if disabled:
        actions.append(f"Disable {', '.join(disabled)}")
    if restricted:
        actions.append(f"Restrict {', '.join(restricted)}")
    action = "; ".join(actions) + "." if actions else "Watch affected components."
    if healthy:
        action += f" Available: {', '.join(healthy)}."
    return action + source
