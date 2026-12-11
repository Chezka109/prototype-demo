"""Hardware transports implement this interface and emit normalized state."""
from __future__ import annotations

from typing import Protocol

from mira.models import RobotState


class RobotAdapter(Protocol):
    def read(self) -> RobotState:
        """Return one coherent snapshot with source timestamps in seconds."""
