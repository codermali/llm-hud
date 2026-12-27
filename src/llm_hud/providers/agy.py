from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from llm_hud.hud import render_hud
from llm_hud.paths import (
    agy_settings_path,
    provider_journal_path,
    provider_state_path,
)
from llm_hud.preferences import active_style
from llm_hud.providers import CAPABILITIES
from llm_hud.providers.agy_command import (
    _launcher_problem,
    _parse_renderer_command,
    _status_line_command,
)
from llm_hud.providers.agy_payload import (
    _parse_iso_timestamp as _parse_iso_timestamp,
    render_footer as render_footer,
    snapshot_from_payload,
)
from llm_hud.providers.base import (
    Result,
    TransactionalProvider,
    is_recognized_launcher_name,
    recover_interrupted_transaction,
    run_install_transaction,
    run_uninstall_transaction,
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

# State ABI: bump the written schema only together with tests/test_state_abi.py.
STATE_SCHEMAS = frozenset((1,))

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


def _delegate_output(
    raw: bytes, state: dict[str, Any], timeout: float = DELEGATE_TIMEOUT_SECONDS
) -> str:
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
    from llm_hud.providers.delegation import delegate

    return delegate(raw, command, timeout, git_bash=False)


def render(raw: bytes, color: bool | None = None) -> str:
    payload = decode_payload(raw)
    if color is None:
        color = not bool(os.environ.get("NO_COLOR"))
    footer = render_hud(
        snapshot_from_payload(payload), color=color, style=active_style("agy")
    )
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
    capabilities = CAPABILITIES[id]
    command = capabilities.command

    def _prepare_install(self, command_path: str, *, dry_run: bool) -> Result:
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

        current_present = "statusLine" in settings
        current = settings.get("statusLine")

        if existing_state is not None:
            previous_installed = existing_state.get("installed_status_line")
            if (
                not current_present
                or not _status_line_equals(current, previous_installed)
            ) and not _matches_original(settings, existing_state):
                return self._conflict(settings_path, "statusLine")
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

        if dry_run:
            fields = f"statusLine.command = {installed_command}"
            if isinstance(current, dict) and current.get("enabled") is False:
                fields += ", enable custom status line"
            if isinstance(current, dict) and current.get("stack_with_default"):
                fields += ", replace built-in status line"
            if original_present:
                fields += ", preserve original statusLine for recovery"
            return self._plan(
                settings_path,
                fields,
                present=settings_snapshot is not None,
                changed=not _status_line_equals(current, configured),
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
