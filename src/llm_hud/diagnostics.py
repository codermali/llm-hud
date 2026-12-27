"""Opt-in client checks. Probe output and account data never enter diagnostics."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from llm_hud.providers.base import DELEGATION_ENV_VAR, Provider
from llm_hud.storage import loads_json_strict


QUOTA_PROVIDERS = ("codex", "agy")


@dataclass(frozen=True)
class Check:
    status: Literal["ok", "skip", "fail"]
    message: str
    name: str = ""


class ProbeError(Exception):
    """Only locally composed, safe-to-display messages belong here."""


def _run(*argv: str, data: bytes = b"", env: dict[str, str] | None = None) -> bytes:
    result = subprocess.run(
        argv,
        input=data,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
        check=False,
    )
    if result.returncode:
        raise ProbeError(f"command exited {result.returncode}")
    return result.stdout


def _json(data: bytes) -> dict[str, Any]:
    value = loads_json_strict(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ProbeError("expected a JSON object")
    return value


def _replay(operation: str, provider: str, data: bytes) -> bytes:
    """Re-enter this installation, never a command taken from client settings."""
    package = Path(__file__).resolve().parent
    root = package.parent.parent
    if package.parent.name == "src" and (root / "bin/llm-hud").is_file():
        if (root / ".llm-hud-runtime.json").is_file():
            root = root.parent.parent  # use the stable dispatcher
        entry = [str(root / "bin/llm-hud")]
    else:
        entry = ["-m", "llm_hud"]
    with tempfile.TemporaryDirectory(prefix="llm-hud-doctor-") as state:
        env = {
            **os.environ,
            "LLM_HUD_STATE_DIR": state,
            DELEGATION_ENV_VAR: "1",
            "COLUMNS": "88",
            "NO_COLOR": "1",
        }
        env.pop("LLM_HUD_CONFIG", None)
        return _run(
            sys.executable, "-I", "-B", *entry, operation, provider, data=data, env=env
        )


def _renderer(provider: str) -> Check:
    sample = {
        "model": {"display_name": "Opus" if provider == "claude" else "Gemini"},
        "context_window": {"remaining_percentage": 82},
        "rate_limits": {
            "five_hour": {"used_percentage": 24},
            "seven_day": {"used_percentage": 41},
        },
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.76},
            "gemini-weekly": {"remaining_fraction": 0.59},
        },
        "terminal_width": 88,
    }
    output = _replay("render", provider, json.dumps(sample).encode()).decode()
    if not all(token in output for token in ("82% left", "24% used", "41% used")):
        raise ProbeError("renderer did not return the expected context and quota bars")
    if any(
        len(line) > (84 if provider == "claude" else 88) for line in output.splitlines()
    ):
        raise ProbeError("renderer exceeded the 88-column sample width")
    return Check("ok", "88-column renderer replay (sample data, no user scripts)")


def _codex_config(command: str) -> Check:
    help_text = _run(command, "app-server", "--help")
    if (
        b"--print-startup-config" not in help_text
        or b"--strict-config" not in help_text
    ):
        return Check("skip", "this Codex build lacks strict startup config validation")
    _json(_run(command, "app-server", "--strict-config", "--print-startup-config"))
    return Check("ok", "Codex accepted the startup configuration in this directory")


def _codex_mcp() -> Check:
    from llm_hud.codex_mcp import STATE_KEY, URI
    from llm_hud.providers.codex_payload import STATUSLINE_TOOL

    state = {"thread": {"usage": {"context": {"used_percentage": 18}}}}
    messages = [
        {
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "clientInfo": {"name": "llm-hud-doctor", "version": "1"},
                "capabilities": {},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 1, "method": "tools/list"},
        {
            "id": 2,
            "method": "resources/read",
            "params": {"uri": URI, "_meta": {STATE_KEY: state}},
        },
    ]
    raw = b"".join(
        json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n" for m in messages
    )
    replies = [_json(line) for line in _replay("mcp", "codex", raw).splitlines()]
    if [item.get("id") for item in replies] != [0, 1, 2] or any(
        "error" in r for r in replies
    ):
        raise ProbeError("unexpected MCP responses")
    tool = replies[1]["result"]["tools"][0]
    content = replies[2]["result"]["contents"][0]
    if (
        tool["name"] != STATUSLINE_TOOL
        or content["uri"] != URI
        or "82% left" not in content["text"]
    ):
        raise ProbeError("unexpected MCP tool or footer")
    return Check(
        "ok",
        "local MCP discovery and resource replay (sample data, no registration changes)",
    )


def _kiro(command: str) -> Check:
    from llm_hud.providers.kiro import MANAGED_SEGMENTS, SURFACE_KEYS

    disabled = []
    for key in SURFACE_KEYS.values():
        flags = _json(_run(command, "settings", key, "--format", "json"))
        disabled.extend(
            f"{key}.{flag}" for flag in MANAGED_SEGMENTS if flags.get(flag) is not True
        )
    if disabled:
        raise ProbeError("check workspace overrides for " + ", ".join(disabled))
    return Check(
        "ok", "Kiro read back usage, credits and sessionCredits in tui and lite"
    )


def _kimi(command: str) -> Check:
    if (
        b"doctor" not in _run(command, "--help").lower().split()
        or b"tui" not in _run(command, "doctor", "--help").lower().split()
    ):
        return Check("skip", "this Kimi build lacks doctor tui")
    _run(command, "doctor", "tui")
    return Check("ok", "Kimi accepted its own toolbar configuration")


def _quota(provider: str, command: str) -> Check:
    if provider == "codex":
        from llm_hud.codex_app_server import AppServerClient, CodexWatchError
        from llm_hud.providers.codex_payload import rate_limit_groups

        try:
            with AppServerClient(command) as client:
                groups = rate_limit_groups(client.read_rate_limits())
        except CodexWatchError:
            raise ProbeError(
                "cannot read Codex quotas. Check connectivity and sign-in"
            ) from None
        count = sum(len(group.windows) for group in groups)
    else:
        from llm_hud.providers.agy_payload import _classify_bucket_key, _quota_window

        result = _json(_run(command, "usage", "--json"))
        groups = result["command"]["data"]["groups"]
        now = time.time()
        count = 0
        for group in groups:
            for entry in group.get("buckets", []):
                identifier = entry.get("id")
                key = (
                    _classify_bucket_key(identifier)
                    if isinstance(identifier, str)
                    else None
                )
                if key and _quota_window(key[1], entry, now) is not None:
                    count += 1
    if not count:
        raise ProbeError("no readable quota windows. Check account and plan support")
    return Check(
        "ok",
        f"account returned {count} readable quota window" + ("s" if count != 1 else ""),
    )


def live_checks(provider: str, command: str, *, quota: bool) -> Iterator[Check]:
    probes = []
    if provider in ("claude", "agy"):
        probes.append(("render", _renderer, (provider,)))
    elif provider == "codex":
        probes.extend([("config", _codex_config, (command,)), ("MCP", _codex_mcp, ())])
    elif provider == "kiro":
        probes.append(("settings", _kiro, (command,)))
    elif provider == "kimi":
        probes.append(("toolbar", _kimi, (command,)))
    if quota and provider in QUOTA_PROVIDERS:
        probes.append(("quota", _quota, (provider, command)))
    for label, probe, args in probes:
        try:
            result = probe(*args)
        except ProbeError as error:
            result = Check("fail", f"{provider} {label}: {error}")
        except subprocess.TimeoutExpired:
            result = Check("fail", f"{provider} {label}: timed out")
        except OSError:
            result = Check("fail", f"{provider} {label}: could not run the check")
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            RecursionError,
        ):
            result = Check("fail", f"{provider} {label}: invalid client response")
        yield replace(result, name=label.lower())


def client_version(line: str) -> str | None:
    """Keep version numbers only. Client banners can contain arbitrary user data."""
    match = re.search(r"\b[vV]?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})\b", line)
    return match.group(1) if match else None


@dataclass(frozen=True)
class ProviderReport:
    provider: Provider
    available: bool
    configured: bool
    version: str | None
    summary: str
    issues: list[str]
    checks: list[Check]

    def public(self) -> dict[str, Any]:
        """Allowlist safe fields. Never serialize human details or client output."""
        capabilities = self.provider.capabilities
        minimum = capabilities.minimum_version
        return {
            "id": self.provider.id,
            "integration": capabilities.integration,
            "available": self.available,
            "configured": self.configured,
            "version": self.version,
            "minimum_version": ".".join(map(str, minimum)) if minimum else None,
            "healthy": not self.issues,
            "issues": self.issues,
            "checks": [
                {"id": item.name, "status": item.status} for item in self.checks
            ],
        }


def inspect_provider(
    provider: Provider,
    probe: Callable[[str], tuple[str, bool, str | None]],
    *,
    required: bool,
    live: bool,
    quota: bool,
) -> ProviderReport:
    executable = provider.executable()
    configured, detail = provider.configured()
    if provider.capabilities.integration == "builtin":
        state = "built in" if configured else "not available"
    else:
        state = "configured" if configured else "not configured"
    version = None
    issues = []
    checks = []
    if executable is None:
        installed = "not installed"
        if required or configured or provider.has_recovery_records():
            issues.append("missing_cli")
    else:
        installed, healthy, error = probe(executable)
        if error:
            installed = f"{installed} ({error})"
        if not healthy:
            issues.append("version_probe_failed")
        else:
            version = client_version(installed)
            minimum = provider.capabilities.minimum_version
            if minimum and version and tuple(map(int, version.split("."))) < minimum:
                required_version = ".".join(map(str, minimum))
                detail += f". This integration needs {provider.command} {required_version} or later"
                issues.append("version_too_old")
        if not configured:
            issues.append("not_configured")
        if live and not issues:
            checks = list(live_checks(provider.id, executable, quota=quota))
            if any(item.status == "fail" for item in checks):
                issues.append("check_failed")
    return ProviderReport(
        provider,
        executable is not None,
        configured,
        version,
        f"{provider.id}: {installed}; {state}; {detail}",
        issues,
        checks,
    )
