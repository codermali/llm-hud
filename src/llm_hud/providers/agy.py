from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from llm_hud.hud import HudSnapshot, UsageWindow, render_hud
from llm_hud.paths import (
    agy_settings_path,
    provider_journal_path,
    provider_state_path,
)
from llm_hud.providers.base import (
    DELEGATION_ENV_VAR,
    ProviderCapabilities,
    Result,
    TransactionalProvider,
    conflict_message,
    is_recognized_launcher_name,
    parse_renderer_argv,
    recover_interrupted_transaction,
    run_install_transaction,
    run_uninstall_transaction,
)
from llm_hud.storage import (
    ContentChangedError,
    StateFileError,
    atomic_write_json,
    atomic_write_provider_state,
    loads_json_strict,
    read_provider_state,
    read_text_snapshot,
    resolve_file_target,
    restore_provider_state,
    validate_state_path,
    validate_text_snapshot,
)


# State ABI: bump the written schema only together with tests/test_state_abi.py.
STATE_SCHEMAS = frozenset((1,))
_CONFLICT_MESSAGE = conflict_message("statusLine")

# Antigravity CLI stops any statusLine run that exceeds 5 seconds and disables
# the status line after 30 consecutive failures, so delegated user scripts must
# finish or be terminated well inside that budget.
DELEGATE_TIMEOUT_SECONDS = 3.5

# Antigravity CLI uses sparse persistence and rewrites settings.json on startup,
# dropping statusLine properties equal to their schema defaults.
_STATUS_LINE_DEFAULTS: dict[str, Any] = {
    "type": "command",
    "padding": 0,
    "enabled": True,
    "stack_with_default": False,
}

_MANAGED_LAUNCHER_MARKER = "# llm-hud-managed-launcher-v1"
_MAX_LAUNCHER_BYTES = 64 * 1024

_EFFORT_SUFFIX_ALIASES: dict[str, tuple[str, ...]] = {
    "xhigh": ("xhigh", "extra", "extra high"),
}
_PAREN_SUFFIX_RE = re.compile(r"^(.*\S)\s+\(([^()]+)\)$")
_MSYS_DRIVE_RE = re.compile(r"^/([A-Za-z])/(.*)$")
_ISO_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,9}))?"
    r"(Z|[+-]\d{2}:\d{2})$"
)

_THIRD_PARTY_MODEL_TOKENS = frozenset(
    (
        "claude",
        "gpt",
        "3p",
        "anthropic",
        "openai",
        "opus",
        "sonnet",
        "haiku",
        "o1",
        "o3",
        "o4",
    )
)
_GEMINI_MODEL_TOKENS = frozenset(
    ("gemini", "orchestrator", "carbon", "neon", "hydrogen", "argon")
)
_BUCKET_WINDOW_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("-5h", "5h"),
    ("_5h", "5h"),
    ("-five-hour", "5h"),
    ("_five_hour", "5h"),
    ("-weekly", "7d"),
    ("_weekly", "7d"),
    ("-7d", "7d"),
    ("_7d", "7d"),
    ("-seven-day", "7d"),
    ("_seven_day", "7d"),
)


def _canonical_status_line(value: object) -> object:
    """Normalize default statusLine fields that Antigravity CLI omits on save."""
    if not isinstance(value, dict):
        return value
    canonical = dict(value)
    for key, default in _STATUS_LINE_DEFAULTS.items():
        if key in canonical and canonical[key] == default:
            del canonical[key]
    return canonical


def _status_line_equals(left: object, right: object) -> bool:
    return _canonical_status_line(left) == _canonical_status_line(right)


def _matches_original(settings: dict[str, Any], state: dict[str, Any]) -> bool:
    """The live settings hold the pre-installation statusLine (up to normalization)."""
    present = "statusLine" in settings
    if present != bool(state.get("original_present")):
        return False
    return not present or _status_line_equals(
        settings.get("statusLine"), state.get("original_status_line")
    )


def _recover_interrupted(
    state_path: Path,
    journal_path: Path,
    settings: dict[str, Any],
    *,
    settings_path: Path,
) -> None:
    """Recover an interrupted transaction from the live settings content."""

    def config_matches_installed(state: dict[str, Any]) -> bool:
        installed = state.get("installed_status_line")
        return (
            isinstance(installed, dict)
            and "statusLine" in settings
            and _status_line_equals(settings.get("statusLine"), installed)
        )

    def config_matches_original(state: dict[str, Any]) -> bool:
        return _matches_original(settings, state)

    recover_interrupted_transaction(
        state_path,
        journal_path,
        config_matches_installed,
        config_matches_original=config_matches_original,
        supported_schemas=STATE_SCHEMAS,
        path_key="settings_path",
        current_config_path=settings_path,
        validate_state=_validate_installation_state,
        write_state=atomic_write_provider_state,
        restore_state=restore_provider_state,
    )


def _split_windows_cmdline(command: str) -> list[str] | None:
    """Parse a CommandLineToArgvW / list2cmdline string without eating path backslashes."""
    tokens: list[str] = []
    current: list[str] = []
    in_quotes = False
    token_started = False
    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if char == "\\":
            backslashes = 0
            while index < length and command[index] == "\\":
                backslashes += 1
                index += 1
            if index < length and command[index] == '"':
                current.append("\\" * (backslashes // 2))
                if backslashes % 2 == 0:
                    in_quotes = not in_quotes
                    token_started = True
                else:
                    current.append('"')
                    token_started = True
                index += 1
            else:
                current.append("\\" * backslashes)
                token_started = True
            continue
        if char == '"':
            in_quotes = not in_quotes
            token_started = True
            index += 1
            continue
        if not in_quotes and char in (" ", "\t"):
            if token_started:
                tokens.append("".join(current))
                current = []
                token_started = False
            index += 1
            continue
        current.append(char)
        token_started = True
        index += 1
    if in_quotes:
        return None
    if token_started:
        tokens.append("".join(current))
    return tokens


def _split_command(command: str) -> list[str] | None:
    if command.startswith(("call ", "call\t")):
        return _split_windows_cmdline(command)
    try:
        return shlex.split(command)
    except ValueError:
        return None


def _is_windows() -> bool:
    return os.name == "nt"


def _normalize_windows_path(raw: str) -> str:
    """Translate an MSYS `/c/...` path on native Windows when Win32 cannot open it."""
    if not _is_windows():
        return raw
    match = _MSYS_DRIVE_RE.match(raw)
    if match and not os.path.exists(raw):
        drive, rest = match.groups()
        rest_win = rest.replace("/", "\\")
        return f"{drive.upper()}:\\{rest_win}"
    return raw


def _parse_renderer_command(
    command: object,
    *,
    provider_id: str = "agy",
    allow_self_variants: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...], str] | None:
    """Return (executables, scripts, launcher_basename) for an agy HUD command."""
    if not isinstance(command, str) or not command.strip():
        return None
    argv = _split_command(command)
    if not argv:
        return None
    if argv[0] == "call":
        argv = argv[1:]
    return parse_renderer_argv(
        argv, provider_id, allow_self_variants=allow_self_variants
    )


def _is_llm_hud_command(
    command: object, *, installed_command: object = None
) -> bool:
    parsed = _parse_renderer_command(command)
    if parsed is None:
        return False
    if isinstance(installed_command, str) and command == installed_command:
        return True
    _, _, name = parsed
    return is_recognized_launcher_name(name)


def _is_unmodified_managed_status_line(
    value: object, *, installed_command: object = None
) -> bool:
    if not isinstance(value, dict):
        return False
    command = value.get("command")
    if not _is_llm_hud_command(command, installed_command=installed_command):
        return False
    return _canonical_status_line(value) == {"command": command}


def _is_any_llm_hud_render_command(
    command: object, *, installed_command: object = None
) -> bool:
    for pid in ("agy", "claude"):
        parsed = _parse_renderer_command(
            command, provider_id=pid, allow_self_variants=True
        )
        if parsed is None:
            continue
        if is_recognized_launcher_name(parsed[2]):
            return True
        if pid == "agy" and isinstance(installed_command, str):
            installed_parsed = _parse_renderer_command(installed_command)
            if installed_parsed is not None and parsed[:2] == installed_parsed[:2]:
                return True
    return False


def _windows_pathext() -> tuple[str, ...]:
    raw = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
    extensions: list[str] = []
    for item in raw.split(";"):
        ext = item.strip()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = f".{ext}"
        for candidate in (ext.lower(), ext, ext.upper()):
            if candidate not in extensions:
                extensions.append(candidate)
    return tuple(extensions)


def _resolve_windows_executable(executable: str) -> str | None:
    """Resolve a Windows executable, probing PATHEXT for paths with directories.

    CPython < 3.12 skips PATHEXT inside shutil.which() whenever the path
    contains a directory separator, whereas Git Bash ``command -v python``
    omits ``.exe`` on MSYS ``/c/...`` paths.
    """
    normalized = os.path.expanduser(_normalize_windows_path(executable))
    if "/" not in normalized and "\\" not in normalized:
        return shutil.which(normalized)
    if os.path.isfile(normalized):
        return normalized
    lowered = normalized.lower()
    pathext = _windows_pathext()
    if not any(lowered.endswith(ext.lower()) for ext in pathext):
        for ext in pathext:
            candidate = f"{normalized}{ext}"
            if os.path.isfile(candidate):
                return candidate
    return None


def _executable_problem(executable: str, label: str) -> str | None:
    executable = _normalize_windows_path(executable)
    has_sep = "/" in executable or "\\" in executable
    if not has_sep:
        resolved = shutil.which(executable)
        return None if resolved is not None else f"{label} is not on PATH: {executable}"
    if _is_windows():
        if _resolve_windows_executable(executable) is not None:
            return None
        expanded = os.path.expanduser(executable)
        if os.path.exists(expanded):
            return f"{label} is not a regular file: {expanded}"
        return f"{label} does not exist: {expanded}"
    path = Path(executable).expanduser()
    if not path.exists():
        return f"{label} does not exist: {path}"
    if not path.is_file():
        return f"{label} is not a regular file: {path}"
    if not os.access(path, os.X_OK):
        return f"{label} is not executable: {path}"
    return None


def _launcher_problem(command: object) -> str | None:
    parsed = _parse_renderer_command(command)
    if parsed is None:
        return "statusLine command is not a valid LLM HUD renderer command"
    executables, scripts, _ = parsed
    for index, executable in enumerate(executables):
        label = "Python interpreter" if scripts and index == 0 else "launcher"
        problem = _executable_problem(executable, label)
        if problem is not None:
            return problem
    for script in scripts:
        if _is_windows():
            expanded = os.path.expanduser(_normalize_windows_path(script))
            if not os.path.exists(expanded):
                return f"launcher does not exist: {expanded}"
            if not os.path.isfile(expanded):
                return f"launcher is not a regular file: {expanded}"
            continue
        path = Path(script).expanduser()
        if not path.exists():
            return f"launcher does not exist: {path}"
        if not path.is_file():
            return f"launcher is not a regular file: {path}"
    return None


def _windows_script_targets(command_path: str) -> tuple[str, str] | None:
    """Resolve a POSIX sh/Python launcher into (python_exe, script) for cmd.exe."""
    command_path = _normalize_windows_path(command_path)
    try:
        metadata = os.stat(command_path)
    except OSError:
        return None
    if not os.path.isfile(command_path) or metadata.st_size > _MAX_LAUNCHER_BYTES:
        return None
    try:
        with open(command_path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.splitlines()
    if (
        len(lines) == 3
        and lines[0] == "#!/bin/sh"
        and lines[1] == _MANAGED_LAUNCHER_MARKER
    ):
        try:
            arguments = shlex.split(lines[2], posix=True)
        except ValueError:
            return None
        if (
            len(arguments) == 6
            and arguments[0] == "exec"
            and arguments[2:4] == ["-I", "-B"]
            and arguments[5] == "$@"
        ):
            raw_python = _normalize_windows_path(arguments[1])
            python_exe = _resolve_windows_executable(raw_python) or raw_python
            script_path = _normalize_windows_path(arguments[4])
            return python_exe, script_path
    if lines and lines[0].startswith("#!") and "python" in lines[0].lower():
        python_exe = _resolve_windows_executable(sys.executable) or sys.executable
        return python_exe, command_path
    return None


def _status_line_command(command_path: str) -> str:
    # Antigravity CLI executes statusLine.command via `cmd /c` on Windows,
    # which cannot execute a `#!/bin/sh` launcher directly. Prefixing `call `
    # also prevents `cmd /c` from stripping outer quotes when multiple paths
    # contain spaces.
    if _is_windows():
        normalized = _normalize_windows_path(command_path)
        targets = _windows_script_targets(normalized)
        if targets is not None:
            python_exe, script_path = targets
            return f"call {subprocess.list2cmdline([python_exe, '-I', '-B', script_path, 'render', 'agy'])}"
        if "/" in normalized or "\\" in normalized:
            resolved = _resolve_windows_executable(normalized)
            if resolved is not None:
                normalized = resolved
        return f"call {subprocess.list2cmdline([normalized, 'render', 'agy'])}"
    return shlex.join((command_path, "render", "agy"))


def _load_settings_snapshot(
    path: Path, *, target: Path | None = None
) -> tuple[dict[str, Any], bytes | None]:
    target = target or resolve_file_target(path)
    text, snapshot = read_text_snapshot(target)
    if snapshot is None:
        return {}, None
    if text.startswith("\ufeff"):
        raise ValueError(
            f"Antigravity settings {path} begin with a UTF-8 byte order mark; "
            "save the file without a BOM and retry"
        )
    payload = loads_json_strict(text)
    if not isinstance(payload, dict):
        raise ValueError(f"Antigravity settings must be a JSON object: {path}")
    return payload, snapshot


def _load_settings(path: Path, *, target: Path | None = None) -> dict[str, Any]:
    settings, _ = _load_settings_snapshot(path, target=target)
    return settings


def _configured_status_line(value: object, command: str) -> dict[str, Any]:
    # Antigravity CLI validates statusLine with additionalProperties=false, so
    # emit only schema-valid keys and preserve a non-default user padding.
    configured: dict[str, Any] = {"type": "command", "command": command}
    if isinstance(value, dict):
        padding = value.get("padding")
        if not isinstance(padding, bool) and isinstance(padding, int) and padding > 0:
            configured["padding"] = padding
    return configured


def _validate_installation_state(state: dict[str, Any]) -> None:
    if not isinstance(state.get("original_present"), bool):
        raise StateFileError("installation state has no valid original_present flag")
    if "original_status_line" not in state:
        raise StateFileError("installation state has no original_status_line")
    command = state.get("installed_command")
    if _parse_renderer_command(command) is None:
        raise StateFileError("installation state has an invalid installed_command")
    installed = state.get("installed_status_line")
    if (
        not isinstance(installed, dict)
        or installed.get("command") != command
        or installed.get("type", "command") != "command"
    ):
        raise StateFileError("installation state has inconsistent installed_status_line")


def _percentage(window: object, key: str) -> float | None:
    if not isinstance(window, dict):
        return None
    value = window.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not math.isfinite(numeric):
        return None
    return max(0.0, min(100.0, numeric))


def _parse_iso_timestamp(value: object) -> float | None:
    """Parse an RFC 3339 / ISO-8601 timestamp across Python 3.9+."""
    if not isinstance(value, str):
        return None
    match = _ISO_TIMESTAMP_RE.match(value.strip())
    if not match:
        return None
    year, month, day, hour, minute, second, fraction, tz_part = match.groups()
    microsecond = int(fraction[:6].ljust(6, "0")) if fraction else 0
    if tz_part == "Z":
        tz = timezone.utc
    else:
        sign = 1 if tz_part[0] == "+" else -1
        tz_hours = int(tz_part[1:3])
        tz_minutes = int(tz_part[4:6])
        if tz_hours > 23 or tz_minutes > 59:
            return None
        tz = timezone(sign * timedelta(hours=tz_hours, minutes=tz_minutes))
    try:
        parsed = datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second),
            microsecond,
            tzinfo=tz,
        )
    except ValueError:
        return None
    return parsed.timestamp()


def _model_and_effort(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    model = payload.get("model")
    model_name: str | None = None
    effort: str | None = None
    if isinstance(model, dict):
        display_name = model.get("display_name")
        raw_id = model.get("id")
        if isinstance(display_name, str) and display_name.strip():
            model_name = display_name.strip()
        elif isinstance(raw_id, str) and raw_id.strip():
            model_name = raw_id.strip()
        raw_effort = model.get("effort")
        if isinstance(raw_effort, str) and raw_effort.strip():
            effort = raw_effort.strip()
    if effort is None:
        top_effort = payload.get("effort")
        level = top_effort.get("level") if isinstance(top_effort, dict) else None
        if isinstance(level, str) and level.strip():
            effort = level.strip()
    # Antigravity display names often embed the effort in parentheses, such as
    # "Gemini 4 Carbon (High)" alongside effort="high". Strip the redundant
    # suffix so the HUD renders "Gemini 4 Carbon high" without duplication,
    # while preserving non-effort qualifiers like "Orchestrator (Carbon)".
    if model_name and effort:
        match = _PAREN_SUFFIX_RE.match(model_name)
        if match:
            suffix = match.group(2).strip().lower()
            aliases = _EFFORT_SUFFIX_ALIASES.get(effort.lower(), (effort.lower(),))
            if suffix in aliases:
                model_name = match.group(1)
    return model_name, effort


def _terminal_columns(payload: dict[str, Any]) -> int | None:
    width = payload.get("terminal_width")
    if not isinstance(width, bool) and isinstance(width, int) and width > 0:
        return width
    raw = os.environ.get("COLUMNS")
    if raw is not None:
        try:
            columns = int(raw)
        except ValueError:
            pass
        else:
            if columns > 0:
                return columns
    terminal = payload.get("terminal")
    columns = terminal.get("columns") if isinstance(terminal, dict) else None
    if not isinstance(columns, bool) and isinstance(columns, int) and columns > 0:
        return columns
    return None


def _context_window(payload: dict[str, Any]) -> tuple[UsageWindow, ...]:
    context = payload.get("context_window")
    if not isinstance(context, dict):
        return ()
    size = context.get("context_window_size")
    if not isinstance(size, bool) and isinstance(size, (int, float)) and size <= 0:
        return ()
    used = _percentage(context, "used_percentage")
    remaining = _percentage(context, "remaining_percentage")
    if used == 0.0 and remaining == 0.0:
        return ()
    if remaining is None and used is not None:
        remaining = 100.0 - used
    if used is None and remaining is not None:
        used = 100.0 - remaining
    if remaining is None:
        return ()
    return (UsageWindow("ctx", used, remaining=remaining),)


def _model_tokens(model: object) -> set[str]:
    if not isinstance(model, dict):
        return set()
    parts = [
        value.lower()
        for key in ("id", "display_name")
        if isinstance((value := model.get(key)), str) and value
    ]
    if not parts:
        return set()
    return {token for token in re.split(r"[^a-z0-9]+", " ".join(parts)) if token}


def _quota_family_for_model(model: object) -> str | None:
    tokens = _model_tokens(model)
    if not tokens:
        return None
    if tokens & _THIRD_PARTY_MODEL_TOKENS:
        return "3p"
    if tokens & _GEMINI_MODEL_TOKENS:
        return "gemini"
    return None


def _classify_bucket_key(bucket_id: str) -> tuple[str, str] | None:
    lowered = bucket_id.strip().lower()
    for suffix, label in _BUCKET_WINDOW_SUFFIXES:
        if lowered.endswith(suffix) and len(lowered) > len(suffix):
            return lowered[: -len(suffix)], label
    if lowered in ("5h", "five_hour", "five-hour"):
        return "", "5h"
    if lowered in ("weekly", "7d", "seven_day", "seven-day"):
        return "", "7d"
    return None


def _quota_window(
    label: str, entry: dict[str, Any], now: float
) -> UsageWindow | None:
    if entry.get("disabled") is True:
        return None
    raw_fraction = entry.get("remaining_fraction")
    if isinstance(raw_fraction, bool) or not isinstance(raw_fraction, (int, float)):
        return None
    fraction = float(raw_fraction)
    if not math.isfinite(fraction):
        return None
    used = (1.0 - max(0.0, min(1.0, fraction))) * 100.0

    resets_at = _parse_iso_timestamp(entry.get("reset_time"))
    if resets_at is None:
        reset_in = entry.get("reset_in_seconds")
        if (
            not isinstance(reset_in, bool)
            and isinstance(reset_in, (int, float))
            and math.isfinite(float(reset_in))
            and float(reset_in) >= 0.0
        ):
            resets_at = now + float(reset_in)
    return UsageWindow(label, used, resets_at=resets_at)


def _quota_windows(payload: dict[str, Any], *, now: float | None = None) -> tuple[UsageWindow, ...]:
    quota = payload.get("quota")
    if not isinstance(quota, dict) or not quota:
        return ()
    current_time = time.time() if now is None else now
    by_family: dict[str, dict[str, UsageWindow]] = {}
    present_keys: set[tuple[str, str]] = set()
    for bucket_id, entry in quota.items():
        if not isinstance(bucket_id, str) or not isinstance(entry, dict):
            continue
        classified = _classify_bucket_key(bucket_id)
        if classified is None:
            continue
        family, label = classified
        present_keys.add((family, label))
        window = _quota_window(label, entry, current_time)
        if window is None:
            continue
        by_family.setdefault(family, {}).setdefault(label, window)

    if not by_family:
        return ()

    model = payload.get("model")
    tokens = _model_tokens(model)
    target = _quota_family_for_model(model)
    chosen: dict[str, UsageWindow] = {}
    best_family: str | None = None

    # 1. Specific bucket match: every qualifier token in the bucket's family
    #    must appear in the active model (so "gemini-flash" matches
    #    "Gemini 2.5 Flash", but is never shown for "Gemini 4 Carbon").
    specific_matches: list[tuple[int, str]] = []
    for family in by_family:
        if not family:
            continue
        family_tokens = tuple(
            part for part in re.split(r"[^a-z0-9]+", family) if part
        )
        if family_tokens and set(family_tokens) <= tokens:
            specific_matches.append((len(family_tokens), family))

    if specific_matches:
        max_specificity = max(length for length, _ in specific_matches)
        best = [
            family
            for length, family in specific_matches
            if length == max_specificity
        ]
        if len(best) == 1:
            best_family = best[0]
            chosen = dict(by_family[best_family])

    # 2. Canonical quota group ("gemini" or "3p") or an explicitly unscoped
    #    bucket ("5h" / "weekly").  If a sub-family only reported one window
    #    (e.g. model-specific 5h alongside a shared group weekly cap), backfill
    #    only the missing window from its own parent group or unscoped pool.
    if best_family is not None:
        if (
            target is not None
            and target in by_family
            and (best_family == target or best_family.startswith(f"{target}-"))
        ):
            for label in ("5h", "7d"):
                if (
                    label not in chosen
                    and (best_family, label) not in present_keys
                    and label in by_family[target]
                ):
                    chosen[label] = by_family[target][label]
        if "" in by_family:
            for label in ("5h", "7d"):
                if (
                    label not in chosen
                    and (best_family, label) not in present_keys
                    and label in by_family[""]
                ):
                    chosen[label] = by_family[""][label]
    else:
        if target is not None and target in by_family:
            chosen = dict(by_family[target])
        if "" in by_family:
            for label in ("5h", "7d"):
                if label not in chosen and label in by_family[""]:
                    chosen[label] = by_family[""][label]

    return tuple(chosen[label] for label in ("5h", "7d") if label in chosen)


def snapshot_from_payload(
    payload: dict[str, Any], *, now: float | None = None
) -> HudSnapshot:
    model_name, effort = _model_and_effort(payload)
    workspace = payload.get("workspace")
    workspace_dir = workspace.get("current_dir") if isinstance(workspace, dict) else None
    cwd = workspace_dir if isinstance(workspace_dir, str) else payload.get("cwd")
    if not isinstance(cwd, str):
        cwd = None

    windows = _context_window(payload) + _quota_windows(payload, now=now)
    return HudSnapshot(
        provider="Antigravity",
        model=model_name,
        effort=effort,
        cwd=cwd,
        windows=windows,
        columns=_terminal_columns(payload),
    )


def render_footer(payload: dict[str, Any], color: bool = True) -> str:
    return render_hud(snapshot_from_payload(payload), color=color)


def _kill_delegated(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        process.kill()


def _delegate_output(
    raw: bytes, state: dict[str, Any], timeout: float = DELEGATE_TIMEOUT_SECONDS
) -> str:
    if os.environ.get(DELEGATION_ENV_VAR):
        return ""
    original = state.get("original_status_line")
    if not isinstance(original, dict) or original.get("enabled") is False:
        return ""
    command = original.get("command")
    if (
        not isinstance(command, str)
        or not command
        or _is_any_llm_hud_render_command(
            command, installed_command=state.get("installed_command")
        )
    ):
        return ""
    extra: dict[str, Any] = {} if os.name == "nt" else {"start_new_session": True}
    child_env = os.environ.copy()
    child_env[DELEGATION_ENV_VAR] = "1"
    try:
        process = subprocess.Popen(
            command,
            shell=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env,
            **extra,
        )
    except OSError:
        return ""
    try:
        stdout, _ = process.communicate(input=raw, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        _kill_delegated(process)
        try:
            process.communicate(timeout=1)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return ""
    return stdout.decode("utf-8", errors="replace").rstrip("\r\n")


def render(raw: bytes, color: bool | None = None) -> str:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if color is None:
        color = not bool(os.environ.get("NO_COLOR"))
    footer = render_footer(payload, color=color)
    try:
        state = read_provider_state(
            provider_state_path("agy"), supported_schemas=STATE_SCHEMAS
        )
        if state is not None:
            validate_state_path(state, "settings_path", agy_settings_path())
            _validate_installation_state(state)
    except (OSError, RuntimeError, ValueError):
        state = None
    delegated = _delegate_output(raw, state or {})
    return f"{delegated}\n{footer}" if delegated else footer


class AgyProvider(TransactionalProvider):
    id = "agy"
    command = "agy"
    capabilities = ProviderCapabilities(
        integration="command",
        persistent_metrics=("model", "cwd", "context", "quota"),
    )

    def _install_locked(self, command_path: str) -> Result:
        settings_path = agy_settings_path()
        state_path = provider_state_path(self.id)
        journal_path = provider_journal_path(self.id)
        try:
            settings_target = resolve_file_target(settings_path)
            settings, settings_snapshot = _load_settings_snapshot(
                settings_path, target=settings_target
            )
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return Result(self.id, "error", str(error))

        installed_command = _status_line_command(command_path)
        try:
            _recover_interrupted(
                state_path, journal_path, settings, settings_path=settings_path
            )
            existing_state = read_provider_state(
                state_path, supported_schemas=STATE_SCHEMAS
            )
            if existing_state is not None:
                validate_state_path(existing_state, "settings_path", settings_path)
                _validate_installation_state(existing_state)
        except (OSError, StateFileError) as error:
            return Result(self.id, "error", str(error))

        current_present = "statusLine" in settings
        current = settings.get("statusLine")

        if existing_state is not None:
            previous_installed = existing_state.get("installed_status_line")
            if (
                not current_present
                or not _status_line_equals(current, previous_installed)
            ) and not _matches_original(settings, existing_state):
                return Result(self.id, "conflict", _CONFLICT_MESSAGE)
            original_present = bool(existing_state.get("original_present"))
            original_status_line = existing_state.get("original_status_line")
        elif _is_unmodified_managed_status_line(
            current, installed_command=installed_command
        ):
            original_present = False
            original_status_line = None
        else:
            original_present = current_present
            original_status_line = current

        configured = _configured_status_line(current, installed_command)
        state = {
            "schema": 1,
            "settings_path": str(settings_target),
            "original_present": original_present,
            "original_status_line": original_status_line,
            "installed_command": installed_command,
            "installed_status_line": configured,
        }

        def write_config() -> None:
            settings["statusLine"] = configured
            atomic_write_json(
                settings_path,
                settings,
                mode=None,
                expected_target=settings_target,
                expected_content=settings_snapshot,
            )

        failure = run_install_transaction(
            self.id,
            state_path,
            journal_path,
            previous_state=existing_state,
            pending_state=state,
            write_state=atomic_write_provider_state,
            restore_state=restore_provider_state,
            write_config=write_config,
        )
        if failure is not None:
            return failure
        return Result(self.id, "installed", f"configured {settings_path}")

    def _uninstall_locked(self) -> Result:
        settings_path = agy_settings_path()
        state_path = provider_state_path(self.id)
        journal_path = provider_journal_path(self.id)
        try:
            settings_target = resolve_file_target(settings_path)
            settings, settings_snapshot = _load_settings_snapshot(
                settings_path, target=settings_target
            )
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return Result(self.id, "error", str(error))
        try:
            _recover_interrupted(
                state_path, journal_path, settings, settings_path=settings_path
            )
            state = read_provider_state(state_path, supported_schemas=STATE_SCHEMAS)
            if state is not None:
                validate_state_path(state, "settings_path", settings_path)
                _validate_installation_state(state)
        except (OSError, StateFileError) as error:
            return Result(self.id, "error", str(error))
        if state is None:
            return Result(self.id, "skipped", "no installation state")

        current_present = "statusLine" in settings
        current = settings.get("statusLine")
        installed = state.get("installed_status_line")
        if not current_present or not _status_line_equals(current, installed):
            if _matches_original(settings, state):
                try:
                    validate_text_snapshot(
                        settings_path,
                        expected_target=settings_target,
                        expected_content=settings_snapshot,
                    )
                    state_path.unlink(missing_ok=True)
                except ContentChangedError as error:
                    return Result(self.id, "conflict", str(error))
                except OSError as error:
                    return Result(self.id, "error", str(error))
                return Result(
                    self.id,
                    "uninstalled",
                    "statusLine already restored; removed installation state",
                )
            return Result(self.id, "conflict", _CONFLICT_MESSAGE)

        if state.get("original_present"):
            settings["statusLine"] = state.get("original_status_line")
        else:
            settings.pop("statusLine", None)

        def write_config() -> None:
            atomic_write_json(
                settings_path,
                settings,
                mode=None,
                expected_target=settings_target,
                expected_content=settings_snapshot,
            )

        failure = run_uninstall_transaction(
            self.id,
            state_path,
            journal_path,
            previous_state=state,
            write_state=atomic_write_provider_state,
            write_config=write_config,
        )
        if failure is not None:
            return failure
        return Result(self.id, "uninstalled", f"restored {settings_path}")

    def configured(self) -> tuple[bool, str]:
        try:
            path = agy_settings_path()
            problem = self._interrupted_journal_problem()
        except (OSError, RuntimeError) as error:
            return False, str(error)
        if problem is not None:
            return False, problem
        try:
            settings = _load_settings(path)
        except (OSError, RuntimeError, json.JSONDecodeError, ValueError) as error:
            return False, str(error)
        present = "statusLine" in settings
        value = settings.get("statusLine")
        command = value.get("command") if isinstance(value, dict) else None
        try:
            state = read_provider_state(
                provider_state_path(self.id), supported_schemas=STATE_SCHEMAS
            )
            if state is not None:
                validate_state_path(state, "settings_path", path)
                _validate_installation_state(state)
        except (OSError, RuntimeError, StateFileError) as error:
            return False, str(error)

        installed_command = state.get("installed_command") if state is not None else None
        if not present or not _is_llm_hud_command(
            command, installed_command=installed_command
        ):
            return False, f"LLM HUD statusLine command was not found in {path}"
        if state is None:
            return (
                False,
                f"LLM HUD command is present in {path}, but installation state is missing; "
                "run llm-hud install to repair it",
            )
        if not _status_line_equals(value, state.get("installed_status_line")):
            return False, f"statusLine changed after installation in {path}"
        problem = _launcher_problem(command)
        if problem is not None:
            return False, f"{problem}; configured in {path}"
        return True, f"{path}; launcher is executable"

    def render(self, raw: bytes, no_color: bool = False) -> str:
        return render(raw, color=False if no_color else None)
