"""Launch live dashboard or scripted reproducible classroom demonstration."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from mira.adapters.simulator import SimulatorAdapter
from mira.config import load_profile
from mira.engine.core import Mira
from mira.events import EventLogger
from mira.injection.failures import apply_failure
from mira.simulator.factory import FactorySimulator
from mira.ui import render


DEFAULT_PROFILE = Path(__file__).resolve().parent.parent / "profiles" / "test_robot.json"


def _setup(profile_path: Path, log_path: Path):
    profile = load_profile(profile_path)
    simulator = FactorySimulator(profile)
    adapter = SimulatorAdapter(simulator)
    logger = EventLogger(log_path)
    monitor = Mira(profile, logger)
    return profile, simulator, adapter, logger, monitor


def run_live(args: argparse.Namespace) -> None:
    profile, simulator, adapter, logger, monitor = _setup(args.profile, args.log)
    queue = args.queue
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.touch(exist_ok=True)
    offset = queue.stat().st_size
    print(f"Watching injection queue {queue}. Open another terminal: python -m mira.injection.console --queue {queue}")
    try:
        for _ in range(args.ticks or 10**12):
            with queue.open(encoding="utf-8") as handle:
                handle.seek(offset)
                commands = handle.readlines()
                offset = handle.tell()
            for line in commands:
                try:
                    print(apply_failure(simulator, json.loads(line)))
                except (ValueError, KeyError, TypeError) as exc:
                    print(f"Rejected injection: {exc}")
            assessment = monitor.assess(adapter.read())
            print("\033[2J\033[H" if not args.no_clear else "", end="")
            print(render(profile, assessment, logger), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nMira stopped.")


def _advance(adapter: SimulatorAdapter, monitor: Mira, ticks: int):
    assessment = None
    for _ in range(ticks):
        assessment = monitor.assess(adapter.read())
    assert assessment is not None
    return assessment


def run_demo(args: argparse.Namespace) -> None:
    profile, simulator, adapter, logger, monitor = _setup(args.profile, args.log)

    def show(label: str, ticks: int = 1):
        assessment = _advance(adapter, monitor, ticks)
        print(f"\n{'#' * 15} {label} {'#' * 15}")
        print(render(profile, assessment, logger))
        if args.pause:
            input("Press Enter for the next stage… ")
        return assessment

    show("NORMAL BASELINE", 40)
    apply_failure(simulator, {"action": "overspeed", "joint": "shoulder"})
    show("JOINT OVERSPEED")
    apply_failure(simulator, {"action": "restore"})
    show("RECOVERY START")
    show("SUSTAINED JOINT RECOVERY", 55)
    apply_failure(simulator, {"action": "sensor", "sensor": "station_a_sensor"})
    # At least two confirmation phases ensure independent sources are observed.
    show("SENSOR CORRUPTION", 13)
    apply_failure(simulator, {"action": "restore"})
    show("SUSTAINED SENSOR RECOVERY", 65)
    apply_failure(simulator, {"action": "controller_loss"})
    show("CONTROLLER COMMUNICATION LOSS", 10)
    apply_failure(simulator, {"action": "restore"})
    show("CONTROLLER RECOVERY", 65)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mira terminal prototype")
    parser.add_argument("mode", choices=["run", "demo"], nargs="?", default="demo")
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--log", type=Path, default=Path("logs/events.jsonl"))
    parser.add_argument("--queue", type=Path, default=Path("logs/commands.jsonl"))
    parser.add_argument("--interval", type=float, default=0.7, help="Wall clock seconds per simulated tick")
    parser.add_argument("--ticks", type=int, default=0, help="Live mode tick limit; 0 means continuous")
    parser.add_argument("--no-clear", action="store_true", help="Keep previous live frames in scrollback")
    parser.add_argument("--pause", action="store_true", help="Pause the scripted demo at each stage")
    args = parser.parse_args()
    if args.mode == "run":
        run_live(args)
    else:
        run_demo(args)


if __name__ == "__main__":
    main()
