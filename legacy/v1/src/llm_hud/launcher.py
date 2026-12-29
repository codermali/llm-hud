"""Ownership checks, deployment and recovery of the external launcher."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from llm_hud.install_files import (
    _atomic_replace_bytes,
    _FileSnapshot,
    _restore_file_snapshot,
    _snapshot_regular_file,
)
from llm_hud.runtime import LAUNCHER_STATE_NAME, RuntimeLayoutError, read_activation

LAUNCHER_STATE_SCHEMA = 1
DISPATCHER_DESTINATION = Path("bin") / "llm-hud"
MANAGED_LAUNCHER_MARKER = "# llm-hud-managed-launcher-v1"
MAX_LAUNCHER_SIZE = 64 * 1024
LAUNCHER_TEMP_PREFIX = ".llm-hud-launcher-"


def _validate_launcher_path(path: Path, description: str) -> Path:
    value = str(path)
    if not path.is_absolute() or any(
        character in value for character in ("\0", "\r", "\n")
    ):
        raise RuntimeLayoutError(f"{description} must be an absolute single-line path")
    return path


def _canonical_file_path(path: Path, description: str) -> Path:
    path = _validate_launcher_path(path, description)
    try:
        canonical = path.parent.resolve(strict=False) / path.name
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeLayoutError(
            f"cannot resolve {description} {path}: {error}"
        ) from error
    return _validate_launcher_path(canonical, f"canonical {description}")


def managed_launcher_content(python: Path, command: Path) -> str:
    python = _validate_launcher_path(Path(python), "Python interpreter")
    command = _validate_launcher_path(Path(command), "launcher command")
    return (
        "#!/bin/sh\n"
        f"{MANAGED_LAUNCHER_MARKER}\n"
        f"exec {shlex.quote(str(python))} -I -B "
        f'{shlex.quote(str(command))} "$@"\n'
    )


def _known_launcher(content: bytes, command: Path) -> bool:
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        return False
    lines = text.splitlines(keepends=True)
    if (
        len(lines) != 3
        or lines[0] != "#!/bin/sh\n"
        or lines[1] != f"{MANAGED_LAUNCHER_MARKER}\n"
    ):
        return False
    try:
        arguments = shlex.split(lines[2], posix=True)
    except ValueError:
        return False
    if (
        len(arguments) != 6
        or arguments[0] != "exec"
        or arguments[2:4] != ["-I", "-B"]
        or arguments[5] != "$@"
    ):
        return False
    python = Path(arguments[1])
    if not python.is_absolute() or Path(arguments[4]) != command:
        return False
    return text == managed_launcher_content(python, command)


def _read_launcher_content(path: Path) -> bytes | None:
    """Read an existing external launcher; None when absent."""
    return _snapshot_regular_file(
        path,
        "external launcher",
        maximum_size=MAX_LAUNCHER_SIZE,
    ).content


def _require_launcher_outside_root(root: Path, launcher: Path) -> tuple[Path, Path]:
    root = root.resolve(strict=True)
    launcher = _canonical_file_path(launcher, "external launcher")
    if launcher.is_relative_to(root):
        raise RuntimeLayoutError("external launcher must be outside the install root")
    return root, launcher


def _preflight_external_launcher(root: Path, launcher: Path) -> None:
    """Only absent launchers and our own managed form may be replaced."""
    root, launcher = _require_launcher_outside_root(root, launcher)
    content = _read_launcher_content(launcher)
    if content is not None and not _known_launcher(
        content, root / DISPATCHER_DESTINATION
    ):
        raise RuntimeLayoutError(f"refusing to replace unmanaged launcher: {launcher}")


def _write_launcher_file(
    launcher: Path,
    content: bytes,
    *,
    expected: _FileSnapshot | None = None,
    mode: int = 0o755,
    installed_result: list[_FileSnapshot] | None = None,
) -> _FileSnapshot:
    if expected is None:
        expected = _snapshot_regular_file(
            launcher,
            "external launcher",
            maximum_size=MAX_LAUNCHER_SIZE,
        )
    return _atomic_replace_bytes(
        launcher,
        content,
        mode=mode,
        temp_prefix=LAUNCHER_TEMP_PREFIX,
        expected=expected,
        description="external launcher",
        maximum_size=MAX_LAUNCHER_SIZE,
        installed_result=installed_result,
    )


def _write_launcher_state(
    path: Path,
    content: bytes,
    *,
    expected: _FileSnapshot,
    installed_result: list[_FileSnapshot],
) -> _FileSnapshot:
    return _atomic_replace_bytes(
        path,
        content,
        mode=0o600,
        temp_prefix=f".{path.name}.",
        expected=expected,
        description="launcher state",
        installed_result=installed_result,
    )


def _install_external_launcher_unlocked(
    root: Path,
    launcher: Path,
    python: Path,
    *,
    expected_active: str,
) -> None:
    """Install launcher and pointer while the caller holds ``RuntimeLock``."""
    candidate = managed_launcher_content(python, root / DISPATCHER_DESTINATION).encode(
        "utf-8"
    )
    current = read_activation(root)
    actual_active = current.active if current is not None else None
    if actual_active != expected_active:
        raise RuntimeLayoutError(
            f"active runtime changed from {expected_active!r} to {actual_active!r}"
        )
    # The managed-form check runs below against the same snapshot the install
    # proceeds from; a separate preflight read would decide nothing here.
    _require_launcher_outside_root(root, launcher)
    launcher_before = _snapshot_regular_file(
        launcher,
        "external launcher",
        maximum_size=MAX_LAUNCHER_SIZE,
    )
    if launcher_before.content is not None and not _known_launcher(
        launcher_before.content,
        root / DISPATCHER_DESTINATION,
    ):
        raise RuntimeLayoutError(f"refusing to replace unmanaged launcher: {launcher}")
    state_path = root / LAUNCHER_STATE_NAME
    state_before = _snapshot_regular_file(state_path, "launcher state")
    state_payload = {
        "schema": LAUNCHER_STATE_SCHEMA,
        "launcher_path": str(launcher),
    }
    state_candidate = (json.dumps(state_payload, indent=2) + "\n").encode("utf-8")
    launcher_installation: list[_FileSnapshot] = []
    state_installation: list[_FileSnapshot] = []
    try:
        if launcher_before.content != candidate:
            _write_launcher_file(
                launcher,
                candidate,
                expected=launcher_before,
                installed_result=launcher_installation,
            )
        # A plain pointer so a managed dispatch can find the PATH-visible
        # launcher (cli._managed_launcher_path); 0.1.x files carried more
        # fields, which readers ignore.
        _write_launcher_state(
            state_path,
            state_candidate,
            expected=state_before,
            installed_result=state_installation,
        )
    except Exception as failure:
        rollback_errors: list[str] = []
        if state_installation:
            try:
                _restore_file_snapshot(
                    state_path,
                    state_before,
                    state_installation[-1],
                    "launcher state",
                )
            except RuntimeLayoutError as error:
                rollback_errors.append(str(error))
        if launcher_installation:
            try:
                _restore_file_snapshot(
                    launcher,
                    launcher_before,
                    launcher_installation[-1],
                    "external launcher",
                    maximum_size=MAX_LAUNCHER_SIZE,
                )
            except RuntimeLayoutError as error:
                rollback_errors.append(str(error))
        if rollback_errors:
            raise RuntimeLayoutError(
                f"cannot install external launcher ({failure}); rollback incomplete: "
                + "; ".join(rollback_errors)
            ) from failure
        if isinstance(failure, OSError):
            raise RuntimeLayoutError(
                f"cannot install external launcher: {failure}"
            ) from failure
        raise


def install_checkout_launcher(launcher: Path, python: Path, command: Path) -> None:
    launcher = _canonical_file_path(Path(launcher), "external launcher")
    python = _validate_launcher_path(Path(python), "Python interpreter")
    command = _validate_launcher_path(Path(command), "launcher command")
    try:
        checkout_root = command.parent.parent.resolve(strict=True)
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeLayoutError(
            f"cannot resolve checkout root for {command}: {error}"
        ) from error
    if launcher.is_relative_to(checkout_root):
        raise RuntimeLayoutError(
            "external launcher must be outside the source checkout"
        )
    # Snapshot once and write against it: a second independent read would
    # let an unmanaged file that appeared in between be replaced unchecked.
    before = _snapshot_regular_file(
        launcher,
        "external launcher",
        maximum_size=MAX_LAUNCHER_SIZE,
    )
    if before.content is not None and not _known_launcher(before.content, command):
        raise RuntimeLayoutError(f"refusing to replace unmanaged launcher: {launcher}")
    _write_launcher_file(
        launcher,
        managed_launcher_content(python, command).encode("utf-8"),
        expected=before,
    )
