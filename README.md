# Mira

Mira is a terminal-based industrial workcell integrity-monitoring prototype for a senior thesis. Its simulator produces controller, robot, sensor, and camera state. The core receives one normalized `RobotState` and independently evaluates that state against an external robot profile.

For a complete explanation of the architecture, formulas, implementation, limitations, and oral-defense questions, see [`TECHNICAL_GUIDE.md`](TECHNICAL_GUIDE.md). For the presentation storyboard and speaker notes, see [`SLIDE_DECK.md`](SLIDE_DECK.md).

Requires Python 3.10 or newer. No third party packages are needed.

## Run the demonstration

From this directory:

```bash
python3 -m mira.main demo
```

Use `--pause` to advance through the stages manually. The demo shows a normal baseline, shoulder overspeed, gradual recovery, Station A sensor corruption, controller communication loss, and final recovery. It writes structured events to `logs/events.jsonl`.

For a live dashboard, open two terminals:

```bash
# Terminal 1
python3 -m mira.main run

# Terminal 2
python3 -m mira.injection.console
```

Console commands are `overspeed [shoulder|elbow|wrist] [multiplier]`, `sensor [station_a_sensor|station_b_sensor]`, `controller`, `restore`, and `quit`. The injector appends commands to `logs/commands.jsonl`; the live process consumes new commands. Run both commands from the same directory or supply the same `--queue` path. The dashboard can run at a different speed with `--interval`, for a fixed number of ticks with `--ticks`, or without screen clearing with `--no-clear`.

Run tests with:

```bash
python3 -m unittest discover -s tests -v
```

## Architecture

| Layer | Modules | Purpose |
| --- | --- | --- |
| Profile | `profiles/test_robot.json`, `mira/config.py` | Rules, limits, freshness constants, trust settings, safety limits, capability dependencies, mode thresholds |
| Source and adapter | `mira/simulator/factory.py`, `mira/adapters/` | Process state machine and normalized snapshots |
| Injection | `mira/injection/` | Changes only simulated readings or update timing |
| Evidence | `mira/engine/rules.py`, `evidence.py` | Continuous envelopes, process order and commands, source consistency, telemetry freshness |
| Trust | `mira/engine/trust.py` | Stateful Bayesian component health estimation |
| Decisions | `capabilities.py`, `safety.py`, `modes.py`, `response.py` | Dependency reliability, hard interlocks, cell mode, recommendations |
| Output | `mira/ui.py`, `mira/events.py` | Terminal view and JSONL event records |

The dependency flow is `FactorySimulator → SimulatorAdapter → RobotState → Mira`. `Mira` imports no simulator, console, or transport module. A future hardware adapter must implement `RobotAdapter.read()` and return the same `RobotState` shape, including source timestamps in a shared monotonic time base.

## Trust model

For each component, `T = P(healthy | observations)` is updated once per snapshot.

1. A two state Markov prediction uses configured failure and repair transition probabilities: `p = T(1 - failure) + (1 - T)repair`.
2. Each evidence category contributes a calibrated log likelihood ratio `strength × (score - neutral_score)` to `log(p/(1-p))`. This is an exponential family observation model: evidence at the neutral score is uninformative, stronger compliance favors health, and stronger deviation favors fault. The strengths and neutral point are explicit calibration parameters in the profile, not hard coded deductions.
3. A logistic transform gives the Bayesian posterior. The estimator approaches that posterior using the configured degradation rate when evidence worsens trust and a smaller recovery rate when it improves trust. Repeated clean observations are needed for recovery.

Rule compliance is `exp(-lambda × normalized_excess)`. The profile also defines process phase order, matching controller commands, and phases where conveyor motion is permitted. The worst rule score for a component is used so a safe angle cannot hide an unsafe velocity. Freshness is `exp(-age/tau)`. Categorical agreement uses the profile's contradiction similarity; each source's agreement is weighted by the **previous** trust of the other sources. The prior snapshot avoids circular updates within one observation. `gaussian_similarity()` supports continuous cross source measurements in future adapters. The current simulator has categorical independent destination confirmation, so it does not invent a second numeric measurement source.

The model assumes conditionally independent rule, consistency, and freshness categories after grouping related rules. Its probabilities are prototype estimates: the evidence calibration should be fitted against measured fault and healthy data before physical deployment. The `Evidence` objects and `TrustEstimator` boundary allow another fusion implementation, including Dempster–Shafer, without changing adapters or capability logic.

Capabilities use series reliability for `all` dependencies and parallel reliability for each `any` group. Hard failed components have zero effective availability regardless of probabilistic trust; a redundant group remains usable if another source is available. The displayed system trust is the lowest capability score. Cell mode treats critical capabilities as decisive for shutdown while allowing isolated optional station failures to restrict the cell instead of stopping healthy critical motion. All thresholds and critical flags are in the profile.

Events record newly active violations, resolutions, and mode changes, including evidence, trust before and after, affected capabilities, and response. Failure injection contains no diagnoses; source disagreements and likely unreliable components are inferred from snapshots.

## Profile extension

The JSON profile can be replaced with another file via `--profile`. Add components with freshness settings, then add operating rules and capability dependencies. Rule kinds currently supported are `range` and `absolute_max`; add new rule evaluators in `engine/rules.py` as needed. Sensor station mappings and confirmation phase are profile data. The simulator itself is intentionally specific to the test workcell; the core remains profile driven.
