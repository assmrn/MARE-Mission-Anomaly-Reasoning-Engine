# MARE · Mission Anomaly Reasoning Engine

**Advisory prototype. Not for flight-safety use.** MARE is an adapter-based,
deterministic telemetry monitor. It reads a single MAVLink source or replays
a log. Five rules combine phase-aware statistical residuals, empirical limits
and explicit UNKNOWN states. A residual is evidence of disagreement with a
baseline. It cannot establish root cause, airworthiness or a fault probability.

The CLI is non-actuating. The separate local PX4 SITL console offers
safety-gated simulator commands and a constrained AI explanation layer.
The bridge renders verified observations locally. Gemini can select an
explanation topic. Its text never becomes telemetry or a control instruction.
The [public console](https://assmrn.github.io/MARE-Mission-Anomaly-Reasoning-Engine/)
supports offline drafts, synthetic CSV replay and paired read-only viewing.

**Next research milestone** is domain-independent, physics-informed fault
isolation for simulated rocket propulsion telemetry. Pressure, flow, valve
state, thermal dynamics, operating regimes and conservation residuals need a
separate signal contract, models and independent validation. The present
schema, phases, rules and UI are aircraft-specific. No rocket dataset or
rocket performance result is included.

Start with [tested and untested targets](SUPPORTED_HARDWARE.md).
Physical controllers have not been validated here. DJI and other
non-MAVLink drones are unsupported.

## Install

Use Python 3.12–3.14 for the console. The wheel and image names below describe the
v0.1.0 release workflow. Build locally to test this revision. Existing release tags can contain older code.

### 1. pip

Download the wheel from a release or use the local build.

```sh
python -m pip install ./mare_telemetry-0.1.0-py3-none-any.whl
mare --help
```

### 2. Docker

From the source root, build locally and try the included dataset.

```sh
docker build -t mare:local .
docker run --rm mare:local doctor --url /opt/mare/samples/nominal.csv
```

After publication and with package access, use the tagged image.

```sh
docker run --rm ghcr.io/assmrn/mare-mission-anomaly-reasoning-engine:v0.1.0
```

For persistent profiles use a named volume mounted at /data. The process
runs as UID 10001. For local SITL on Linux, use host networking only
on an isolated machine. With a routed UDP connection ensure the port
and destination are reachable from the container.

### 3. Clone and run

Clone the repository. With
the standalone source bundle, start in its extracted root instead.

```sh
git clone https://github.com/assmrn/MARE-Mission-Anomaly-Reasoning-Engine.git
cd MARE-Mission-Anomaly-Reasoning-Engine
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
mare --help
```

## Local PX4 SITL console

From the repository root in the same WSL distribution as PX4 SITL, run
`python3 docs/mare-px4.zip --state .mare` and open [localhost](http://localhost:8765/).
The separate [GitHub Pages viewer](https://assmrn.github.io/MARE-Mission-Anomaly-Reasoning-Engine/)
supports offline replay and paired read-only monitoring. The local console adds live
diagnostics, baseline recording, mission planning, flight history, optional
Gazebo RGB/depth, weather and explanatory Copilot. Missing current or RPM
stays unknown. Weather and optional Gemini use external services.

Use the [build and flight verification guide](SITL.md) for the separate
Mission Ops Console and Python ZIP. The default session is read-only.
Only the local simulator bridge with explicit opt-in, a private bearer
and an unlocked operator lease can send flight commands. Never forward
a physical vehicle to this bridge. Hosted pairing remains read-only.
The GitHub Pages demo, CLI wheel and monitor container do not grant control.

## No hardware required

From the source root or extracted release replay archive, run the following.

```sh
mare doctor --url samples/nominal.csv --state .mare/demo
mare calibrate --url samples/nominal.csv --state .mare/demo
mare connect --url samples/faulted.csv --state .mare/demo --dashboard .mare/demo/status.html
mare calibrate --url samples/hexa.csv --state .mare/hexa
```

Open the local HTML file in a browser. It refreshes while the monitor
writes snapshots. Replay runs as fast as possible, so the HTML file shows
the final snapshot after replay. Redirect stdout to a JSONL file to retain
every event. The synthetic fixture changes motor 3 and vibration at 2.4 s,
then voltage and charge at 7.2 s. See [fixture notes](samples/README.md).
Use a separate state directory for each vehicle, sensor layout and data
source. Keep the generated folder private.

## 60-second PX4 SITL quickstart

Prerequisites are an installed CLI and a running PX4 SITL session
sending MAVLink to UDP 14540. Stop any competing listener on this port.
From an isolated host, run

```sh
mare doctor --url udp://:14540 --state .mare/sitl
mare connect --url udp://:14540 --state .mare/sitl --dashboard .mare/sitl/status.html
```

The first command prints observed messages, missing channels and the YAML
profile. The second writes JSON lines until Ctrl+C. Open the status file
locally. A blank UDP host binds to IPv4 loopback (`127.0.0.1`). Explicit
wildcards such as `0.0.0.0` and `0`, names resolving to an IPv4 wildcard,
and IPv6 literals are rejected. For a trusted external telemetry source,
specify the receiving IPv4 interface address and restrict inbound traffic
with the host firewall. Each heartbeat
and observation window defaults to five seconds. Increase `--timeout` on
slow links. A missing heartbeat fails the command. Reconnect after a
transport interruption or after enabling additional streams.

## Connect to a real flight controller

**Untested on physical hardware. Bench use only.** Secure the vehicle,
remove propellers, prevent arming, follow the manufacturer's power and
connection procedures and check the configured serial baud rate. Never
test failures on a real aircraft. Do not share a command link with an
untrusted party. Check rate and bandwidth impact before connecting.
The CLI does not arm, send setpoints or write parameters. Discovery sends
version and parameter requests and changes requested streaming intervals.
A strictly receive-only environment should use recorded logs.

```sh
mare doctor --url serial:///dev/ttyUSB0:57600 --state .mare/bench
mare connect --url serial:///dev/ttyUSB0:57600 --state .mare/bench
mare connect --url tcp://host:5760 --state .mare/tcp
```

Replace the TCP hostname, serial path and baud with the actual endpoint.
Use a dedicated port and the least OS privileges needed. Do not run as
root to fix serial permissions. See [security policy](SECURITY.md).
The CLI starts no HTTP service. [The optional simulator service](SITL.md)
shares one command router with the ZIP and is excluded from the monitor wheel.

## Discovery and editable VehicleProfile

The first supported component-1 HEARTBEAT selects the PX4 or ArduPilot
adapter. The monitor requests AUTOPILOT_VERSION and selected PARAM_VALUE
responses using PARAM_REQUEST_READ. MAV_CMD_SET_MESSAGE_INTERVAL requests
telemetry rates. Only messages observed in the window and usable decoded
channels count. A successful request alone does not enable a rule.

PX4 probes SYS_AUTOSTART, CA_AIRFRAME, CA_ROTOR_COUNT and BAT1_N_CELLS.
ArduPilot probes FRAME_CLASS, FRAME_TYPE, BATT_MONITOR and SERVO1_FUNCTION
through SERVO16_FUNCTION. A known MAV_TYPE provides a motor-count estimate
when configuration is unavailable. Check the mapping manually. Battery
chemistry comes from BATTERY_STATUS.type when known. BATT_MONITOR selects
a monitor type and cannot establish chemistry. A single pack voltage
never establishes the cell count. No universal chemistry parameter is
assumed. The primary battery ID is 0.

Edit vehicle.yaml in the selected state directory. Set both fields, for example

```yaml
battery_cells:
  value: 6
  origin: USER_SET
chemistry:
  value: LIPO
  origin: USER_SET
```

DETECTED means derived from observed messages or log metadata.
DEFAULT_UNVERIFIED is a missing or unverified value, normally null.
USER_SET survives rediscovery. Remove the override by changing its origin
to DEFAULT_UNVERIFIED. Channel overrides may restrict capabilities but
cannot create data. Use a separate folder if the device UID differs.
Identity checks cannot reliably distinguish identical vehicles without UIDs.

The schema uses discharge current in amperes, volts, percentage points,
seconds, an indexed RPM tuple and normalized demand. The PX4
[VIBRATION stream](https://github.com/PX4/PX4-Autopilot/blob/935addf1d6bec6e955b155494a52e7eb4b750eb3/src/modules/mavlink/streams/VIBRATION.hpp)
carries separate coning (X, rad²), gyro vibration (Y, rad/s) and accelerometer
vibration (Z, m/s²) metrics. Only Z feeds the PX4 acceleration rule.
Version 2 baselines invalidate earlier mixed-unit fits. Recalibrate before use. Missing or stale samples are unavailable. Live timestamps
use local monotonic reception time. Ordinary inputs expire after 1.5 seconds,
phase after 3 seconds and all measurements after 3 seconds without heartbeat.
This is a monitoring heuristic. It cannot detect all frozen onboard sensors.

## Calibration

Supply one to three nominal flights from the same configuration. Repeat
`--url` once per flight in one invocation. Each live URL records a bounded
window of the specified duration. The user must supply separately verified
nominal flight segments. No CLI monitoring command launches a mission or validates that
a recording was nominal. Prefer replays for multiple flights.

```sh
mare calibrate --url flight1.ulg --url flight2.ulg --state .mare/logs
mare doctor --url flight.bin --state .mare/dataflash
mare calibrate --url udp://:14540 --duration 90 --state .mare/sitl
```

Successful calibration writes nominal-N.jsonl snapshots and baselines.yaml.
A new calibration replaces the previous fit. Each threshold has a UTC date
and sample count. Use strictly increasing timestamps. Repeated source times
do not add evidence. Each per-flight phase and metric must span at least 1.5 s.
GROUND and UNKNOWN do not train models. Ten usable samples per phase and
metric are required. This minimum and all numerical defaults are prototype
heuristics, without validated safety margins.

| Rule | Inputs and behavior |
|---|---|
| Charge | Warn at or below 25% reported charge, independent of calibration. |
| Power | Use voltage × discharge current only from the same source within 250 ms. Flag above the phase envelope. In takeoff, flight, hover or climb, ≤0.1 A with synchronous demand ≥25% is a plausibility alert even without a fit. Check sensor validity before interpreting delivery. |
| Sag | Linear voltage versus current fit with at least 1 A span and negative slope. Flag unusually low voltage within the fitted current range. SOC changes can confound the fit. |
| Propulsion | Per-index RPM versus aligned per-actuator commands or a separately fitted collective proxy, positive slope and at least 0.1 command span. Require all configured motors and stay inside the training range. A collective proxy cannot isolate a specific failed motor. |
| Vibration | One-second trailing RMS of the reported acceleration metric with at least two distinct readings. Different sensors and filters require separate fits. |

The upper envelope is median plus the larger of four scaled median absolute
deviations (scale 1.4826) and a floor of 1 W or 0.05 m/s². Fits use the
same envelope on absolute residuals with floors of 0.05 V or 100 RPM.
The UI shows **uncalibrated: using conservative defaults** until a matching
phase model is available. Charge and low-current plausibility operate without fits.
Unsupported rules return UNKNOWN. Coverage is the fraction of evaluable
rules, never a probability of safety.

## Replay formats and limits

- CSV uses the exact [example header](samples/nominal.csv). time_s must
  be nondecreasing. Empty cells are unknown. Separate RPM slots with pipes.
  An optional actuator_commands column holds normalized values separated by
  pipes. Supply only verified matching motor order and count. A mismatched
  command basis or incomplete set leaves the propulsion rule UNKNOWN.
- PX4 .ulg or .ulog supports the first battery_status, esc_status,
  vehicle_land_detected, vehicle_thrust_setpoint and vehicle_imu_status
  instances. Command is negative body-Z thrust for compatible multicopters.
- ArduPilot DataFlash .bin reads selected BAT, ESC, CTUN, EV, VIBE and PARM
  fields. CTUN altitude of at least 1 m is a coarse flight-phase proxy.
  Verify phase labels and use CSV for curated phase segments.
- Binary log snapshots are grouped at roughly 5 Hz. Replay loads observations
  into memory. Small, trusted logs only. Firmware layouts vary.
- Live command is VFR_HUD throttle divided by 100. EXTENDED_SYS_STATE
  provides coarse phase. Missing phase can prevent calibration. ESC feedback
  depends on stack, firmware and installed dialect. See the support matrix.

## Verification and publishing

Use [SITL.md](SITL.md) to build the standalone ZIP. Run
`python frontend/script/pages.py --check` to compare every built asset,
ZIP input and published byte with the checked-in distribution. The
[monitor workflow](.github/workflows/monitor.yml) deploys verified
`docs/` on pushes to main after tests and the container smoke check.
Set **Settings → Pages → Build and deployment → Source → GitHub Actions**.
Do not publish from the historical mare-pages branch.

## References and development

[PX4 simulation](https://docs.px4.io/main/en/simulation/),
[MAVLink fields](https://mavlink.io/en/messages/common.html),
[message rates](https://mavlink.io/en/guide/message_rates.html),
[PX4 parameters](https://docs.px4.io/main/en/advanced_config/parameter_reference),
[ArduPilot outputs](https://ardupilot.org/copter/docs/common-rcoutput-mapping.html),
[DataFlash messages](https://ardupilot.org/copter/docs/logmessages.html)
and [ULog](https://docs.px4.io/main/en/dev_log/ulog_file_format).

See [contribution instructions](CONTRIBUTING.md) for one-file adapters,
tests and tagged GitHub releases. The proposed MIT license covers the
new monitor distribution. It does not grant rights to unrelated assets
or third-party dependencies.
