#!/usr/bin/env python3
"""Smoke-test installed CLIs in a temporary home without starting a model turn."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from client_report import ClientReport, capture  # noqa: E402
from llm_hud import _tomllib as tomllib  # noqa: E402
from llm_hud.providers import CAPABILITIES  # noqa: E402
from llm_hud.providers.codex import HUD_ITEMS  # noqa: E402


def check(home: Path, clients: dict[str, str], report: ClientReport) -> None:
    env = {
        key: os.environ[key]
        for key in (
            "PATH",
            "SystemRoot",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "LANG",
            "LC_ALL",
        )
        if key in os.environ
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / "data"),
        XDG_CACHE_HOME=str(home / "cache"),
        XDG_STATE_HOME=str(home / "local"),
        CODEX_HOME=str(home / ".codex"),
        CLAUDE_CONFIG_DIR=str(home / ".claude"),
        KIRO_HOME=str(home / ".kiro"),
        KIMI_CODE_HOME=str(home / ".kimi-code"),
        DISABLE_AUTOUPDATER="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        AGY_CLI_DISABLE_AUTO_UPDATE="true",
    )
    for key in CAPABILITIES:
        env[f"LLM_HUD_{key.upper()}_BIN"] = clients.get(key, "")

    def run(*args: str, data: bytes = b"", doctor: bool = False) -> str:
        result = subprocess.run(
            list(args),
            input=data,
            cwd=home,
            env=env,
            capture_output=True,
            timeout=50,
        )
        if result.returncode and not (doctor and result.returncode == 1):
            raise RuntimeError(f"{Path(args[0]).name} exited {result.returncode}")
        return result.stdout.decode("utf-8")

    def hud(*args: str, data: bytes = b"") -> str:
        return run(
            sys.executable,
            "-I",
            "-B",
            str(ROOT / "bin/llm-hud"),
            *args,
            data=data,
            doctor=args[0] == "doctor",
        )

    def require(condition: bool, message: str) -> None:
        if not condition:
            raise RuntimeError(message)

    paths = {
        "codex": home / ".codex/config.toml",
        "claude": home / ".claude/settings.json",
        "agy": home / ".gemini/antigravity-cli/settings.json",
        "kiro": home / ".kiro/settings/cli.json",
        "kimi": home / ".kimi-code/tui.toml",
    }
    seed = {
        "codex": b'[tui]\nstatus_line = ["git-branch"]\n',
        "claude": b'{"theme":"dark"}\n',
        "agy": b"{}\n",
        "kiro": b'{"chat.statusLine.tui":{"date":true}}\n',
        "kimi": b'[status_line]\nitems = ["model","cwd"]\n',
    }
    for key, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(seed[key])
    hud("install", "--dry-run")
    require(
        all(p.read_bytes() == seed[k] for k, p in paths.items()),
        "dry run changed settings",
    )
    require(not (home / ".config/llm-hud").exists(), "dry run created state")
    hud("preview", "--columns", "80", "--no-color")
    hud("install")
    data = json.loads(hud("doctor", "--live", "--json"))
    report.doctor(data)
    for key in clients:
        info = report.results[key]
        print(key, info["version"] or "unknown", info["checks"])
        require("doctor" in info["checks"], f"{key} not detected by doctor")
    require(data["healthy"], "live doctor failed")

    def codex():
        cli = clients["codex"]
        run(cli, "app-server", "--strict-config", "--print-startup-config")
        config = tomllib.loads(paths["codex"].read_text(encoding="utf-8"))
        require(
            config["tui"]["status_line"] == [*HUD_ITEMS, "git-branch"],
            "Codex fields changed",
        )
        schema_dir = home / "schema"
        run(cli, "app-server", "generate-json-schema", "--out", str(schema_dir))
        schema = json.loads(
            (schema_dir / "v2/GetAccountRateLimitsResponse.json").read_bytes()
        )
        require("rateLimits" in schema["properties"], "Codex rateLimits is missing")
        window = schema["definitions"]["RateLimitWindow"]["properties"]
        require(
            {"usedPercent", "windowDurationMins", "resetsAt"} <= window.keys(),
            "Codex window schema changed",
        )

    if "codex" in clients:
        with report.check("codex", "schema"):
            codex()

    def kiro():
        for surface in ("tui", "lite"):
            flags = json.loads(
                run(
                    clients["kiro"],
                    "settings",
                    f"chat.statusLine.{surface}",
                    "--format",
                    "json",
                )
            )
            require(
                all(
                    flags.get(k) is True for k in ("usage", "credits", "sessionCredits")
                ),
                f"Kiro did not recognize the {surface} flags",
            )

    if "kiro" in clients:
        with report.check("kiro", "settings_readback"):
            kiro()

    for key in ("agy", "claude"):
        if key not in clients:
            continue
        with report.check(key, "command"):
            line = json.loads(paths[key].read_bytes())["statusLine"]
            require(line["command"].endswith("render " + key), f"{key} command missing")
            output = hud(
                "render",
                key,
                "--no-color",
                data=b'{"context_window":{"remaining_percentage":81}}',
            )
            require("81% left" in output, f"{key} context replay failed")
    hud("install")
    hud("uninstall")
    for key, path in paths.items():
        with report.check(key, "restore") if key in clients else nullcontext():
            if key == "codex":
                require(
                    tomllib.loads(path.read_text(encoding="utf-8"))
                    == tomllib.loads(seed[key].decode()),
                    "Codex restore failed",
                )
            elif key == "kimi" or key not in clients:
                require(path.read_bytes() == seed[key], f"Unexpected changes to {key}")
            else:
                require(
                    json.loads(path.read_bytes()) == json.loads(seed[key]),
                    f"{key} restore failed",
                )
        if key in clients:
            report.finish(key)
    print("Configuration checks, sample replay and restoration passed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-all", action="store_true", help="fail if a CLI is missing"
    )
    parser.add_argument(
        "--report", type=Path, help="write a sanitized compatibility JSON report"
    )
    args = parser.parse_args()
    clients = {}
    for key, spec in CAPABILITIES.items():
        command = shutil.which(spec.command)
        if command:
            clients[key] = os.path.abspath(command)
        else:
            print(f"Skipped missing CLI: {spec.command}")
    with capture(args.report, "installed", CAPABILITIES) as report:
        missing = CAPABILITIES.keys() - clients.keys()
        for key in missing:
            report.finish(key, "fail" if args.require_all else "skip")
        if not clients:
            return 1
        with tempfile.TemporaryDirectory(prefix="llm-hud-smoke-") as tmp:
            check(Path(tmp).resolve(), clients, report)
        return int(args.require_all and bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
