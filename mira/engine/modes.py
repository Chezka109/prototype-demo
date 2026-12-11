"""Mode policy reflects critical capability health and isolated station faults."""
from __future__ import annotations

from mira.config import Profile


def mode_for_score(profile: Profile, score: float) -> str:
    thresholds = profile["modes"]
    if score >= thresholds["normal"]:
        return "NORMAL"
    if score >= thresholds["degraded"]:
        return "DEGRADED"
    if score >= thresholds["restricted"]:
        return "RESTRICTED"
    return "DISABLED"


def select_mode(profile: Profile, capabilities: dict[str, float]) -> tuple[str, float]:
    critical = [score for name, score in capabilities.items() if profile["capabilities"][name].get("critical")]
    critical_score = min(critical) if critical else min(capabilities.values(), default=1.0)
    # Worst capability is a conservative cell-wide trust indicator. Mode can
    # still preserve operation when the low capability is isolated/noncritical.
    system_trust = min(capabilities.values(), default=1.0)
    mode = mode_for_score(profile, critical_score)
    if mode == "DISABLED":
        return mode, system_trust
    secondary = [score for name, score in capabilities.items() if not profile["capabilities"][name].get("critical")]
    if secondary:
        worst = mode_for_score(profile, min(secondary))
        # An isolated optional capability can restrict the cell, but cannot
        # shut down healthy critical motion by itself.
        severity = {"NORMAL": 0, "DEGRADED": 1, "RESTRICTED": 2, "DISABLED": 2}
        if severity[worst] > severity[mode]:
            mode = "RESTRICTED" if severity[worst] == 2 else "DEGRADED"
    return mode, system_trust
