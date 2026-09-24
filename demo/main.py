"""Standalone first-pass dashboard: python3 -m demo.main demo|live."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from demo.shield import Assessment, Monitor, mode_for
from demo.simulator import SimulatorAdapter, Workcell


HERE = Path(__file__).resolve().parent


def load_profile(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        profile = json.load(handle)
    if not profile.get("joints") or not profile.get("sources") or not profile.get("capabilities"):
        raise ValueError("Profile needs joints, sources, and capabilities")
    return profile


class EventLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.recent: list[dict] = []

    def record(self, events: tuple[dict, ...]) -> None:
        if not events:
            return
        with self.path.open("a", encoding="utf-8") as handle:
            for event in events:
                row = {"timestamp": datetime.now(timezone.utc).isoformat(), "event_id": str(uuid4()), **event}
                handle.write(json.dumps(row) + "\n")
                self.recent.insert(0, row)
        self.recent = self.recent[:5]


def dashboard(profile: dict, result: Assessment, event_log: EventLog,
              last_injection: str | None = None) -> str:
    state = result.snapshot
    lines = ["=" * 66, " ROBOTSHIELD  /  EARLY PROTOTYPE", "=" * 66,
             f" Cell: {profile['name']}   t={state.time:.0f}s   Part: {state.part}   Phase: {state.phase}",
             f" Expected station: {state.expected_destination}   Controller command: {state.controller_command}",
             f" MODE: {result.mode}   System trust: {result.system_trust:.3f}",
             "-" * 66, " COMPONENT TRUST"]
    if last_injection:
        lines.insert(6, f" Injection: {last_injection}")
    lines += [f"  {name:<21} {value:.3f}" for name, value in result.trust.items()]
    lines += ["-" * 66, " CAPABILITY TRUST"]
    lines += [f"  {name:<21} {value:.3f}  {mode_for(profile, value)}"
              for name, value in result.capabilities.items()]
    lines += ["-" * 66, " ACTIVE FINDINGS"]
    lines += [f"  {finding.id}: {finding.detail}" for finding in result.findings[:5]] or ["  None"]
    lines += [" Likely source: " + (", ".join(result.likely_source) or "none"),
              " Response: " + result.response]
    if event_log.recent:
        lines += ["-" * 66, " RECENT EVENTS"]
        lines += [f"  t={row['simulation_time']:.0f}  {row['violation_type']}"
                  for row in event_log.recent[:3]]
    lines.append("=" * 66)
    return "\n".join(lines)


def advance(adapter: SimulatorAdapter, monitor: Monitor, event_log: EventLog, count: int) -> Assessment:
    result = None
    for _ in range(count):
        result = monitor.assess(adapter.read())
        event_log.record(result.new_events)
    assert result is not None
    return result


def scripted(profile: dict, event_log: EventLog) -> None:
    workcell = Workcell(profile)
    adapter = SimulatorAdapter(workcell)
    monitor = Monitor(profile)

    def show(label: str, ticks: int):
        result = advance(adapter, monitor, event_log, ticks)
        print(f"\n### {label} ###")
        print(dashboard(profile, result, event_log))

    show("Normal workcell", 40)
    workcell.inject({"action": "overspeed", "joint": "shoulder"})
    show("Injected shoulder overspeed", 1)
    workcell.inject({"action": "restore"})
    show("Recovery begins", 1)
    show("Recovered joint", 60)
    workcell.inject({"action": "sensor", "sensor": "sensor_a"})
    show("Injected station sensor corruption", 13)
    workcell.inject({"action": "restore"})
    show("Recovered sensor", 70)
    workcell.inject({"action": "controller"})
    show("Controller heartbeat stopped", 10)
    workcell.inject({"action": "restore"})
    show("Recovered controller", 70)


def live(profile: dict, event_log: EventLog, queue: Path, interval: float, ticks: int, clear: bool) -> None:
    workcell = Workcell(profile)
    adapter = SimulatorAdapter(workcell)
    monitor = Monitor(profile)
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.touch(exist_ok=True)
    offset = queue.stat().st_size
    last_injection = None
    print(f"Injection console: python3 -m demo.inject --queue {queue}")
    try:
        for _ in range(ticks or 10**12):
            with queue.open(encoding="utf-8") as handle:
                handle.seek(offset)
                commands = handle.readlines()
                offset = handle.tell()
            for line in commands:
                try:
                    message = workcell.inject(json.loads(line))
                    last_injection = ("Faults cleared; trust recovering from new readings"
                                      if message == "Injected faults cleared" else message)
                except (ValueError, TypeError) as exc:
                    last_injection = f"Ignored command: {exc}"
            result = advance(adapter, monitor, event_log, 1)
            if clear:
                print("\033[2J\033[H", end="")
            print(dashboard(profile, result, event_log, last_injection), flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Independent early RobotShield demo")
    parser.add_argument("mode", nargs="?", choices=["demo", "live"], default="demo")
    parser.add_argument("--profile", type=Path, default=HERE / "cell.json")
    parser.add_argument("--events", type=Path, default=HERE / "events.jsonl")
    parser.add_argument("--queue", type=Path, default=HERE / "commands.jsonl")
    parser.add_argument("--interval", type=float, default=0.7)
    parser.add_argument("--ticks", type=int, default=0)
    parser.add_argument("--no-clear", action="store_true")
    args = parser.parse_args()
    profile = load_profile(args.profile)
    event_log = EventLog(args.events)
    if args.mode == "demo":
        scripted(profile, event_log)
    else:
        live(profile, event_log, args.queue, args.interval, args.ticks, not args.no_clear)


if __name__ == "__main__":
    main()
