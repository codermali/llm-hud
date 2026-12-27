from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.client_report import capture
from tests.support import Environment


class ClientReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.path = root / "report.json"
        self.summary = root / "summary.md"
        env = Environment(
            GITHUB_STEP_SUMMARY=str(self.summary),
            GITHUB_ACTIONS="true",
            GITHUB_SHA="f" * 40,
        )
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)

    def test_installed_report_uses_allowlisted_fields(self):
        with capture(self.path, "installed", ["codex", "kiro"]) as report:
            report.doctor(
                {
                    "schema": 1,
                    "providers": [
                        {
                            "id": "codex",
                            "available": True,
                            "healthy": True,
                            "version": "secret 0.180.0",
                            "checks": [
                                {"id": "config", "status": "skip", "message": "private"}
                            ],
                            "command": "private",
                        },
                    ],
                }
            )
            report.finish("codex")
            report.finish("kiro", "skip")
        contents = self.path.read_text(encoding="utf-8")
        summary = self.summary.read_text(encoding="utf-8")
        data = json.loads(contents)
        self.assertTrue(data["healthy"])
        self.assertEqual(data["commit"], "f" * 40)
        self.assertEqual(data["clients"]["codex"]["version"], "0.180.0")
        self.assertEqual(data["clients"]["kiro"]["status"], "skip")
        self.assertIn("config skip", summary)
        for word in ("secret", "private"):
            self.assertNotIn(word, contents + summary)

    def test_failure_keeps_partial_evidence_not_exception_text(self):
        with self.assertRaises(RuntimeError):
            with capture(self.path, "terminal", ["claude", "kimi"]) as report:
                report.version("claude", "2.1.358 (Claude Code)")
                with report.check("claude", "terminal"):
                    raise RuntimeError("private output")
        contents = self.path.read_text(encoding="utf-8")
        self.assertNotIn("private", contents + self.summary.read_text(encoding="utf-8"))
        data = json.loads(contents)
        self.assertFalse(data["healthy"])
        self.assertEqual(data["clients"]["claude"]["status"], "fail")
        self.assertEqual(data["clients"]["kimi"]["status"], "not_run")

    def test_missing_clients_exit_nonzero_and_still_report(self):
        script = Path(__file__).resolve().parents[1] / "scripts/check_clients.py"
        for required, status in (([], "skip"), (["--require-all"], "fail")):
            run = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(script),
                    "--report",
                    str(self.path),
                    *required,
                ],
                env={**os.environ, "PATH": str(self.path.parent)},
                cwd=self.path.parent,
                capture_output=True,
                timeout=12,
            )
            self.assertEqual(run.returncode, 1, run.stderr)
            data = json.loads(self.path.read_bytes())
            self.assertFalse(data["healthy"])
            self.assertEqual(
                {entry["status"] for entry in data["clients"].values()}, {status}
            )
