from __future__ import annotations

from mira.models import RobotState
from mira.simulator.factory import FactorySimulator


class SimulatorAdapter:
    def __init__(self, simulator: FactorySimulator):
        self.simulator = simulator

    def read(self) -> RobotState:
        return self.simulator.step()
