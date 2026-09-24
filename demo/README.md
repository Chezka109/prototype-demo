# Early RobotShield demo

This folder is a separate, smaller first pass at the RobotShield idea. It uses only the Python standard library and imports nothing from the main `robotshield/` package. It keeps the essential path from simulated workcell state to rules, evidence, component trust, capability trust, operating mode, terminal output, and JSONL events.

Run the scripted sequence from the repository root:

```bash
python3 -m demo.main demo
```

For two terminal interaction:

```bash
# First terminal
python3 -m demo.main live

# Second terminal
python3 -m demo.inject
```

Injector commands: `overspeed shoulder 1.4`, `sensor sensor_a`, `controller`, and `restore`. The scripts use `demo/commands.jsonl` to pass commands and write `demo/events.jsonl` for evidence and transitions. The live dashboard shows the last applied injection. `restore` clears injected faults on the next tick; trust and the operating mode recover gradually as clean readings arrive. After controller loss, recovery to `NORMAL` may take about 40 ticks. Use `--no-clear --ticks 10` for a short readable run, or leave off `--ticks` to watch recovery.

The monitor uses a Markov prediction for component health, then a log likelihood contribution from continuous rule compliance, source agreement weighted by prior trust, and exponential telemetry freshness. It mixes the posterior into the trust estimate faster for degradation than recovery. Capability trust uses series and parallel reliability; hard safety conditions override availability. Settings and operating limits are in `cell.json`.

This is intentionally an exploratory version. It has a single workcell model and a compact monitor rather than the separate core modules in the main project. The numeric agreement helper is ready for a future second numeric measurement, while this first simulator compares categorical controller, camera, and station sensor observations. Trust calibration is illustrative and would need measured healthy and fault data for physical hardware.

Focused checks run with `python3 -m unittest discover -s demo -p 'test_*.py' -v`.
