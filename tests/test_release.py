"""Fresh-checkout release, CI, and offline console parity checks."""

import json
import shutil
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from frontend.script.pages import sync
from mare.adapters.replay import ReplayAdapter
from mare.diagnosis import Monitor, calibrate
from mare.profile import VehicleProfile


class Release(unittest.TestCase):
    def test_pages_requires_verified_main(self):
        jobs = yaml.safe_load(Path(".github/workflows/monitor.yml").read_text())["jobs"]
        pages = jobs["pages"]
        self.assertEqual(
            pages["if"],
            "github.event_name == 'push' && github.ref == 'refs/heads/main'",
        )
        self.assertIn("test", pages["needs"])
        self.assertIn(
            "python frontend/script/pages.py --check",
            [step.get("run") for step in jobs["test"]["steps"]],
        )
        self.assertTrue(
            any(step.get("with", {}).get("path") == "docs" for step in pages["steps"])
        )
        self.assertEqual(pages["permissions"]["contents"], "read")
        self.assertEqual(pages["permissions"]["actions"], "read")
        self.assertNotIn("pages", jobs["test"].get("permissions", {}))
        steps = pages["steps"]
        upload = next(i for i, step in enumerate(steps) if step.get("id") == "upload")
        release = next(i for i, step in enumerate(steps) if step.get("id") == "release")
        self.assertLess(upload, release)
        self.assertEqual(
            steps[release]["env"]["PAGES_ARTIFACT_ID"],
            "${{ steps.upload.outputs.artifact_id }}",
        )

    def test_fresh_checkout_zip_and_stale_asset_detection(self):
        with TemporaryDirectory() as root:
            dist = Path(root) / "dist"
            site = Path(root) / "site"
            shutil.copytree("docs", dist)
            (dist / ".nojekyll").unlink()
            with zipfile.ZipFile(dist / "mare-px4.zip") as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("backend/control.py", archive.namelist())
                self.assertIn("backend/runtime.py", archive.namelist())
            sync(dist, site, False)
            sync(dist, site, True)
            (site / "assets/old.js").write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "list differs"):
                sync(dist, site, True)
            sync(dist, site, False)
            (site / "index.html").write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "byte mismatch"):
                sync(dist, site, True)
            (dist / "index.html").write_bytes((dist / "index.html").read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "Stale ZIP"):
                sync(dist, site, False)

    def test_no_legacy_entry_points_or_parameter_writers(self):
        for name in (
            "app.py",
            "mavsdk_service.py",
            "mock.py",
            "vision.py",
            "backend/api",
            "backend/telemetry",
            "backend/reasoning",
            "backend/features",
            "dist/assets/index.html",
        ):
            self.assertFalse(Path(name).exists(), name)
        for folder in ("backend", "bridge", "mare"):
            for path in Path(folder).rglob("*.py"):
                self.assertNotRegex(
                    path.read_text(encoding="utf8"),
                    r"param_(?:ext_)?set_(?:send|encode)",
                )

    def test_displayed_replay_matches_csv_and_rules(self):
        data = json.loads(
            Path("frontend/src/services/replay.ts")
            .read_text()
            .removeprefix("export default ")
        )
        nominal = ReplayAdapter("samples/nominal.csv")
        profile = VehicleProfile.merge(nominal.discover(1))
        base = calibrate([list(nominal.samples())], profile)
        for label, display in zip(("faulted", "nominal"), data, strict=True):
            replay = ReplayAdapter(f"samples/{label}.csv")
            monitor = Monitor(VehicleProfile.merge(replay.discover(1)), base)
            for row, shown in zip(replay.samples(), display, strict=True):
                expected = json.loads(json.dumps(row.json()))
                expected["rules"] = monitor.assess(row)["rules"]
                self.assertEqual(shown, {k: expected[k] for k in shown})
