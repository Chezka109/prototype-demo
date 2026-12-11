"""Series and parallel reliability from profile-declared dependencies."""
from __future__ import annotations

from math import prod

from mira.config import Profile


def evaluate_capabilities(profile: Profile, component_trust: dict[str, float], gated: set[str]) -> dict[str, float]:
    result: dict[str, float] = {}
    for name, spec in profile["capabilities"].items():
        series = prod(component_trust[part] for part in spec.get("all", []))
        parallel = prod(1 - prod(1 - component_trust[part] for part in group) for group in spec.get("any", []))
        result[name] = 0.0 if name in gated else series * parallel
    return result


def affected_capabilities(profile: Profile, components: set[str]) -> set[str]:
    return {name for name, spec in profile["capabilities"].items()
            if components.intersection(set(spec.get("all", [])) |
                                       {part for group in spec.get("any", []) for part in group})}


def hard_gated_capabilities(profile: Profile, failed_components: set[str]) -> set[str]:
    """A redundant group fails only when every alternate source has failed."""
    return {name for name, spec in profile["capabilities"].items()
            if failed_components.intersection(spec.get("all", [])) or
            any(set(group) <= failed_components for group in spec.get("any", []))}
