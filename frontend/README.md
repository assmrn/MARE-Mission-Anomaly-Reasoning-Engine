# MARE Mission Ops Console

Build from the repository root with Node 24, Python 3.12–3.14 and the
dependencies in [SITL.md](../SITL.md). Run the ZIP in the same WSL
distribution as PX4 SITL. Open the local console to access calibration
and explicitly authorized flight control. The public demo and paired
public viewer cannot send flight commands. Do not use on hardware.

The TypeScript sources live under `src/`. Vite generates `dist/`.
Run `python frontend/script/bundle.py` after every frontend build.
A Vite rebuild clears the previous ZIP. Only distribute reviewed builds.
Keep credentials out of Vite environment variables and static assets.

The UI contract fixture `script/sitl-sample.json` is a disarmed SIH
snapshot. The full smoke test has a [separate recording](../tests/fixtures/sih-control.json).

After the ZIP tests pass, run `python frontend/script/pages.py` to stage the static build in `docs/`. Review the generated Git diff before committing.
