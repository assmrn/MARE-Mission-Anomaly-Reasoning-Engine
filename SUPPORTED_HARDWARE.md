# Support matrix

**Not for flight-safety use, advisory only.** No physical controller has a
verified flight log or hardware-in-the-loop result in this tree.

| Target | Status | Evidence or boundary |
|---|---|---|
| PX4 quad MAVLink discovery | Tested, synthetic only | [Serialized heartbeat, version, bytewise parameters and ESC packets](tests/test_discovery.py) |
| ArduPilot quad MAVLink discovery | Tested, synthetic only | [Serialized C-cast parameters, with and without ESC](tests/test_discovery.py) |
| UDP and TCP | Tested on local sockets only | [Loopback](tests/test_discovery.py) |
| Serial | Tested on Linux pseudo-terminal only | [PTY](tests/test_discovery.py) |
| CSV 4S quad and 6S hexa | Tested, synthetic only | [Calibration and fault replay](tests/test_replay.py) |
| ULog and DataFlash binary readers | Tested only on generated minimal binary battery records | [Fixtures](tests/test_replay.py). Other topics and firmware variations need real logs. |
| PX4 SIH quad, Linux, UDP 14540 | Simulator smoke test only | [PX4 1.18.0 observations and acknowledgements](tests/fixtures/sih-control.json). No motor kill or physical hardware. |
| New control path on gz_x500 and gz_x500_depth, Windows / WSL2 | Unverified | [PX4 acceptance procedure](SITL.md). The control bridge targets PX4 only. |
| Gazebo image transport | Mocked images only | [RGB and depth conversion tests](tests/test_live_services.py). No live Gazebo transport validation. |
| ArduPilot SITL controls | Unsupported | ArduPilot support is limited to the monitor. |
| Physical PX4 or ArduPilot flight controllers, ESCs, batteries and serial radios | Untested | Implemented transport paths alone provide no hardware validation. |
| Other MAVLink autopilots, multi-vehicle links and signed-only discovery | Unsupported | Single controller, component 1. No signing keys or fleet routing. |
| DJI and other proprietary or non-MAVLink drones | Unsupported | No native adapter or compatibility claim. |

The current live decoder handles ESC_TELEMETRY groups 1–4, 5–8 and
9–12 from the selected controller. ESC_STATUS is conditional on dialect
availability and absent from the tested pymavlink 2.4.50 ardupilotmega
dialect. Separate ESC components and other layouts are outside the tested
scope. No RPM measurement means propulsion remains UNKNOWN.

Add evidence with firmware, airframe, channel list, timestamp, transport
and reproducible assertions. Redact coordinates, IDs and private metadata.
