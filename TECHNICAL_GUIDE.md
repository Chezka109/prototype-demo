# Mira technical guide

This document is the detailed study guide for the prototype. It describes the current code exactly as implemented, distinguishes claims the prototype can and cannot support, and gives worked examples you can reproduce during a presentation.

## 1. One-sentence explanation

Mira is an independent, profile-driven runtime integrity monitor for an industrial robot workcell: it observes a normalized snapshot, scores rule compliance, telemetry freshness, and agreement among independent sources, estimates the health of each component over time, propagates those estimates to workcell capabilities, applies hard safety gates, and produces an operating mode, explanation, response, and audit events.

Mira does **not** control the robot, prove that it is safe, or identify every possible fault. The prototype recommends restrictions and stops; a real deployment would connect those outputs to a separately validated safety/control layer.

## 2. The problem it addresses

A controller can report a plausible command while a sensor is wrong, telemetry is stale, or actual motion violates an operating envelope. Looking at one signal independently is insufficient. Mira combines four questions:

1. Are measured values and process actions within the configured rules?
2. Is each source still producing recent data?
3. Do independent sources agree about the physical process?
4. Given the estimated component health, which higher-level functions are still dependable?

This is a runtime monitor, not a one-time validator. Its state remembers prior trust, so one bad observation can lower trust quickly while recovery requires sustained clean observations.

## 3. End-to-end data flow

```text
profiles/test_robot.json
          │ limits, timeouts, weights, dependencies, thresholds
          ▼
FactorySimulator ──► SimulatorAdapter ──► RobotState
       ▲                                      │
       │ injected measurement/timing faults   ▼
injection console                     Mira.assess(state)
                                               │
                   ┌───────────────────────────┼────────────────────────┐
                   ▼                           ▼                        ▼
          rules/process rules       freshness/consistency      hard safety checks
                   └───────────────────────────┬────────────────────────┘
                                               ▼
                                      component trust update
                                               ▼
                                      capability reliability
                                               ▼
                                    mode + likely source + response
                                               ▼
                                  terminal dashboard + JSONL events
```

The architectural boundary is `RobotState`. The monitoring engine imports neither the simulator nor the injector. A physical adapter can replace the simulator as long as it supplies the same normalized snapshot and trustworthy source timestamps.

## 4. Snapshot and result models

`RobotState` is an immutable dataclass containing:

- simulation/monotonic `time`;
- current process phase and part identifier;
- expected, controller-reported, and camera-observed destinations;
- controller command and per-joint commanded velocities;
- measured joint angles and velocities;
- conveyor speed and gripper state;
- station sensor booleans;
- one last-update timestamp per component;
- an emergency-stop flag.

`Assessment` is the immutable output containing:

- the original state;
- trust for every component;
- trust for every capability;
- the cell mode and system-trust indicator;
- active violations;
- components ranked from most suspicious to least suspicious;
- a recommended response.

`Evidence` is a normalized score in `[0, 1]` attached to a component and one of three categories: `rule`, `freshness`, or `consistency`. `Violation` is a human- and machine-readable finding. Evidence affects trust every tick; violations exist only when an explicit condition is broken.

## 5. Profile: what is configuration rather than code

`profiles/test_robot.json` defines the monitored cell. The main profile contains nine components:

- controller, camera;
- shoulder, elbow, wrist;
- gripper, conveyor;
- station A and station B sensors.

It also defines:

- normal and physical joint-angle limits;
- measured-velocity and commanded-velocity limits;
- conveyor maximum speed;
- freshness decay constants and timeouts;
- process phase order and valid command per phase;
- source-contradiction similarity;
- trust-model transition rates, evidence strengths, and smoothing rates;
- capabilities, their dependencies, redundancy, and criticality;
- mode thresholds.

The benefit is separation of mechanism from policy: changing a limit or dependency normally means changing the profile rather than the engine. `config.py` validates structural and numerical invariants before the monitor starts.

## 6. Evidence formulas

### 6.1 Continuous rule compliance

For a range `[L, U]` and observed value `x`:

```text
distance = max(L - x, 0, x - U)
scale    = max(|L|, |U|, 1)
excess   = distance / scale
score    = exp(-lambda × excess)
```

For an absolute maximum `M`:

```text
distance = max(0, |x| - M)
excess   = distance / M
score    = exp(-lambda × excess)
```

Inside the allowed envelope, excess is zero and the score is exactly `1`. Outside it, the score decays exponentially. Larger `lambda` makes the penalty steeper.

Worked overspeed example: the shoulder limit is `60°/s`, the injected velocity is `84°/s`, and `lambda = 4`.

```text
distance = 84 - 60 = 24
excess   = 24 / 60 = 0.4
score    = exp(-4 × 0.4) = exp(-1.6) ≈ 0.2019
```

The engine evaluates angle, velocity, and conveyor rules. If a component has several rule scores in one tick, the trust model uses the **minimum**, preventing a safe angle from averaging away an unsafe velocity.

### 6.2 Process-rule evidence

The process engine checks:

- the phase is known;
- the phase is either unchanged or the next phase in the configured cyclic order;
- a fresh controller command matches the phase;
- the conveyor is stopped, within tolerance, in phases where motion is not allowed.

An unknown phase, phase jump, or wrong fresh command receives the configured contradiction score `0.02`. The conveyor-stop rule uses the same exponential form as continuous rules:

```text
excess = max(0, |speed| - stop_tolerance) / conveyor_max_speed
score  = exp(-stop_lambda × excess)
```

The controller command is checked only when the controller timestamp equals the snapshot time. A stale retained command is handled by freshness evidence instead of being counted again as a wrong-command observation.

### 6.3 Telemetry freshness

For data age `a` and component time constant `tau`:

```text
freshness = exp(-a / tau)
```

At age zero the score is `1`. At age `tau` it is about `0.368`; exponential decay never becomes exactly zero. A normal stale-telemetry violation begins only when `age > timeout`. The controller also has a deterministic hard timeout at `age > 8s`.

Worked controller example: with `tau = 2.5s` and age `4s`:

```text
freshness = exp(-4 / 2.5) = exp(-1.6) ≈ 0.2019
```

Because the normal controller timeout is `3s`, the same observation also creates `controller_stale`. At more than `8s`, it creates `controller_hard_timeout` and hard-gates controller-dependent capabilities.

### 6.4 Continuous similarity helper

The reusable Gaussian similarity helper is:

```text
similarity(a, b) = exp(-(a - b)² / (2 sigma²))
```

For `a = 0`, `b = 2`, and `sigma = 2`, the result is `exp(-0.5) ≈ 0.6065`. The current simulator does not have two genuinely independent numeric measurements, so this helper is tested but not used in the current assessment path. That avoids pretending that two derived values are independent sensors.

### 6.5 Categorical cross-source consistency

Consistency is evaluated only in the `CONFIRMING` phase. For each station, three sources vote on the proposition “the part is at this station”:

- controller destination;
- camera destination;
- that station's presence sensor.

Two matching values have similarity `1`; contradictory values have similarity `c = 0.02`. A source's agreement score is weighted by the **previous tick's** trust of the other sources:

```text
agreement_i = sum(T_j(previous) × similarity(i, j)) / sum(T_j(previous)), for j ≠ i
```

Using previous trust avoids a circular calculation in which this tick's consistency changes the weights used to calculate itself.

Example: controller and camera vote `True`; the station sensor votes `False`; all prior trusts are `0.98`.

```text
sensor agreement     = (0.98×0.02 + 0.98×0.02) / 1.96 = 0.02
controller agreement = (0.98×1.00 + 0.98×0.02) / 1.96 = 0.51
camera agreement     = 0.51
```

The unique dissenter is named in the violation. Controller and camera consistency scores are averaged across the two station propositions; the sensor participates only in its own station proposition.

## 7. Component trust model

For component `i`, the stored value `T_i` is intended to represent confidence that the component is healthy. Every snapshot applies four steps.

### 7.1 Markov prediction

Let `f` be the healthy-to-failed transition probability and `r` the failed-to-healthy repair transition probability:

```text
p = T_previous × (1 - f) + (1 - T_previous) × r
```

With `T_previous = 0.99`, `f = 0.006`, and `r = 0.025`:

```text
p = 0.99×0.994 + 0.01×0.025 = 0.98431
```

This prevents certainty from remaining permanently fixed and allows some recovery probability even before evidence is applied.

### 7.2 Convert to log odds

```text
logit(p) = ln(p / (1 - p))
```

The code clamps `p` to `[10⁻⁹, 1 - 10⁻⁹]` before this operation for numerical stability.

### 7.3 Add evidence

For each evidence category `k`:

```text
LLR_k = strength_k × (combined_score_k - neutral_score)
posterior_log_odds = logit(p) + sum(LLR_k)
posterior = sigmoid(posterior_log_odds)
sigmoid(z) = 1 / (1 + exp(-z))
```

The neutral score is `0.90`. Therefore a category score above `0.90` favors health, a score below it favors failure, and exactly `0.90` adds no evidence. Strengths are `8` for rules and `6` each for consistency and freshness.

Category combination is intentional:

- `rule`: minimum score, a conservative worst-rule policy;
- `consistency`: arithmetic mean;
- `freshness`: arithmetic mean.

The code assumes categories are conditionally independent after this grouping. This is a modeling assumption, not a proven property of the workcell.

### 7.4 Asymmetric temporal smoothing

The posterior is not stored directly:

```text
T_new = T_previous + alpha × (posterior - T_previous)
```

`alpha = 0.85` when trust is falling and `0.15` when it is rising. Bad evidence therefore changes the displayed estimate quickly, while recovery requires repeated clean observations. This hysteresis prevents one good tick from immediately erasing a fault history.

Strictly speaking, the Markov prediction and log-odds update are Bayesian-inspired, but the linear evidence-to-log-likelihood mapping and the final smoothing are calibration choices. Until weights are fitted to labeled real data, trust should be described as an interpretable prototype confidence score—not a certified physical probability.

## 8. Hard safety and the probabilistic layer

Hard safety is deliberately separate from trust. It checks:

- emergency stop;
- measured joint angle outside the physical hard range;
- commanded velocity above the command limit;
- any configured hard telemetry timeout.

A hard failure forces the affected component's **effective** trust to zero for capability calculation, no matter what its historical probabilistic trust says. Emergency stop gates every capability. The displayed component trust still shows the estimator's value; this is useful diagnostically but can surprise an audience, so explain that capability gating overrides it.

The prototype does not claim software monitoring replaces certified physical interlocks. In a real cell, emergency stops, limit switches, safe torque off, and other safety functions remain independent and fail-safe.

## 9. Capability reliability

A component is a source or device; a capability is a function the cell performs. This distinction localizes consequences. For all required components (“series” reliability):

```text
R_series = product(T_i)
```

Every required dependency must work, so any weak dependency lowers the capability.

For each redundant `any` group (“parallel” reliability):

```text
R_any = 1 - product(1 - T_i)
```

The group works if at least one alternate works. With several `any` groups, their reliabilities are multiplied. Overall:

```text
R_capability = R_series × product(R_any_group)
```

If a capability is deterministically gated, its score is exactly zero regardless of this formula.

Current capabilities:

| Capability | Required dependencies | Redundancy | Critical? |
| --- | --- | --- | --- |
| `pick_and_place` | controller, 3 joints, gripper, camera | none | yes |
| `station_a` | controller, station A sensor, camera, conveyor | none | no |
| `station_b` | controller, station B sensor, camera, conveyor | none | no |
| `conveyor_operation` | controller, conveyor | none | no |
| `placement_confirmation` | controller | camera **or** either station sensor | no |

Series and parallel formulas assume component failures are independent. Shared power, networking, environment, or common software can violate that assumption and should be modeled explicitly in a production system.

## 10. Operating mode and system trust

Per-score thresholds are:

| Score | Label |
| --- | --- |
| `score >= 0.90` | NORMAL |
| `0.65 <= score < 0.90` | DEGRADED |
| `0.40 <= score < 0.65` | RESTRICTED |
| `score < 0.40` | DISABLED |

Mode selection treats critical and optional capabilities differently:

1. Find the worst critical capability and map it to a mode.
2. If it is `DISABLED`, the cell mode is `DISABLED`.
3. Otherwise inspect the worst optional capability.
4. Optional degradation can degrade or restrict the cell, but an isolated optional failure cannot make healthy critical motion globally `DISABLED`; optional `DISABLED` maps to cell `RESTRICTED`.

`system_trust` is always the minimum of **all** capability scores. Consequently, the dashboard can show `system trust = 0` and cell mode `RESTRICTED` when one optional station is unavailable but critical pick-and-place remains usable. That is intentional: the number is a conservative weakest-capability indicator, while mode is an operational policy.

## 11. Likely source, response, and events

Likely-unreliable components are the union of:

- every component named by an active violation;
- every component whose trust is below the normal threshold.

They are sorted by ascending trust and then name. This is a ranking heuristic, not a causal proof.

Responses prioritize:

1. emergency stop;
2. other hard-safety violations;
3. disable/restrict affected capabilities and identify likely sources;
4. continued limitation during trust recovery;
5. normal monitoring.

The event logger emits JSON Lines records when:

- a violation first becomes active;
- an active violation resolves;
- mode changes because of continuing trust degradation or recovery without a newly activated violation.

Every record includes UTC timestamp, UUID, simulation time, type, components, evidence, trust before/after, affected capabilities, mode before/after, and recommendation. Repeated active violations are not logged every tick, which controls noise.

## 12. Simulator and fault injection

The deterministic simulator advances one second per call through five phases:

```text
ARRIVAL → CLASSIFIED → CONVEYING → MOVING → CONFIRMING → repeat
```

Destinations alternate A/B for new parts. Each phase has fixed joint motion, conveyor speed, gripper state, and controller command. This makes classroom runs reproducible.

Fault injection modifies raw state only:

- `overspeed`: raises one measured joint velocity above its profile limit;
- `sensor`: flips one station sensor during confirmation;
- `controller`: stops controller updates, leaving its timestamp and last values stale;
- `restore`: clears injected faults.

The injector never tells Mira the diagnosis. This separation is important: the monitor must infer the issue from the same snapshot interface a physical adapter would provide.

The live console appends one JSON object per line to a queue file. The monitor remembers a byte offset and consumes only newly appended commands. This is adequate for a local prototype, not a production command bus with authentication, delivery guarantees, or concurrency control.

## 13. Main assessment algorithm, in code order

`Mira.assess(state)` performs exactly this sequence:

1. Copy component trust as `before`.
2. Evaluate numeric operating rules.
3. Evaluate process sequence, command, and conveyor rules.
4. Evaluate freshness for every component.
5. Evaluate confirmation-phase source consistency using `before` as weights.
6. Evaluate hard safety and determine gates.
7. Concatenate all violations.
8. Update probabilistic component trust from non-hard evidence.
9. Replace hard-failed components with zero only for capability calculation.
10. Calculate capability scores and apply capability gates.
11. Select mode and system trust.
12. Rank suspicious components.
13. Generate a response.
14. Construct the immutable assessment.
15. Record activation, resolution, and mode-transition events.
16. Save the current process phase for the next transition check.

Order matters because the monitor is stateful. Calling `assess` on snapshots out of order changes phase validation and trust history.

## 14. File-by-file map

### Main implementation

| File | Responsibility |
| --- | --- |
| `mira/__init__.py` | Marks the directory as a Python package; currently intentionally empty. |
| `mira/models.py` | Immutable transport-neutral inputs and outputs: `JointState`, `RobotState`, `Evidence`, `Violation`, `Assessment`. |
| `mira/config.py` | Loads JSON and rejects invalid component references, limits, timeouts, phase maps, thresholds, and trust settings. |
| `mira/main.py` | CLI entry point; wires profile, simulator, adapter, monitor, logger, live queue, and scripted demo. |
| `mira/ui.py` | Converts one assessment plus recent events into the terminal dashboard. |
| `mira/events.py` | Creates append-only JSONL audit records and keeps a small in-memory recent-event deque. |
| `mira/adapters/__init__.py` | Adapter subpackage marker. |
| `mira/adapters/base.py` | `RobotAdapter` protocol: any source must implement `read() -> RobotState`. |
| `mira/adapters/simulator.py` | Thin adapter delegating `read()` to the simulator's `step()`. |
| `mira/simulator/__init__.py` | Simulator subpackage marker. |
| `mira/simulator/factory.py` | Deterministic five-phase workcell and persistent fault-state generation. |
| `mira/injection/__init__.py` | Injection subpackage marker. |
| `mira/injection/failures.py` | Validates and applies injection commands to simulator state only. |
| `mira/injection/console.py` | Parses interactive commands and safely appends JSONL queue entries. |
| `mira/engine/__init__.py` | Engine subpackage marker. |
| `mira/engine/core.py` | Orchestrates the full assessment and event lifecycle; exposes class `Mira`. |
| `mira/engine/rules.py` | Numeric-envelope and process-rule evidence/violations. |
| `mira/engine/evidence.py` | Freshness, categorical agreement, and Gaussian similarity. |
| `mira/engine/trust.py` | Stateful Markov/log-odds component-health estimator and asymmetric smoothing. |
| `mira/engine/safety.py` | Deterministic emergency-stop, physical-limit, command-limit, and hard-timeout checks. |
| `mira/engine/capabilities.py` | Series/parallel reliability, dependency impact, and hard gating. |
| `mira/engine/modes.py` | Threshold mapping and critical-versus-optional operating policy. |
| `mira/engine/response.py` | Human-readable recommended actions from violations and capability impact. |
| `profiles/test_robot.json` | All workcell-specific policy and calibration for the main prototype. |
| `tests/test_mira.py` | Eleven focused tests covering configuration, evidence, trust, capabilities, safety, mode policy, inference independence, recovery, and events. |

### Documentation and repository support

| File | Responsibility |
| --- | --- |
| `README.md` | Quick start, architecture summary, trust overview, and extension notes. |
| `MIGRATION.md` | Maps simulated inputs to Raspberry Pi/OpenPLC/ESP32/camera sources and lists deployment checks. |
| `TECHNICAL_GUIDE.md` | This deep technical and oral-defense guide. |
| `SLIDE_DECK.md` | High-level presentation storyboard and speaker notes. |
| `.gitignore` | Excludes bytecode and generated JSONL logs. |

### Legacy `demo/` implementation

The `demo/` folder is an older, independent first pass. It is not imported by the main `mira/` package.

| File | Responsibility |
| --- | --- |
| `demo/cell.json` | Older profile schema (`sources`, `requires`, `either`, and differently named trust keys). |
| `demo/simulator.py` | Older `Snapshot`, adapter protocol, deterministic workcell, and built-in injection method. |
| `demo/mira.py` | Monolithic early monitor containing evidence, trust, safety, capabilities, mode, response, and event creation. |
| `demo/main.py` | Older dashboard, JSONL event writer, scripted/live runners, and CLI. |
| `demo/inject.py` | Older interactive queue writer. |
| `demo/test_demo.py` | Five integration-oriented legacy tests. |
| `demo/README.md` | Legacy demo instructions and boundary explanation. |
| `demo/__init__.py` | Package marker. |

For the presentation, emphasize the modular main implementation. Describe `demo/` as preserved development history unless you are specifically asked about code evolution.

## 15. Demonstration story

The scripted demo intentionally tells a progression:

1. **Normal baseline:** 40 clean ticks establish stable trust.
2. **Shoulder overspeed:** a measured velocity violates the operating rule; shoulder trust and dependent pick-and-place reliability fall.
3. **Recovery:** the violation disappears immediately after restore, but trust rises slowly over clean ticks.
4. **Station A corruption:** controller and camera agree while the station A sensor uniquely dissents; station A is localized while unrelated station B remains healthier.
5. **Controller loss:** the controller timestamp stops advancing; freshness decays, then a hard timeout gates all current capabilities because every one requires the controller.
6. **Final recovery:** fresh observations resume and probabilistic trust rebuilds gradually.

The important claim is not that the injector “causes an alert.” The injector only alters readings or timing; the engine sees no injection metadata and independently reaches its assessment.

## 16. Current limitations and honest answers

- **Not calibrated on real fault data.** Weights, transitions, time constants, and thresholds are explicit prototype parameters. Production values require labeled healthy/fault datasets, sensitivity analysis, and validation.
- **No formal safety certification.** This is a monitoring and decision-support prototype, not a replacement for certified safety hardware or a safety PLC.
- **Conditional-independence assumptions.** Evidence categories and reliability products may double-count correlated causes.
- **Limited fault taxonomy.** The main simulator covers overspeed, one corrupt station sensor, controller staleness, hard angle/command conditions, and emergency stop. It does not model network jitter, drifting sensors, intermittent faults, collision forces, power loss, or adversarial inputs.
- **Consistency is only categorical today.** Gaussian numeric similarity exists but is not wired in because the simulator lacks an independent numeric source.
- **No command-versus-measurement residual.** Measured velocity is checked against its operating maximum, and commanded velocity against its command maximum; their difference is not currently modeled.
- **Some fields are lightly monitored.** Gripper state, current part, and expected destination appear in the snapshot, but have no dedicated behavior rule in the current profile/engine.
- **Simulator phases are hard-coded.** The engine phase rules are profile-driven, but `FactorySimulator.PHASES` and its nominal motion table are specific to this test cell.
- **Stateful and single-threaded.** `Mira` assumes ordered snapshots and is not designed for concurrent calls.
- **Local file queue only.** It lacks authentication, acknowledgements, schema versioning, and robust inter-process delivery.
- **Profile validation is useful but not exhaustive.** A production schema validator should verify every key/type and reject non-monotonic or future timestamps.
- **System trust and mode differ by design.** The minimum capability score can be zero while mode remains restricted if only an optional capability failed.

These limitations are strengths in a defense when stated clearly: the architecture isolates the pieces that must later be calibrated, replaced, or certified.

## 17. Likely questions and strong answers

**Why not use simple binary alarms?**  
Hard safety still uses binary gates. Probabilistic trust adds persistence, source quality, graceful degradation, redundancy, and recovery history for conditions that are uncertain rather than immediately catastrophic.

**Is the trust score truly a probability?**  
It is probability-shaped and uses a two-state Markov/log-odds update, but the likelihood mapping and smoothing are hand-calibrated. I present it as an interpretable confidence estimate until real data are used for calibration and reliability testing.

**Why log odds?**  
Independent likelihood evidence adds naturally in log-odds space, avoiding repeated probability multiplication and keeping the result within `[0,1]` after the sigmoid.

**Why is bad evidence faster than recovery?**  
Safety-oriented monitoring should react quickly to risk but require sustained clean data before restoring confidence. The profile makes both rates explicit.

**How do you avoid blaming all sources when they disagree?**  
Each source is scored against the others, weighted by their prior trust. A unique dissenter gets the lowest score. The output is still a ranked hypothesis, not causal certainty.

**Why use the previous trust for agreement weights?**  
Using the current posterior would create a circular dependency inside one observation. The previous snapshot is a fixed prior for this tick.

**What happens if two bad sensors agree against one good source?**  
The majority can mislead the current consistency model, especially with equal prior trust. Diversity, provenance, correlated-failure modeling, and additional physical constraints are needed for Byzantine or common-mode faults.

**Why multiply component trust for capabilities?**  
For an all-required dependency, the capability succeeds only when every dependency succeeds; under independence that is a product. Redundant alternatives use the complement of all alternatives failing.

**Why can low component scores make a capability much lower?**  
Series reliability compounds risk. Six components at `0.99` produce about `0.99⁶ = 0.941`, not `0.99`. This is mathematically consistent but makes calibration and dependency modeling important.

**What is the difference between a soft rule and a hard safety limit?**  
A soft operating envelope supplies graded evidence and lowers trust. A hard limit deterministically gates affected capabilities immediately, regardless of historical trust.

**Can Mira stop the robot?**  
The prototype produces a mode and recommendation; it does not actuate hardware. A physical deployment would map validated outputs to a safety/control interface without replacing hardware interlocks.

**How would this move to real hardware?**  
Keep the model, engine, profile boundary, capability policy, events, and UI. Replace the simulator adapter with source adapters for OpenPLC/Modbus, motor feedback, ESP32 sensors, and camera vision; normalize units and maintain one monotonic timestamp domain.

**How is it tested?**  
The main suite has eleven tests for formulas and end-to-end behavior; the legacy demo has five more. They verify detection without diagnostic leakage from the injector, gradual recovery, source localization, hard gating, redundancy, thresholds, and event fields.

**What would you validate next?**  
Collect labeled normal and fault traces; fit/calibrate likelihood strengths and transitions; measure false-alarm and detection-delay tradeoffs; add correlated/common-cause models; replay timestamp jitter and packet loss; validate adapters; and test fail-safe integration on hardware-in-the-loop before controlling a physical cell.

## 18. Commands to know

```bash
# Reproducible main demonstration
python3 -m mira.main demo

# Pause between demonstration stages
python3 -m mira.main demo --pause

# Live dashboard
python3 -m mira.main run

# In another terminal, inject faults
python3 -m mira.injection.console

# Main tests
python3 -m unittest discover -s tests -v

# Legacy demo tests
python3 -m unittest discover -s demo -p 'test_*.py' -v
```

Useful live commands are `overspeed shoulder 1.4`, `sensor station_a_sensor`, `controller`, and `restore`.

## 19. Thirty-second and two-minute explanations

### Thirty seconds

“Mira is an independent runtime integrity monitor for a robot workcell. It reads a normalized snapshot from controllers, joints, sensors, and a camera; checks operating rules, data freshness, and agreement between independent sources; then maintains health confidence for each component. It propagates that confidence into functional capabilities such as pick-and-place and station operation, while hard safety conditions bypass probability and gate functions immediately. The output is an explainable mode, likely source, recommended response, and audit log.”

### Two minutes

“The key design choice is separating observation from control and fault injection. The simulator or a future hardware adapter emits a `RobotState`; Mira has no knowledge of how faults were injected. Numeric and process rules produce scores between zero and one, freshness decays exponentially with telemetry age, and independent categorical sources vote during placement confirmation. A two-state Markov prediction carries health history forward, evidence is added in log-odds space, and asymmetric smoothing makes degradation fast and recovery deliberately slow. Component confidence is then mapped to capabilities using series reliability for required dependencies and parallel reliability for redundant alternatives. Deterministic conditions—emergency stop, physical angle limits, impossible commands, and hard controller timeout—override probabilistic confidence and gate affected capabilities. Finally, policy distinguishes a critical pick-and-place failure from an isolated optional station failure, so the cell can degrade gracefully instead of always making an all-or-nothing decision. The current values are prototype calibrations, so the contribution is the explainable architecture and testable inference path, not a claim of certification.”
