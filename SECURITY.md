# Security and safety

**Not for flight-safety use, advisory only.** Use isolated, trusted links
and non-sensitive recordings. Avoid internet-facing UDP or TCP listeners.
No MAVLink signing or transport authentication is implemented. Network
identity checks reduce accidental mixing and cannot authenticate a vehicle.

The standalone monitor starts no HTTP service. Live discovery requests
parameters, version and stream intervals. Changing message rates uses link
bandwidth. Use offline replay if you need strictly passive operation.

The separate legacy FastAPI application omits its command router unless
both MARE_ENABLE_CONTROL=1 and a nonblank MARE_CONTROL_TOKEN are present
when the process starts. Requests then require an Authorization Bearer
header. Keep it disabled. Legacy commands include motor kill. Restrict any
development use to isolated simulation. Never expose the old backend publicly.
Do not commit environment files, profiles, raw logs or dashboard snapshots.

Report vulnerabilities privately using GitHub's **Report a vulnerability**
feature if enabled on this repository. Otherwise contact the maintainer
privately to arrange disclosure. Do not put exploit details or secrets
in public issues. Include the affected commit, redacted reproduction,
impact and proposed mitigation. No release has a safety certification.
