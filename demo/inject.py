"""Separate terminal for changing simulator inputs without setting conclusions."""
from __future__ import annotations

import argparse
import json
import os
import shlex
from pathlib import Path


def parse(line: str) -> dict:
    words = shlex.split(line.lower())
    if not words:
        raise ValueError("Enter a command")
    if words[0] == "overspeed":
        return {"action": "overspeed", "joint": words[1] if len(words) > 1 else "shoulder",
                "multiplier": float(words[2]) if len(words) > 2 else 1.4}
    if words[0] == "sensor":
        return {"action": "sensor", "sensor": words[1] if len(words) > 1 else "sensor_a"}
    if words[0] == "controller":
        return {"action": "controller"}
    if words[0] == "restore":
        return {"action": "restore"}
    raise ValueError("Use overspeed [joint] [multiplier], sensor [sensor_a|sensor_b], controller, restore, or quit")


def queue_command(path: Path, command: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(command) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, data)
    finally:
        os.close(descriptor)


def main() -> None:
    parser = argparse.ArgumentParser(description="Early demo fault injector")
    parser.add_argument("--queue", type=Path, default=Path(__file__).resolve().parent / "commands.jsonl")
    args = parser.parse_args()
    print("Commands: overspeed [joint] [multiplier], sensor [sensor_a|sensor_b], controller, restore, quit")
    while True:
        try:
            line = input("inject> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if line.lower() in {"quit", "exit"}:
            return
        try:
            command = parse(line)
            queue_command(args.queue, command)
            print("Queued", command)
        except ValueError as exc:
            print(exc)


if __name__ == "__main__":
    main()
