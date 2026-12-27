"""Build and check Antigravity commands, including native Windows cmd /c."""

from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

from llm_hud.providers.base import parse_renderer_argv

_MANAGED_LAUNCHER_MARKER = "# llm-hud-managed-launcher-v1"
_MAX_LAUNCHER_BYTES = 64 * 1024

_MSYS_DRIVE_RE = re.compile(r"^/([A-Za-z])/(.*)$")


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
        import shutil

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
        import shutil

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
        import subprocess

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
