import ast
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from backend.control import mount


class Guard(unittest.TestCase):
    def test_control_requires_both_settings_and_bearer(self):
        for flag, token in (("", ""), ("1", ""), ("", "demo"), ("1", "demo")):
            with patch.dict(
                os.environ, MARE_ENABLE_CONTROL=flag, MARE_CONTROL_TOKEN=token
            ):
                app = FastAPI()
                router = APIRouter()
                router.post("/dummy")(lambda: {"ok": True})
                mount(app, router)
                client = TestClient(app)
                if flag == "1" and token:
                    self.assertEqual(client.post("/dummy").status_code, 401)
                    self.assertEqual(
                        client.post(
                            "/dummy", headers={"Authorization": "Bearer wrong"}
                        ).status_code,
                        401,
                    )
                    self.assertEqual(
                        client.post(
                            "/dummy", headers={"Authorization": "Bearer demo"}
                        ).status_code,
                        200,
                    )
                else:
                    self.assertEqual(client.post("/dummy").status_code, 404)
                    self.assertNotIn("/dummy", app.openapi()["paths"])

    def test_no_legacy_command_bypasses_router(self):
        tree = ast.parse(Path("backend/app.py").read_text())
        decorators = [
            n.func
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr in {"post", "put", "patch", "delete"}
        ]
        self.assertTrue(decorators)
        for d in decorators:
            self.assertEqual(d.value.id, "commands")


class CLI(unittest.TestCase):
    def test_install_and_edit_profile(self):
        import sys

        with tempfile.TemporaryDirectory() as d:

            def run(action, *args, url="samples/nominal.csv"):
                return subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "mare.cli",
                        action,
                        "--url",
                        url,
                        "--state",
                        d,
                        *args,
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout

            self.assertIn("uncalibrated: using conservative defaults", run("doctor"))
            path = Path(d) / "vehicle.yaml"
            data = yaml.safe_load(path.read_text())
            data["frame"] = {"origin": "USER_SET", "value": "custom"}
            path.write_text(yaml.safe_dump(data))
            self.assertIn("custom", run("doctor"))
            html = Path(d) / "status.html"
            run("connect", "--limit", "1", "--dashboard", str(html))
            self.assertIn("uncalibrated: using conservative defaults", html.read_text())
            run("calibrate")
            self.assertTrue((Path(d) / "nominal-1.jsonl").exists())
            records = [
                json.loads(line)
                for line in run("connect", url="samples/faulted.csv").splitlines()
            ]
            self.assertEqual(records[12]["assessment"]["rules"]["propulsion"], "ALERT")

    def test_one_file_plugin_from_contributing(self):
        from mare import adapters

        example = (
            Path("CONTRIBUTING.md")
            .read_text()
            .split("```python\n", 1)[1]
            .split("```", 1)[0]
        )
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "lab.py").write_text(example)
            with (
                patch.object(adapters, "__path__", [*adapters.__path__, tmp]),
                adapters.select("fixture", "lab") as adapter,
            ):
                self.assertEqual(adapter.discover(1)["channels"], ["remaining_pct"])
                self.assertEqual(next(adapter.samples()).remaining_pct, 22)
