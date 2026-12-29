from __future__ import annotations

import io
import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from llm_hud import __version__
from llm_hud.providers import (
    MCP_PROVIDER_IDS,
    PROVIDER_IDS,
    RENDER_PROVIDER_IDS,
    WATCH_PROVIDER_IDS,
    provider_by_id,
    providers,
)

if TYPE_CHECKING:
    import argparse


# Keep in sync with llm_hud.runtime.LAUNCHER_STATE_NAME and
# llm_hud.launcher.MANAGED_LAUNCHER_MARKER; importing those modules here would
# slow every render tick.
_LAUNCHER_STATE_NAME = ".llm-hud-launcher-state.json"
_MANAGED_LAUNCHER_MARKER = "# llm-hud-managed-launcher-v1"
_LAUNCHER_BASENAMES = frozenset(
    ("llm-hud", "llm-hud.exe", "llm-hud.cmd", "llm-hud.bat")
)


def _managed_launcher_target(path: Path) -> Path | None:
    """If ``path`` is a managed sh launcher, return its target dispatcher/script."""
    import shlex

    try:
        metadata = path.lstat()
    except OSError:
        return None
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_size > 65536
    ):
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    if (
        len(lines) != 3
        or lines[0] != "#!/bin/sh"
        or lines[1] != _MANAGED_LAUNCHER_MARKER
    ):
        return None
    try:
        args = shlex.split(lines[2], posix=True)
    except ValueError:
        return None
    if (
        len(args) == 6
        and args[0] == "exec"
        and args[2:4] == ["-I", "-B"]
        and args[5] == "$@"
        and args[4]
    ):
        return Path(args[4]).resolve(strict=False)
    return None


def _managed_launcher_path() -> str | None:
    """The external launcher recorded for a managed runtime dispatch.

    Under the versioned layout the dispatcher sets argv[0] to
    <root>/bin/llm-hud, which is not on PATH; the launcher state file next to
    it names the PATH-visible launcher that provider configs should record.
    """
    argv0 = Path(sys.argv[0])
    if argv0.name != "llm-hud":
        return None
    state_path = argv0.parent.parent / _LAUNCHER_STATE_NAME
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    launcher = payload.get("launcher_path") if isinstance(payload, dict) else None
    if not isinstance(launcher, str) or not launcher:
        return None
    path = Path(launcher)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        return None
    target = _managed_launcher_target(path)
    if target is not None and target != argv0.resolve(strict=False):
        return None
    return str(path)


def _matching_path_launcher(expected_script: Path) -> str | None:
    """Return ``which('llm-hud')`` only if it is a managed wrapper for ``expected_script``."""
    import shutil

    installed = shutil.which("llm-hud")
    if not installed:
        return None
    installed_path = Path(installed)
    target = _managed_launcher_target(installed_path)
    if target is not None and target == expected_script.resolve(strict=False):
        return installed
    return None


def _command_path() -> str:
    override = os.environ.get("LLM_HUD_COMMAND_PATH")
    if override:
        return str(Path(override).expanduser())
    managed = _managed_launcher_path()
    if managed:
        return managed

    argv0 = Path(sys.argv[0]).expanduser()
    if argv0.name.lower() in _LAUNCHER_BASENAMES and argv0.is_file():
        matching = _matching_path_launcher(argv0)
        return matching if matching is not None else str(argv0.resolve())

    # Running `python -m llm_hud install` from a source tree or managed runtime
    # must bind to THIS installation rather than a stale `llm-hud` on PATH.
    module_root = Path(__file__).resolve().parents[2]
    if (module_root / ".llm-hud-runtime.json").is_file():
        stable_dispatcher = module_root.parent.parent / "bin" / "llm-hud"
        if stable_dispatcher.is_file():
            matching = _matching_path_launcher(stable_dispatcher)
            return matching if matching is not None else str(stable_dispatcher)
    checkout_launcher = module_root / "bin" / "llm-hud"
    if checkout_launcher.is_file() and (module_root / "src" / "llm_hud").is_dir():
        matching = _matching_path_launcher(checkout_launcher)
        return matching if matching is not None else str(checkout_launcher)

    import shutil

    sibling = shutil.which("llm-hud", path=str(Path(sys.executable).parent))
    if sibling:
        sibling_target = _managed_launcher_target(Path(sibling))
        if sibling_target is None:
            return sibling

    installed = shutil.which("llm-hud")
    if installed and _managed_launcher_target(Path(installed)) is None:
        return installed
    return str(argv0.resolve())


def _selected(value: str, include_unavailable: bool = False):
    selected = providers() if value == "all" else [provider_by_id(value)]
    if include_unavailable or value != "all":
        return selected
    return [provider for provider in selected if provider.available()]


def _print_result(result) -> bool:
    print(f"[{result.status}] {result.provider}: {result.message}")
    return not result.failed


def command_install(args: argparse.Namespace) -> int:
    selected = _selected(args.provider)
    if not selected:
        print("No supported coding-agent CLI was detected.")
        return 1
    ok = True
    if args.dry_run:
        print("Dry run. Client settings and recovery records will stay unchanged.")
    for provider in selected:
        if not provider.available():
            action = "previewing only" if args.dry_run else "configuring it anyway"
            print(f"note: the {provider.id} CLI was not detected; {action}")
        result = provider.install(_command_path(), dry_run=args.dry_run)
        ok = _print_result(result) and ok
    return 0 if ok else 1


def command_uninstall(args: argparse.Namespace) -> int:
    if args.forget and args.provider is None:
        print(
            "--forget requires --provider <name>. No backups were removed. "
            "Use --provider all only to abandon every backup.",
            file=sys.stderr,
        )
        return 2
    ok = True
    for provider in _selected(args.provider or "all", include_unavailable=True):
        result = provider.forget() if args.forget else provider.uninstall()
        ok = _print_result(result) and ok
    return 0 if ok else 1


def _probe_version(command: str) -> tuple[str, bool, str | None]:
    """Return the version, whether the CLI answered, and a failure detail."""
    import subprocess

    try:
        completed = subprocess.run(
            [command, "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            # macOS can take several seconds to verify a newly installed CLI.
            timeout=8,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "unknown", False, "version probe timed out"
    except OSError:
        return "unknown", False, "version probe failed"
    output = completed.stdout.strip() or completed.stderr.strip()
    version = output.splitlines()[0] if output else "unknown"
    if completed.returncode != 0:
        return version, False, f"version probe exited {completed.returncode}"
    if not output:
        return version, False, "version probe returned no output"
    return version, True, None


def command_doctor(args: argparse.Namespace | None) -> int:
    from llm_hud.diagnostics import QUOTA_PROVIDERS, inspect_provider
    from llm_hud.preferences import PreferenceError, read_styles

    selected = getattr(args, "provider", "all")
    quota = getattr(args, "quota", False)
    live = getattr(args, "live", False) or quota
    as_json = getattr(args, "json", False)
    reports = []
    issues = []

    def issue(code: str, message: str) -> None:
        issues.append(code)
        if not as_json:
            print(message, file=sys.stderr)

    if quota and selected != "all" and selected not in QUOTA_PROVIDERS:
        issue("unsupported_quota", "--quota supports codex and agy only")
        status = 2
    else:
        try:
            read_styles()
        except PreferenceError as error:
            issue("invalid_display_config", f"Invalid display configuration: {error}")
        for provider in _selected(selected, include_unavailable=True):
            report = inspect_provider(
                provider,
                _probe_version,
                required=selected != "all",
                live=live,
                quota=quota and provider.id in QUOTA_PROVIDERS,
            )
            reports.append(report)
            if not as_json:
                print(report.summary)
                for item in report.checks:
                    print(f"  [{item.status}] {item.message}")
        if live and not any(report.checks for report in reports):
            issue("no_live_target", "No configured and available CLI to check.")
        elif quota and not any(c.name == "quota" for r in reports for c in r.checks):
            issue(
                "no_quota_target",
                "No configured Codex or Antigravity CLI to check quotas.",
            )
        status = int(bool(issues) or any(report.issues for report in reports))
    if as_json:
        print(
            json.dumps(
                {
                    "schema": 1,
                    "llm_hud_version": __version__,
                    "healthy": status == 0,
                    "live": live,
                    "quota": quota,
                    "issues": issues,
                    "providers": [report.public() for report in reports],
                }
            )
        )
    return status


def _write_utf8_line(text: str, stream: TextIO | None = None) -> None:
    """Emit UTF-8 HUD output without failing on Windows ANSI pipe encodings."""
    target = sys.stdout if stream is None else stream
    line = f"{text}\n"
    try:
        buffer = target.buffer  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        buffer = None
    if isinstance(buffer, (io.BufferedIOBase, io.RawIOBase)):
        target.flush()
        buffer.write(line.encode("utf-8", errors="replace"))
        buffer.flush()
        return
    try:
        target.write(line)
    except UnicodeEncodeError:
        encoding = getattr(target, "encoding", None) or "ascii"
        safe = line.encode(encoding, errors="replace").decode(
            encoding, errors="replace"
        )
        target.write(safe)
    target.flush()


def command_preview(args: argparse.Namespace) -> int:
    import shutil

    from llm_hud.preferences import PreferenceError, read_styles
    from llm_hud.preview import preview

    if args.columns is not None and args.columns < 1:
        print("--columns must be positive", file=sys.stderr)
        return 2
    try:
        styles = read_styles(args.config)
    except PreferenceError as error:
        print(f"Invalid display configuration: {error}", file=sys.stderr)
        return 1
    columns = args.columns or shutil.get_terminal_size((120, 24)).columns
    color = not args.no_color and not os.environ.get("NO_COLOR")
    _write_utf8_line(
        preview(args.provider or args.target or "all", styles, columns, color)
    )
    return 0


def command_render(args: argparse.Namespace) -> int:
    return _render(args.provider, args.no_color)


def _render(provider_id: str, no_color: bool) -> int:
    provider = provider_by_id(provider_id)
    raw = sys.stdin.buffer.read()
    output = provider.render(raw, no_color=no_color)
    _write_utf8_line(output)
    return 0


def command_providers(_: argparse.Namespace) -> int:
    for provider in providers():
        state = "detected" if provider.available() else "not detected"
        capabilities = provider.capabilities
        persistent = ",".join(capabilities.persistent_metrics) or "-"
        on_demand = ",".join(capabilities.on_demand_metrics) or "-"
        print(
            f"{provider.id}\t{state}\t{capabilities.integration}"
            f"\t{persistent}\t{on_demand}"
        )
    return 0


def command_watch(args: argparse.Namespace) -> int:
    provider = provider_by_id(args.provider)
    executable = provider.executable()
    if executable is None:
        print("codex CLI was not detected", file=sys.stderr)
        return 1
    # Keep the App Server client out of the Claude/Antigravity render hot path.
    from llm_hud.codex_watch import CodexWatchError, watch_codex

    try:
        watch_codex(
            executable,
            interval=args.interval,
            once=args.once,
            no_color=args.no_color,
        )
    except CodexWatchError as error:
        print(f"codex watch failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


def command_mcp(_: argparse.Namespace) -> int:
    from llm_hud.codex_mcp import serve

    return serve(sys.stdin.buffer, sys.stdout.buffer)


def command_codex_footer(args: argparse.Namespace) -> int:
    from llm_hud.providers.codex_footer import codex_footer

    result = codex_footer(args.action, _command_path() if args.action == "enable" else "")
    if args.action == "status" and not result.failed:
        print(result.message)
        return 0
    return 0 if _print_result(result) else 1


def _positive_seconds(value: str) -> float:
    import argparse

    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number") from error
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return seconds


def build_parser() -> argparse.ArgumentParser:
    import argparse

    parser = argparse.ArgumentParser(
        prog="llm-hud",
        description="Configure a compact HUD in supported coding-agent CLIs.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    install = subparsers.add_parser("install", help="configure detected agent CLIs")
    install.add_argument("--provider", choices=("all", *PROVIDER_IDS), default="all")
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="preview managed settings and backups without writing files",
    )
    install.set_defaults(handler=command_install)

    uninstall = subparsers.add_parser("uninstall", help="restore agent HUD settings")
    uninstall.add_argument("--provider", choices=("all", *PROVIDER_IDS))
    uninstall.add_argument(
        "--forget",
        action="store_true",
        help="abandon recovery records without editing configs (requires explicit --provider)",
    )
    uninstall.set_defaults(handler=command_uninstall)

    doctor = subparsers.add_parser("doctor", help="check provider integrations")
    doctor.add_argument("--provider", choices=("all", *PROVIDER_IDS), default="all")
    doctor.add_argument("--live", action="store_true",
                        help="check client settings and replay local HUD samples without opening a chat")
    doctor.add_argument("--quota", action="store_true",
                        help="also query account quotas via Codex and agy (implies --live)")
    doctor.add_argument(
        "--json",
        action="store_true",
        help="emit one machine-readable report without paths or client output",
    )
    doctor.set_defaults(handler=command_doctor)

    preview = subparsers.add_parser(
        "preview",
        help="preview sample HUDs offline without a client or account",
        description="Show sample HUDs. Codex previews the optional graphical footer. "
        "Native client status lines are controlled by their hosts.",
    )
    choices = ("all", *RENDER_PROVIDER_IDS, *MCP_PROVIDER_IDS, "codex-watch")
    target = preview.add_mutually_exclusive_group()
    target.add_argument("target", nargs="?", choices=choices)
    target.add_argument("--provider", choices=choices)
    preview.add_argument(
        "--columns", "--width", type=int, help="simulate a terminal width"
    )
    preview.add_argument(
        "--config", type=Path, help="read preferences from this JSON file"
    )
    preview.add_argument("--no-color", action="store_true")
    preview.set_defaults(handler=command_preview)

    render_parser = subparsers.add_parser("render", help="render a provider HUD")
    render_parser.add_argument("provider", choices=RENDER_PROVIDER_IDS)
    render_parser.add_argument("--no-color", action="store_true")
    render_parser.set_defaults(handler=command_render)

    mcp = subparsers.add_parser("mcp", help="serve an opt-in status line over MCP stdio")
    mcp.add_argument("provider", choices=MCP_PROVIDER_IDS)
    mcp.set_defaults(handler=command_mcp)

    footer = subparsers.add_parser("codex-footer", help="switch the user-level Codex footer")
    footer.add_argument("action", choices=("status", "enable", "native", "restore"),
                        help="inspect, select LLM HUD, select native items or undo the managed change")
    footer.set_defaults(handler=command_codex_footer)

    watch_parser = subparsers.add_parser(
        "watch", help="show a live foreground provider HUD"
    )
    watch_parser.add_argument("provider", choices=WATCH_PROVIDER_IDS)
    watch_parser.add_argument(
        "--interval",
        type=_positive_seconds,
        default=30.0,
        metavar="SECONDS",
        help="refresh interval (default: 30)",
    )
    watch_parser.add_argument(
        "--once", action="store_true", help="print one snapshot and exit"
    )
    watch_parser.add_argument("--no-color", action="store_true")
    watch_parser.set_defaults(handler=command_watch)

    providers_parser = subparsers.add_parser("providers", help="list supported providers")
    providers_parser.set_defaults(handler=command_providers)
    return parser


def main() -> int:
    # Clients run these exact commands for each tick. All other argument
    # shapes, including help, errors and reordered flags, go through argparse.
    argv = sys.argv[1:]
    if (len(argv) in (2, 3) and argv[0] == "render" and argv[1] in RENDER_PROVIDER_IDS
            and (len(argv) == 2 or argv[2] == "--no-color")):
        return _render(argv[1], no_color=len(argv) == 3)
    args = build_parser().parse_args()
    return int(args.handler(args))
