"""Allowlisted, versioned compatibility evidence shared by both smoke suites."""

from __future__ import annotations

import json
import os
import platform
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build" / ("llm-hud.exe" if os.name == "nt" else "llm-hud")
__version__ = (ROOT / "cmd/llm-hud/VERSION").read_text(encoding="ascii").strip()
CAPABILITIES = {
    "claude": "claude",
    "codex": "codex",
    "agy": "agy",
    "kiro": "kiro-cli",
    "kimi": "kimi",
}


def client_version(banner):
    match = re.search(r"\b[vV]?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})\b", banner)
    return match.group(1) if match else None


class ClientReport:
    def __init__(self, suite: str, clients):
        self.suite = suite
        self.results = {
            key: {"version": None, "status": "not_run", "checks": {}}
            for key in clients
            if key in CAPABILITIES
        }

    def version(self, key, banner):
        self.results[key]["version"] = client_version(banner or "")

    def record(self, key, name, status):
        if status not in ("ok", "skip", "fail") or not re.fullmatch("[a-z_]+", name):
            raise ValueError("invalid check result")
        result = self.results[key]
        result["checks"][name] = status
        if status == "fail":
            result["status"] = "fail"

    @contextmanager
    def check(self, key, name):
        try:
            yield
        except BaseException:
            self.record(key, name, "fail")
            raise
        self.record(key, name, "ok")

    def doctor(self, data):
        if data.get("schema") != 1:
            raise ValueError("unexpected doctor report schema")
        for item in data["providers"]:
            key = item["id"]
            if not item["available"]:
                continue
            self.version(key, item["version"])
            self.record(key, "doctor", "ok" if item["healthy"] else "fail")
            for check in item["checks"]:
                self.record(key, check["id"], check["status"])

    def finish(self, key, status="ok"):
        result = self.results[key]
        if result["status"] != "fail":
            result["status"] = status

    def write(self, path: Path, success: bool):
        sha = os.environ.get("GITHUB_SHA", "")
        data = {
            "schema": 1,
            "suite": self.suite,
            "healthy": success,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "commit": sha if re.fullmatch("[0-9a-f]{40}", sha) else None,
            "system": platform.system(),
            "architecture": platform.machine(),
            "python": platform.python_version(),
            "llm_hud_version": __version__,
            "clients": self.results,
        }
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary and os.environ.get("GITHUB_ACTIONS") == "true":
            with Path(summary).open("a", encoding="utf-8") as out:
                print(f"### LLM HUD {__version__} · {self.suite}\n", file=out)
                print(
                    "| Client | Version | Result | Checks |\n|---|---|---|---|",
                    file=out,
                )
                for key, item in self.results.items():
                    steps = ", ".join(
                        f"{name} {s}" for name, s in item["checks"].items()
                    )
                    print(
                        f"| {key} | {item['version'] or '—'} | {item['status']} | {steps} |",
                        file=out,
                    )


@contextmanager
def capture(path: Path | None, suite: str, clients):
    """Keep partial results when a client exits, times out or changes its UI."""
    report = ClientReport(suite, clients)
    completed = False
    try:
        yield report
        completed = True
    finally:
        if path is not None:
            statuses = {item["status"] for item in report.results.values()}
            report.write(
                path, completed and "ok" in statuses and statuses <= {"ok", "skip"}
            )
