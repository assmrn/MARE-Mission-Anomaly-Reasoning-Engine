# MARE local PX4 SITL console

**Isolated simulation only. Not for flight-safety use.** Do not route hardware, external telemetry or a real vehicle to these ports. The browser provides supervisory mode commands. It cannot supply manual stick control, restore a broken MAVLink path or stop a different controller from issuing subsequent commands. Keep the simulator terminal accessible. Do not turn off PX4 failsafes.

## Start from a checkout

The tested bridge and console are in `docs/mare-px4.zip`. In the same WSL distribution as PX4, run the ZIP directly. A standalone download also works. A rebuild is only needed when changing sources.

```bash
python3 docs/mare-px4.zip --state .mare
```

Open [the local console](http://localhost:8765/). The [Pages viewer](https://assmrn.github.io/MARE-Mission-Anomaly-Reasoning-Engine/) can pair for telemetry only. Camera, weather, Copilot, recording and flight operations use the local console. An operator must opt in at launch and unlock in Settings before flight commands are available.

## Build and test

Use Node 24 and Python 3.12, 3.13 or 3.14. Run from the repository root. ZIP tests exercise a read-only subprocess and a separate, authenticated HTTP handler with a mock MAVLink peer on OS-assigned loopback ports. It can run while the normal console is listening on 8765. The test prefers `frontend/dist/mare-px4.zip` if present and otherwise uses `docs/mare-px4.zip`. After changing sources, rebuild before testing them. A stale local ZIP takes precedence. The CLI, FastAPI and simulator bridge are separate entry points. The ZIP embeds the console, the receiver, the shared router, the MARE rules and the generated pymavlink common dialect. Basic monitoring and SITL control in the ZIP require only Python. Optional services are described below. Do not unzip it.

### WSL2 Ubuntu 24.04

```bash
python3 --version
node --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]' 'pymavlink==2.4.50'
python -m unittest discover -s tests -v
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend test
npm --prefix frontend run lint
npm --prefix frontend run typecheck
ruff check .
python frontend/script/check_imports.py
python frontend/script/bundle.py
python frontend/script/test_px4.py -v
sha256sum frontend/dist/mare-px4.zip
```

After testing, maintainers can run `python frontend/script/pages.py` to refresh the static site and download in `docs/`. Run `python frontend/script/pages.py --check` to verify the complete file set. Commit the changed entry point, assets and ZIP together.

If Ubuntu reports missing ensurepip, install `python3-venv` first. The frontend is `frontend/dist/index.html` plus `frontend/dist/assets/`. Use the ZIP from `frontend/dist/mare-px4.zip`. Rebuild the ZIP after every Vite build, since Vite clears its output directory.

### Windows PowerShell

These commands build and test locally without activation or Gazebo. Select an installed Python with the launcher, for example `py -3.12`. Run the bridge on the same side of the Windows/WSL boundary as the simulator. A Windows Python process listening on its own loopback may miss WSL UDP packets.

```powershell
$env:PYTHONUTF8 = '1'
py -3.12 -m venv .venv-win
$python = ".\.venv-win\Scripts\python.exe"
& $python -m pip install -e '.[test]' 'pymavlink==2.4.50'
& $python -m unittest discover -s tests -v
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run lint
npm.cmd --prefix frontend run typecheck
& .\.venv-win\Scripts\ruff.exe check .
& $python frontend/script/check_imports.py
& $python frontend/script/bundle.py
& $python frontend/script/test_px4.py -v
Get-FileHash frontend\dist\mare-px4.zip -Algorithm SHA256
```

For a WSL simulator and a Windows checkout, launch the built ZIP from PowerShell with the Windows working directory at the repository root. Check the installed distribution name with `wsl.exe -l -v` and substitute it if necessary.

```powershell
wsl.exe -d Ubuntu-24.04 -- python3 frontend/dist/mare-px4.zip --udp-port 14540 --enable-control
```

## Reproduce a flight with gz_x500

1. In your usual WSL distribution, start [PX4 Gazebo SITL](https://docs.px4.io/main/en/sim_gazebo_gz/) in terminal A. Use the working PX4 installation and wait for a booted simulator. Start without QGroundControl for the GCS heartbeat check. Do not run two listeners on UDP 14540.

   ```bash
   cd ~/PX4-Autopilot
   make px4_sitl gz_x500
   ```

2. In terminal B, from the MARE checkout in that same distribution, verify default monitoring first.

   ```bash
   python3 frontend/dist/mare-px4.zip --udp-port 14540
   ```

   Open [the local console](http://localhost:8765/). Confirm that telemetry updates and that no flight action is available. Stop the bridge with Ctrl+C while disarmed. Start the opt-in instance below. If using the supplied ZIP alone, run the second form from the directory containing it. Use only one.

   ```bash
   python3 frontend/dist/mare-px4.zip --enable-control --udp-port 14540
   ```

   ```bash
   python3 mare-px4.zip --enable-control --udp-port 14540
   ```

3. Reload [Settings](http://localhost:8765/#/settings). Verify system ID, simulator and vehicle. Check the isolation acknowledgement, paste the private **control token** from terminal B, and select **Unlock**. The viewer pairing code cannot unlock control. A configured `MARE_CONTROL_TOKEN` replaces the generated secret and must be at least 24 printable ASCII characters. Use a high-entropy random value. Keep this tab in the foreground. Never enter the token on GitHub Pages.

4. Check the following in the `pxh>` shell in terminal A. These are inspection commands. The 1 Hz GCS heartbeat begins on unlock. Expect a GCS connection, fresh position, no blocking preflight errors, and the configured takeoff height. If data-link, RC or low-battery protection is disabled or warn-only, review the simulator configuration before proceeding. The bridge never writes parameters. A heartbeat cannot clear unrelated preflight failures.

   ```text
   mavlink status
   commander status
   param show MIS_TAKEOFF_ALT
   param show NAV_DLL_ACT
   param show NAV_RCL_ACT
   param show COM_LOW_BAT_ACT
   listener vehicle_status 1
   listener battery_status 1
   ```

5. Follow this sequence in the local browser. Keep the mission short and over clear simulated terrain. Use System Logs to inspect PX4 messages. A denied command or unknown outcome stops the test. Check position, landed state and PX4 messages before any retry.

| Operator action | Required observation |
|---|---|
| Dashboard → Arm | Accepted ACK and fresh armed heartbeat. Do not wait long enough for automatic pre-takeoff disarm. |
| Takeoff | Leave the field at the reported MIS_TAKEOFF_ALT if in range, or select 4 m. Allowed range is 2–30 m above home. Expect Takeoff, then stable altitude and FLIGHT. |
| Hold | Confirm Hold on a new heartbeat. Do not proceed while climbing or descending. |
| Telemetry → Record nominal baseline | Choose FLIGHT or HOVER. Hover needs measured 3D speed below 0.5 m/s. Record 15–30 seconds in steady nominal flight. Save and inspect the rules. |
| Mission Planner | Set Origin near the aircraft, add a waypoint roughly 25 m away and a destination roughly 50 m away. Each point is an airborne 5 m waypoint above home. They do not change home. Check coordinates and map scale. |
| Upload Mission to PX4 | Expect a three-item MISSION_ACK acceptance. MARE requires 2–40 ordered points within 500 m of current position. The distance and height checks are input limits, not obstacle clearance. |
| Start Mission | The bridge reads back the plan and checks each item before requesting Mission mode. Require an accepted ACK and Mission on a fresh heartbeat. Avoid simultaneous plan edits from other stations. |
| Optional Pause and Emergency Hold | Both request Hold. Test Abort separately. Abort invalidates the local upload while leaving the PX4 mission stored. |
| Emergency RTL | Confirm RTL in telemetry. RTL can climb or switch to Land near home. If confirmation times out, inspect actual mode. Do not assume success. |
| Emergency Land | Only over a clear simulated landing area. Confirm Land. Wait for GROUND in Telemetry. Repeat a mission with Emergency Hold to test preemption separately. |
| Disarm | Standard Disarm requires fresh landed telemetry and armed state. Expect a disarmed heartbeat. PX4 may auto-disarm first. Do not re-arm to satisfy the test. Lock after confirming disarm. |

6. Inspect touchdown independently in terminal A and the audit in terminal C. For a complete explicit Disarm run the checker expects Arm, Takeoff, Hold, Upload, Start, at least one emergency RTL or Land, then Disarm in the newest unlocked session. It reports missing explicit Disarm on auto-disarm. The checker only reads the local file.

   ```text
   commander status
   listener vehicle_land_detected 1
   listener vehicle_status 1
   ```

   ```bash
   tail -n 24 ~/.mare/commands.jsonl
   python3 frontend/script/check_flight.py ~/.mare/commands.jsonl
   ```

   With a Windows-native bridge, use these PowerShell commands.

   ```powershell
   Get-Content "$HOME\.mare\commands.jsonl" -Tail 24
   & $python frontend/script/check_flight.py "$HOME\.mare\commands.jsonl"
   ```

**Do not flight-test motor kill.** It stops thrust in flight and causes a crash. The only test for this operation uses a mocked vehicle. The UI requires accepting the warning and typing the exact phrase in a second step. The server requires a session-bound, one-use challenge within 15 seconds. A bearer alone cannot force-disarm.

## Upload and GCS link checks

Upload and Start require armed **Hold**, FLIGHT or HOVER phase and a current position. Wait for Hold after takeoff. A saved draft alone cannot start a mission. The bridge verifies each item against PX4 before switching to Mission. The audit records the observed mode and phase on an accepted upload, so the flight checker also accepts automatic Hold after takeoff.

- The [PX4 mission manager](https://github.com/PX4/PX4-Autopilot/blob/935addf1d6bec6e955b155494a52e7eb4b750eb3/src/modules/mavlink/mavlink_mission.cpp#L699-L755) checks the sender of MISSION_ACK against the active partner. The old bridge could send a cancellation ACK on a local refusal before sending MISSION_COUNT. The hotfix cancels only after a matching request or readback count establishes a transfer. A terminal ACK closes it.
- One sender uses system 245, component 190 on one UDP socket. All [mission exchanges](https://mavlink.io/en/services/mission.html) target the latched PX4 system and component 1 with mission type 0. Only replies from the same source addressed to 245/190 in the expected step are accepted. Upload sends items only in response to integer requests. Readback follows a completed upload and sends one acceptance ACK. No concurrent plan writers.
- A dedicated worker sends the [GCS heartbeat](https://mavlink.io/en/services/heartbeat.html) at 1 Hz while the local lease and incoming PX4 heartbeat are fresh. It shares a serialized sender with the UDP reader and command path. Audit writes remain mandatory before actuation. Archive writes use a separate ordered worker. The receiver does not wait for either disk queue, camera streams, weather or Copilot.
- The override strip shows **GCS TX** age and maximum interval since unlock. These are local send timings. Check reception using `mavlink status` and `commander status` in PX4. If a gap exceeds 1500 ms or the link becomes stale, stop the test and check the operator lease, browser throttling, WSL CPU load, simulator clock and UDP listeners. Preserve PX4 failsafes. Use a Linux state directory such as `--state ~/.mare` if the Windows mount is slow.
- The [PX4 receiver](https://github.com/PX4/PX4-Autopilot/blob/935addf1d6bec6e955b155494a52e7eb4b750eb3/src/modules/mavlink/mavlink_receiver.cpp#L2396-L2420) recognizes MAV_TYPE_GCS on both tested profiles. Choose UDP 14540 (Onboard) when QGroundControl uses 14550. To try Normal instead, stop the previous bridge while disarmed, free UDP 14550, and use `--udp-port 14550`. Run both PX4 and the bridge inside the same WSL distribution. One MARE listener is sufficient. A real incoming heartbeat outage beyond three seconds or failure to renew the eight-second lease locks control and stops GCS output. The operator must explicitly unlock again.
- During acceptance use `param show NAV_DLL_ACT` and `param show COM_DL_LOSS_T` before flight. Check after unlock for new link-loss, partner-mismatch or failsafe messages. A startup warning before the first GCS heartbeat is distinct from losing an established link. After a deliberate lock or shutdown PX4 may correctly report a GCS disconnect.

## Troubleshoot Start Mission

After upload, Start rechecks the lease, airborne state, position and every mission item before sending MAV_CMD_DO_SET_MODE (176) for PX4 AUTO.MISSION with parameters 1, 4, 4. Pause, Abort and Hold use AUTO.LOITER (1, 4, 3). MARE requires an accepted COMMAND_ACK and the expected mode on a subsequent heartbeat. An upload acknowledgement alone only confirms transfer. A denial, timeout, preemption, changed plan or lost link stops the attempt. Check System Logs for the command, result and recent PX4 messages. If your firmware rejects 176, stop and review its [mode support](https://docs.px4.io/main/en/mavlink/standard_modes.html). There is no automatic retry with another command.

Inspect the GCS link-loss action in the PX4 simulator shell while landed and disarmed. [NAV_DLL_ACT](https://docs.px4.io/main/en/advanced_config/parameter_reference.html#NAV_DLL_ACT) value 0 disables the action. Value 2 selects Return. A working GCS heartbeat does not change this parameter. Inspect COM_DL_LOSS_T, COM_DLL_EXCEPT, home position and the simulated return path before choosing a link-loss response. MARE does not write parameters.

```text
param show NAV_DLL_ACT
param show COM_DL_LOSS_T
param show COM_DLL_EXCEPT
mavlink status
```

## Interpreting faults and coverage

- The [PX4 SITL network](https://docs.px4.io/main/en/simulation/) normally routes the onboard link to UDP 14540 and the GCS link to 14550. Leave MARE on 14540 when QGroundControl owns 14550. To test the GCS link alone, close the other listener and substitute `--udp-port 14550`. MARE uses source system 245 and component 190. Do not use that identity for another GCS. Never start a second copy of the ASGI service or the CLI monitor on the same port.
- The bridge requests SYS_STATUS, GPS_RAW_INT, SERVO_OUTPUT_RAW, NAV_CONTROLLER_OUTPUT, VFR_HUD, BATTERY_STATUS, VIBRATION, ESC_STATUS, EXTENDED_SYS_STATE, MISSION_CURRENT and GLOBAL_POSITION_INT. A positive interval ACK does not prove a signal exists. [MAVLink current](https://mavlink.io/en/messages/common.html#BATTERY_STATUS) is in centiamps. Battery 0 takes per-field precedence over fresh [SYS_STATUS](https://mavlink.io/en/messages/common.html#SYS_STATUS). The monitor accepts nonnegative discharge current, including zero, and treats -1 as unknown. Power and sag require a common source and sample times within 250 ms. Low current under demand is a plausibility alert. No throttle-to-current or servo-to-RPM estimate is used.
- The live recording saves per-phase thresholds, UTC fit time and sample count under `~/.mare/sitl-*.json` or `--state`. The key uses port, system ID, vehicle type and SYS_AUTOSTART. Use separate state directories for different simulator configurations that share those identifiers. Saving updates eligible models for the selected phase. Loading, fitting and saving run outside the receiver condition. Version 2 ignores legacy baselines. Leaving the selected phase, losing the vehicle, disarming or reaching two minutes cancels the recording. HOVER takes precedence when a hover model is present and speed is below the limit.
- PX4 acceleration uses VIBRATION Z only. X is coning in rad² and Y is gyro vibration in rad/s. Each fit requires distinct measurements spanning at least 1.5 seconds. Vibration requires ten rolling RMS observations after warmup. RPM fitting requires a complete motor set and a normalized demand span of at least 0.1. Collective throttle cannot isolate an individual motor fault. Power needs ten valid pairs. Sag additionally needs a current range of at least 1 A and a negative fitted voltage slope. A constant load is insufficient. Missing channels, a missing model and out-of-range predictions stay UNKNOWN. Short interior chart gaps up to two seconds are interpolated only for display. Expired telemetry is cleared.
- Emergency Hold, Land and RTL interrupt local waits and transfers. They require a working PX4 link. MARE does not continuously send setpoints. It cannot revoke another offboard controller. The offboard heartbeat and mission-status warnings are proxies. A missing companion heartbeat can mean that it is not routed to this port. The operator lease expires after eight seconds without renewal. A stale heartbeat warns after two seconds and locks after three. A lost connection never triggers a deferred command on reconnect. Verify the [PX4 failsafes](https://docs.px4.io/main/en/config/safety.html) independently.
- The router matches [command acknowledgements](https://mavlink.io/en/services/command.html) by peer, system, component, command, generation and forward sequence progress. Flight ACKs must address MARE explicitly. The bridge requires a new state heartbeat. MAVLink ACKs lack unique transaction IDs. Ambiguous overrides remain unconfirmed and a timed-out command is fenced against ordinary reuse until reconnection. Each mission readback step allows three requests with one-second waits and a 12-second overall limit. Flight commands are never automatically retried. [Mission transfer](https://mavlink.io/en/services/mission.html) uses integer requests, indexed items and a final mission ACK. Simultaneous external writers, delayed duplicate ACKs and unsigned local traffic remain risks. PX4 can publish health information via events without STATUSTEXT. The UI reports available text as recent context and does not invent a cause.
- The local audit appends UTC timestamps, nonsecret session IDs, link epochs, command generations, validated parameters, results and confirmation state. The checker requires a matching nonempty upload/start plan, ordered requests and confirmations, and explicit disarm with GROUND evidence. An incomplete, mixed or unconfirmed session fails verification.
- The audit writer reserves a separate emergency slot. The intent wait budget is 500 ms for emergencies and three seconds for ordinary operations. These are admission budgets, not end-to-end response guarantees. Missing durable intent prevents dispatch. If a final write fails after confirmation, inspect PX4 independently and avoid a blind retry. Check storage and restart before ordinary commands. A late write cannot dispatch a flight command. The log may contain sensitive data. It includes coordinates. Restrict file access. It is not tamper-proof. Credential and preflight checks reduce risk but do not certify flight safety.

## Live services and privacy

### Camera Streams on WSL2

Use the Python matching the host Gazebo bindings. On Ubuntu 24.04 with the Gazebo Harmonic packages installed, check the imports and run the following from the MARE checkout. Use a separate environment from the test build. This process replaces the other ZIP listener. The bridge starts read-only.

```bash
python3 -m venv --system-site-packages .venv-gz
source .venv-gz/bin/activate
python -m pip install -e '.[camera,copilot]'
python -c 'from gz.transport13 import Node; from gz.msgs10.image_pb2 import Image'
# Start make px4_sitl gz_x500_depth in the PX4 terminal instead of gz_x500.
gz topic -l | grep -E 'image|depth_camera'
python docs/mare-px4.zip --state .mare
```

The camera extra installs NumPy and Pillow. The [Gazebo Python bindings](https://gazebosim.org/api/transport/13/python.html) must come from your Gazebo environment. Without them the rest of the console remains available. The camera tab discovers image topics for the selected model and streams fresh frames at `/api/camera/rgb.mjpeg` and `/api/camera/depth.mjpeg`. Depth is a grayscale visualization. Thermal is unavailable. Set `MARE_GZ_MODEL`, `MARE_RGB_TOPIC` or `MARE_DEPTH_TOPIC` in that terminal before startup to override discovery. Use the actual output of `gz topic -l`. The default RGB path is `/world/default/model/x500_depth_0/link/camera_link/sensor/IMX214/image`. Depth falls back to `/depth_camera`.

### Telemetry, weather and explanations

- The dashboard derives progress from MISSION_CURRENT, MISSION_ITEM_REACHED and plan length. ETA estimates time to the current waypoint using NAV_CONTROLLER_OUTPUT.wp_dist and horizontal speed of at least 0.5 m/s. Elapsed time starts at observed arming. PWM values are observed servo outputs. Verify PX4 output mapping before inferring motor identities.
- Latency is [PING](https://mavlink.io/en/messages/common.html#PING) round-trip time. Packet loss is a ten-second estimate from sequence gaps on the selected autopilot stream. Late frames can fill gaps. Restarts, routing and large ambiguous jumps limit accuracy. A missing response never implies zero latency.
- Opening Weather or Copilot with a fresh 3D fix sends latitude and longitude rounded to 0.01 degrees to [Open-Meteo](https://open-meteo.com/en/docs). A successful result is cached for eight minutes. The next eight hourly entries use UTC. Wind or gusts at 7 and 12 m/s, precipitation and weather codes drive illustrative badges. The current weather badge grants no operational clearance. Forecast hours, airspace, terrain and actual Gazebo conditions are outside its calculation.
- Copilot uses a deterministic local summary without a key or on provider failure. To opt in, install the copilot extra and set `GEMINI_API_KEY` privately in the bridge process. Optionally set `MARE_GEMINI_MODEL`. Questions, telemetry summary, warnings, weather and recent diagnostic/PX4 text go to Google when you submit a question. Only an allowed topic identifier selects a local template. Model prose is discarded. The bridge checks the snapshot again and falls back to current local facts on changes or a delay over five seconds. The explainer has no command tools.
- Mission Archive records flights locally from observed arm to landing or disarm. Abort marks the mission while recording continues. Only the latest 500 completed records are retained. Updates coalesce into atomic snapshots. Link loss or shutdown produces an incomplete outcome. Distance is estimated from valid GPS segments. Anomalies count distinct warning transitions and PX4 warnings, suppressing rapid duplicates. Set `MARE_OPERATOR` and `MARE_MISSION_NAME` before launch to label flights. The default archive is `~/.mare/archive.json`. With `--state .mare`, use `.mare/archive.json` and `.mare/commands.jsonl` in the working directory. Run one writer per state directory.
- Planner drafts persist in browser storage for the current origin. Always review restored points before upload. Offline CSV replay never enters the archive. Public pairing does not grant access to these local service endpoints.

## Optional FastAPI process

Run this instead of the ZIP, from the project root in the activated environment. Gazebo image bindings, NumPy and Pillow are optional. Camera endpoints return unavailable when absent. This API process does not serve the React bundle. For the full local workflow use the ZIP.

```bash
python -m pip install uvicorn
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

The default service omits command routes. To test the authenticated API in isolation set both `MARE_ENABLE_CONTROL=1` and a private `MARE_CONTROL_TOKEN` before process startup. POST JSON to `/v1/control/unlock` with the isolation acknowledgement and a bearer. Subsequent control requests require both the bearer and the returned `X-Mare-Lease`. The console uses the same router locally. The old action aliases have been removed. The settings flag and a secret provide two gates. This is not identity-provider MFA.

## Verification boundary

Earlier partner and scheduling work was exercised against Linux PX4 SIH 1.18.0 with NAV_DLL_ACT=2 on separate Onboard 14540 and Normal 14550 runs. Each tested an early Takeoff upload rejection, automatic Hold, three-point upload, Start, Pause, Emergency Hold, RTL, Land and Disarm. No partner mismatch or GCS-loss messages occurred during those runs. See [timing tests](tests/test_link_timing.py) for delayed disk and service checks. Scheduling on WSL under Gazebo load remains a separate acceptance test.

The [sanitized SIH result](tests/fixtures/sih-control.json) records a manually initialized Linux PX4 1.18.0 SIH quad on UDP 14540 with NAV_DLL_ACT set to RTL for the test. No QGroundControl or physical aircraft was involved. SIH did not publish valid current on that run. GCS traffic, ACKs, actual mode transitions, integer upload, plan readback, three AUTO.MISSION entries via command 176, Pause, emergency overrides and disarm were observed. Windows, WSL2 Gazebo, concurrent QGroundControl and hardware require separate validation. These results do not establish live-aircraft safety.
