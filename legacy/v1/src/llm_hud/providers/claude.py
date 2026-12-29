from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from typing import Any

from llm_hud.hud import render_hud
from llm_hud.paths import (
    claude_settings_path,
    provider_journal_path,
    provider_state_path,
)
from llm_hud.preferences import active_style
from llm_hud.providers import CAPABILITIES
from llm_hud.providers.base import (
    Result,
    TransactionalProvider,
    is_recognized_launcher_name,
    parse_renderer_argv,
    recover_interrupted_transaction,
    run_install_transaction,
    run_uninstall_transaction,
)
from llm_hud.providers.claude_payload import (
    STATUS_LINE_GUTTER as STATUS_LINE_GUTTER,
    parsed_limits,
    snapshot_from_payload,
    render_footer as render_footer,
)
from llm_hud.providers.observations import (
    MAX_OBSERVATION_BYTES as MAX_OBSERVATION_BYTES,
    OBSERVATION_SCHEMA as OBSERVATION_SCHEMA,
    record_observations as _record_observations,
)
from llm_hud.providers.payload import decode_payload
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

# State ABI: an upgrade leaves provider state written by the previous release,
# so the new release must keep reading the older schemas it can encounter.
# Schema 1 remains readable because existing installations may still contain it.
# Bump the written schema only together with tests/test_state_abi.py.
STATE_SCHEMAS = frozenset((1, 2))

# Claude Code only re-runs the status-line command on session events unless
# statusLine.refreshInterval asks for a timer, so without one the HUD freezes
# between assistant messages and can keep showing a window that has already
# reset.  Seconds; the user's own value always wins.
DEFAULT_REFRESH_INTERVAL = 30


def _matches_original(settings: dict[str, Any], state: dict[str, Any]) -> bool:
    """The live settings hold exactly the pre-installation statusLine."""
    present = "statusLine" in settings
    if present != bool(state.get("original_present")):
        return False
    return not present or settings.get("statusLine") == state.get(
        "original_status_line"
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
        installed = _installed_status_line_from_state(state)
        return installed is not None and settings.get("statusLine") == installed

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


def _parse_renderer_command(
    command: object,
    *,
    provider_id: str = "claude",
    allow_self_variants: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...], str] | None:
    if not isinstance(command, str) or not command.strip():
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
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
    if not _is_llm_hud_command(
        value.get("command"), installed_command=installed_command
    ):
        return False
    if not set(value).issubset({"type", "command", "refreshInterval"}):
        return False
    if value.get("type", "command") != "command":
        return False
    return (
        value.get("refreshInterval", DEFAULT_REFRESH_INTERVAL)
        == DEFAULT_REFRESH_INTERVAL
    )


def _is_any_llm_hud_render_command(
    command: object, *, installed_command: object = None
) -> bool:
    for pid in ("claude", "agy"):
        parsed = _parse_renderer_command(
            command, provider_id=pid, allow_self_variants=True
        )
        if parsed is None:
            continue
        if is_recognized_launcher_name(parsed[2]):
            return True
        if pid == "claude" and isinstance(installed_command, str):
            installed_parsed = _parse_renderer_command(installed_command)
            if installed_parsed is not None and parsed[:2] == installed_parsed[:2]:
                return True
    return False


def _executable_problem(executable: str, label: str = "launcher") -> str | None:
    if os.sep not in executable and (os.altsep is None or os.altsep not in executable):
        import shutil

        resolved = shutil.which(executable)
        return None if resolved is not None else f"{label} is not on PATH: {executable}"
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
        path = Path(script).expanduser()
        if not path.exists():
            return f"launcher does not exist: {path}"
        if not path.is_file():
            return f"launcher is not a regular file: {path}"
    return None


def _load_settings_snapshot(
    path: Path, *, target: Path | None = None
) -> tuple[dict[str, Any], bytes | None]:
    target = target or resolve_file_target(path)
    text, snapshot = read_text_snapshot(target)
    if snapshot is None:
        return {}, None
    if text.startswith("\ufeff"):
        # Surface the actual problem instead of a parser error pointing at
        # line 1 column 1.
        raise ValueError(
            f"Claude settings {path} begin with a UTF-8 byte order mark; "
            "save the file without a BOM and retry"
        )
    payload = loads_json_strict(text)
    if not isinstance(payload, dict):
        raise ValueError(f"Claude settings must be a JSON object: {path}")
    return payload, snapshot


def _load_settings(path: Path, *, target: Path | None = None) -> dict[str, Any]:
    settings, _ = _load_settings_snapshot(path, target=target)
    return settings


def _configured_status_line(
    value: object, command: str, *, drop_refresh_interval: bool = False
) -> dict[str, Any]:
    configured = dict(value) if isinstance(value, dict) else {}
    configured.update({"type": "command", "command": command})
    if drop_refresh_interval:
        configured.pop("refreshInterval", None)
    elif "refreshInterval" not in configured:
        configured["refreshInterval"] = DEFAULT_REFRESH_INTERVAL
    return configured


def _status_line_command(command_path: str) -> str:
    # Claude runs status-line commands through Git Bash on Windows. Forward
    # slashes avoid Git Bash interpreting an unquoted backslash as an escape.
    if os.name == "nt":
        command_path = command_path.replace("\\", "/")
    return shlex.join((command_path, "render", "claude"))


def _installed_status_line_from_state(state: object) -> dict[str, Any] | None:
    if not isinstance(state, dict):
        return None
    command = state.get("installed_command")
    if not isinstance(command, str) or not command:
        return None
    installed = state.get("installed_status_line")
    if state.get("schema") == 2:
        return dict(installed) if isinstance(installed, dict) else None
    # Schema 1 did not store the complete installed value, but it can be
    # reconstructed deterministically from the saved original and command.
    # Schema-1 installs also stripped refreshInterval, so the reconstruction
    # must strip it too or existing installs would stop matching on disk.
    if state.get("schema") == 1:
        return _configured_status_line(
            state.get("original_status_line"), command, drop_refresh_interval=True
        )
    return None


def _validate_installation_state(state: dict[str, Any]) -> None:
    if not isinstance(state.get("original_present"), bool):
        raise StateFileError("installation state has no valid original_present flag")
    if "original_status_line" not in state:
        raise StateFileError("installation state has no original_status_line")
    installed = _installed_status_line_from_state(state)
    if installed is None:
        raise StateFileError("installation state is incomplete")
    if _parse_renderer_command(state.get("installed_command")) is None:
        raise StateFileError("installation state has an invalid installed_command")
    if state["schema"] == 2 and (
        installed.get("type") != "command"
        or installed.get("command") != state.get("installed_command")
    ):
        raise StateFileError("installation state has inconsistent installed_status_line")


def _delegate_output(raw: bytes, state: dict[str, Any], timeout: float = 5.0) -> str:
    original = state.get("original_status_line")
    if not isinstance(original, dict):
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
    from llm_hud.providers.delegation import delegate

    return delegate(raw, command, timeout, git_bash=True)


def render(raw: bytes, color: bool | None = None) -> str:
    payload = decode_payload(raw)
    limits = parsed_limits(payload)
    if color is None:
        color = not bool(os.environ.get("NO_COLOR"))
    try:
        ages = _record_observations(limits, time.time())
    except (OSError, RuntimeError, ValueError):
        # Staleness is an enhancement; a HUD without it still beats no HUD.
        ages = {}
    try:
        state = read_provider_state(
            provider_state_path("claude"), supported_schemas=STATE_SCHEMAS
        )
        if state is not None:
            validate_state_path(state, "settings_path", claude_settings_path())
            _validate_installation_state(state)
    except (OSError, RuntimeError, ValueError):
        state = None
    installed = _installed_status_line_from_state(state) or {}
    padding = installed.get("padding")
    snapshot = snapshot_from_payload(
        payload, ages=ages, limits=limits,
        padding=padding if type(padding) is int and padding > 0 else 0,
    )
    footer = render_hud(snapshot, color=color, style=active_style("claude"))
    delegated = _delegate_output(raw, state or {})
    return f"{delegated}\n{footer}" if delegated else footer


class ClaudeProvider(TransactionalProvider):
    id = "claude"
    capabilities = CAPABILITIES[id]
    command = capabilities.command

    def _prepare_install(self, command_path: str, *, dry_run: bool) -> Result:
        settings_path = claude_settings_path()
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
            if not dry_run:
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
        current = settings.get("statusLine")

        if existing_state is not None:
            previous_installed = _installed_status_line_from_state(existing_state)
            assert previous_installed is not None
            if current != previous_installed and not _matches_original(
                settings, existing_state
            ):
                return self._conflict(settings_path, "statusLine")
            # current matches either the installed value (normal reconfigure)
            # or the pre-install original (interrupted install or manual
            # revert); both are safe to configure from the saved original.
            original_present = bool(existing_state.get("original_present"))
            original_status_line = existing_state.get("original_status_line")
        elif _is_unmodified_managed_status_line(
            current, installed_command=installed_command
        ):
            # Recognize our own unmodified renderer even under a custom launcher
            # name so a reinstall after --forget cannot record it as the original,
            # while still preserving user-customized flags, padding, or intervals.
            original_present = False
            original_status_line = None
        else:
            original_present = "statusLine" in settings
            original_status_line = current

        configured = _configured_status_line(current, installed_command)

        state = {
            "schema": 2,
            "settings_path": str(settings_target),
            "original_present": original_present,
            "original_status_line": original_status_line,
            "installed_command": installed_command,
            "installed_status_line": configured,
        }

        if dry_run:
            fields = f"statusLine.command = {installed_command}"
            if not isinstance(current, dict) or "refreshInterval" not in current:
                fields += f", refreshInterval = {DEFAULT_REFRESH_INTERVAL}"
            if original_present:
                fields += ", preserve original statusLine for recovery"
            return self._plan(
                settings_path,
                fields,
                present=settings_snapshot is not None,
                changed=current != configured,
                previous=existing_state,
                pending=state,
            )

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
        settings_path = claude_settings_path()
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

        current = settings.get("statusLine")
        installed = _installed_status_line_from_state(state)
        assert installed is not None
        if current != installed:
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
            return self._conflict(settings_path, "statusLine")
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
            path = claude_settings_path()
            problem = self._interrupted_journal_problem()
        except (OSError, RuntimeError) as error:
            return False, str(error)
        if problem is not None:
            return False, problem
        try:
            settings = _load_settings(path)
        except (OSError, RuntimeError, json.JSONDecodeError, ValueError) as error:
            return False, str(error)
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
        if not _is_llm_hud_command(
            command, installed_command=installed_command
        ):
            return False, f"LLM HUD statusLine command was not found in {path}"
        if state is None:
            return (
                False,
                f"LLM HUD command is present in {path}, but installation state is missing; "
                "run llm-hud install to repair it",
            )
        installed = _installed_status_line_from_state(state)
        if value != installed:
            return False, f"statusLine changed after installation in {path}"
        problem = _launcher_problem(command)
        if problem is not None:
            return False, f"{problem}; configured in {path}"
        return True, f"{path}; launcher is executable"

    def render(self, raw: bytes, no_color: bool = False) -> str:
        return render(raw, color=False if no_color else None)
