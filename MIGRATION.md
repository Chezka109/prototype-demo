# Moving Mira to a Raspberry Pi workcell

Keep `profiles/`, `mira/models.py`, `config.py`, `engine/`, `events.py`, and `ui.py`. Recalibrate profile limits, transition probabilities, evidence strengths, timeouts, and capability definitions for the real machine.

Replace `mira/simulator/factory.py` with physical sources:

| Current simulated state | Future input |
| --- | --- |
| Controller command, destination, heartbeat | OpenPLC on Raspberry Pi through a Modbus TCP adapter |
| Shoulder, elbow, wrist angles and velocities; gripper | Motor or servo drivers and their feedback interfaces |
| Station A and B presence flags | ESP32 connected sensors through a sensor adapter |
| Camera observed destination | USB webcam and OpenCV vision adapter |
| Conveyor speed | Motor controller feedback or encoder |

Implement `RobotAdapter.read()` in a hardware aggregation adapter. It should sample or buffer the sources, convert units into profile units, attach each component's last successful update timestamp, and return a coherent `RobotState`. Use one monotonic clock for `RobotState.time` and all `timestamps`. Preserve stale timestamps when a source stops updating; do not substitute the read time. Confirm the provenance of controller and camera observations so that cross source evidence stays independent.

Replace `mira/injection/` only for physical fault test tooling, and replace the local JSONL command queue if remote controls are needed. The core's `assess()` call, capability model, mode selection, event schema, and terminal dashboard can remain. Before connecting actuators, validate sensor units, bounds, latency, clock behavior, process phase mapping, and hard interlock wiring on the target hardware.
