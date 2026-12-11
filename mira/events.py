"""Reusable structured JSONL event sink."""
from __future__ import annotations

import json
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


class EventLogger:
    def __init__(self, path: str | Path | None = None, recent_limit: int = 8):
        self.path = Path(path) if path else None
        self.recent: deque[dict[str, Any]] = deque(maxlen=recent_limit)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, *, violation_type: str, affected_components: list[str], evidence: dict[str, Any],
              trust_before: dict[str, float], trust_after: dict[str, float], affected_capabilities: list[str],
              mode_before: str, mode_after: str, recommended_response: str, simulation_time: float) -> dict[str, Any]:
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "simulation_time": simulation_time,
            "event_id": str(uuid4()),
            "violation_type": violation_type,
            "affected_components": affected_components,
            "evidence": evidence,
            "trust_before": trust_before,
            "trust_after": trust_after,
            "affected_capabilities": affected_capabilities,
            "mode_before": mode_before,
            "mode_after": mode_after,
            "recommended_response": recommended_response,
        }
        self.recent.appendleft(event)
        if self.path:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, sort_keys=True) + "\n")
        return event
