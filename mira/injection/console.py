"""Run in a second terminal: python -m mira.injection.console."""
from __future__ import annotations

import argparse
import json
import os
import shlex
from pathlib import Path


def parse_command(line: str) -> dict[str, object]:
    words = shlex.split(line.lower())
    if not words:
        raise ValueError("Enter a command")
    if words[0] == "overspeed":
        return {"action": "overspeed", "joint": words[1] if len(words) > 1 else "shoulder",
                "multiplier": float(words[2]) if len(words) > 2 else 1.4}
    if words[0] == "sensor":
        return {"action": "sensor", "sensor": words[1] if len(words) > 1 else "station_a_sensor"}
    if words[0] in {"controller", "controller_loss"}:
        return {"action": "controller_loss"}
    if words[0] == "restore":
        return {"action": "restore"}
    raise ValueError("Commands: overspeed [joint] [multiplier], sensor [name], controller, restore, quit")


def enqueue(path: Path, command: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(command) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mira failure injection console")
    parser.add_argument("--queue", type=Path, default=Path("logs/commands.jsonl"))
    args = parser.parse_args()
    print("Mira injector. Commands: overspeed [joint] [multiplier], sensor [name], controller, restore, quit")
    while True:
        try:
            line = input("inject> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.lower() in {"quit", "exit"}:
            break
        try:
            command = parse_command(line)
            enqueue(args.queue, command)
            print(f"Queued: {command}")
        except ValueError as exc:
            print(f"Error: {exc}")


if __name__ == "__main__":
    main()
