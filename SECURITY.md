# Security and safety

**Not for flight-safety use, advisory only.** Use isolated, trusted links
and non-sensitive recordings. Avoid internet-facing UDP or TCP listeners.
No MAVLink signing or transport authentication is implemented. Network
identity checks reduce accidental mixing and cannot authenticate a vehicle.

The standalone monitor starts no HTTP service. Live discovery requests
parameters, version and stream intervals. Changing message rates uses link
bandwidth. Use offline replay if you need strictly passive operation.
The CLI listens on IPv4 loopback when the UDP host is omitted. It rejects
IPv4 wildcard addresses, including alternate spellings and resolved names,
and IPv6 literals. Specifying a concrete local IPv4 interface allows
incoming UDP packets from hosts that can reach that interface.

The [local SITL console](SITL.md) runs a separate loopback-only bridge.
Keep it off public interfaces and never proxy a real aircraft to it.
Only use it on a trusted, isolated host. A process on that host can
impersonate UDP traffic. The ZIP requires --enable-control and a private
control token. The optional ASGI service requires MARE_ENABLE_CONTROL=1
and MARE_CONTROL_TOKEN. Both also require an explicit operator unlock,
a short-lived lease and a bearer on every command. Public web pairing
only reads telemetry. Protect terminal output, browser storage, flight
coordinates, audit logs and credentials. The JSONL audit is append-only
in the application and writable by the account owner. Never expose
the service over a tunnel or disable PX4 failsafes for this console.
Do not commit environment files, profiles, raw logs or dashboard snapshots.

Report vulnerabilities privately using GitHub's **Report a vulnerability**
feature if enabled on this repository. Otherwise contact the maintainer
privately to arrange disclosure. Do not put exploit details or secrets
in public issues. Include the affected commit, redacted reproduction,
impact and proposed mitigation. No release has a safety certification.

Keep operator tokens out of URLs and static builds. Treat the entire
`https://assmrn.github.io` origin as trusted when pairing a public viewer.
The viewer can read position, recent logs and mission points. Only pair
with a trusted build. The local console stores drafts in browser storage.
Weather and Copilot send rounded GPS coordinates to Open-Meteo. If Gemini
is configured, submitted questions and selected telemetry and logs go to
the provider. See [data handling](SITL.md#live-services-and-privacy).

## Trust boundary

Operator confirmation of isolation is required. MAVLink identity and loopback
routing cannot prove that the sender is a simulator. Operator labels and
session IDs are local identifiers, not proof of personal identity. All scripts
served by the paired Pages origin share its browser trust boundary. Pair only
on a trusted machine and use the local console for private telemetry.
A browser telemetry timeout can stop lease renewal while UDP remains active.
Loss of a lease or stale PX4 heartbeats stops GCS transmission. Never rely on
this console as an independent emergency channel.
