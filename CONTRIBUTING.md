# Contributing to MARE

Use Python 3.11–3.13. Install with `python -m pip install -e '.[test]'`.
Run `python -m unittest discover -s tests -v` from the repository root.
Run `python samples/generate.py` and check that the tracked CSVs are unchanged.

## One file per adapter

Put a concrete subclass of `mare.schema.TelemetryAdapter` in a new Python
file inside `mare/adapters/`. A trusted module is imported automatically
when building CLI choices. No edits to the registry, parser, package manifest
or diagnostic code are needed. Use a unique name and pass it to
`--adapter`. Auto-selection by heartbeat is reserved for the two built-in
stacks. Do not import optional dependencies at module level.

For example, save the following as `mare/adapters/lab.py`.

```python
from mare.schema import Telemetry, TelemetryAdapter


class LabAdapter(TelemetryAdapter):
    name = "lab"

    def __init__(self, url):
        self.url = url

    def discover(self, timeout):
        return {"channels": ["remaining_pct"], "messages": ["LAB_FIXTURE"]}

    def samples(self):
        yield Telemetry(time_s=0, remaining_pct=22)
```

Run `mare connect --adapter lab --url fixture --state .mare/lab`.
The charge rule will alert and the four unobserved rules will be UNKNOWN.
Reinstall if using a non-editable wheel. Remove the lab example after use.

## Contract

- Accept a URL string. Return only observed metadata, a sorted list of channel
  names and a list of message names. Honor the discovery timeout on live links.
- Emit time-ordered immutable Telemetry instances. Use seconds, discharge A,
  V, percentage points, collective command in [0, 1], a motor-indexed RPM tuple
  and a nonnegative accelerometer vibration metric in m/s². Keep coning and gyro metrics separate. Preserve battery source IDs and measurement times for cached data. Set missing values to None.
- Allowed phases are UNKNOWN, GROUND, TAKEOFF, FLIGHT, HOVER, CLIMB, DESCENT and
  LANDING. Never invent a phase or pass a sentinel through as a measurement.
- Expire observations, isolate source IDs, release resources in close() and
  implement no actuation. Keep the source in a dedicated state directory.
- Include a contract test with any contribution. Test loss of each required
  signal, malformed input, clock resets and known unit conversions. A plugin
  file suffices to run an adapter. Tests and evidence are separate review items.
- Include redacted evidence before requesting a hardware support change.
  Synthetic fixtures and SITL do not establish physical hardware support.

## Maintainer release procedure

Review the diff and license scope. Confirm Actions may write packages and
create releases. Set the version in pyproject.toml and push a matching
v-prefixed tag only when authorized to publish. The workflow runs the test
matrix and a container smoke test, publishes the versioned GHCR image, and
attaches the wheel and replay archive. Check package visibility before
advertising anonymous pulls. No PyPI upload or latest tag is configured.
