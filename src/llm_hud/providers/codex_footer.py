"""Explicit, reversible selection of the user-level Codex status line."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from llm_hud.paths import codex_config_path, provider_journal_path, provider_state_path
from llm_hud.providers.base import (
    Result,
    is_recognized_launcher_name,
    recover_interrupted_transaction,
    run_install_transaction,
    run_uninstall_transaction,
)
from llm_hud.providers.codex import (
    CodexProvider,
    _load_config_snapshot,
    _mcp_launcher_available,
    _validate_installation_state,
    STATE_SCHEMAS as NATIVE_SCHEMAS,
)
from llm_hud.providers.codex_payload import STATUSLINE_TOOL
from llm_hud.storage import (
    ContentChangedError,
    ProviderLock,
    StateFileError,
    atomic_write_provider_state,
    atomic_write_text,
    read_provider_state,
    resolve_file_target,
    restore_provider_state,
    validate_state_path,
    validate_text_snapshot,
)
from llm_hud.toml_edit import remove_key, set_field

ID = "codex-footer"
STATE_SCHEMAS = frozenset((1,))
SERVER = "llm-hud"
MCP = {"server": SERVER, "tool": STATUSLINE_TOOL}
SELECTION = "status_line_provider"


def _valid_choice(choice: object) -> bool:
    return (
        choice is None
        or choice == "default"
        or (
            isinstance(choice, dict)
            and set(choice) == {"server", "tool"}
            and all(isinstance(v, str) and v for v in choice.values())
        )
    )


def _valid_registration(server: object) -> bool:
    if not isinstance(server, dict) or set(server) != {"command", "args"}:
        return False
    cmd, args = server["command"], server["args"]
    if not isinstance(cmd, str) or not isinstance(args, list):
        return False
    if Path(cmd).name.lower() in ("bash", "bash.exe") and args:
        cmd, args = args[0], args[1:]
    return (
        isinstance(cmd, str)
        and Path(cmd).is_absolute()
        and is_recognized_launcher_name(Path(cmd).name)
        and args == ["mcp", "codex"]
    )


def _validate(state: dict[str, Any]) -> None:
    if (
        "original" not in state
        or not _valid_choice(state["original"])
        or state.get("installed") not in (MCP, "default")
        or "created_server" not in state
    ):
        raise StateFileError("invalid Codex footer recovery record")
    created = state["created_server"]
    if created is not None and (
        state["installed"] != MCP or not _valid_registration(created)
    ):
        raise StateFileError("invalid Codex footer server record")


def _registration(launcher: str) -> dict[str, Any]:
    path = Path(launcher).absolute()
    if (
        not path.is_file()
        or not os.access(path, os.X_OK)
        or not is_recognized_launcher_name(path.name)
    ):
        raise ValueError("cannot find an executable llm-hud launcher")
    args = ["mcp", "codex"]
    if os.name == "nt" and path.suffix.lower() != ".exe":
        bash = shutil.which("bash")
        if not bash:
            raise ValueError("Git Bash is required for the Windows shell launcher")
        return {"command": bash, "args": [path.as_posix(), *args]}
    return {"command": str(path), "args": args}


def _check_support() -> None:
    """Ask Codex to parse a minimal temporary config, without loading any servers."""
    exe = CodexProvider().executable()
    if not exe:
        raise ValueError("codex CLI was not detected")
    with tempfile.TemporaryDirectory(prefix="llm-hud-probe-") as directory:
        root = Path(directory)
        (root / "config.toml").write_text(
            set_field("", "tui", SELECTION, MCP), encoding="utf-8"
        )
        try:
            result = subprocess.run(
                [exe, "app-server", "--strict-config", "--print-startup-config"],
                env={**os.environ, "CODEX_HOME": directory},
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("Codex configuration probe timed out") from None
        if result.returncode:
            raise ValueError(
                "Codex did not accept status_line_provider. Check its version and /statusline."
            )


def _current(config: dict[str, Any]) -> tuple[object, object]:
    tui = config.get("tui", {})
    servers = config.get("mcp_servers", {})
    if not isinstance(tui, dict) or not isinstance(servers, dict):
        raise ValueError("tui and mcp_servers must be TOML tables")
    selection = tui.get(SELECTION)
    if not _valid_choice(selection):
        raise ValueError("unsupported tui.status_line_provider. Left it untouched.")
    return selection, servers.get(SERVER)


def _matches(
    state: dict[str, Any], choice: object, server: object, *, original: bool
) -> bool:
    expected = state["original" if original else "installed"]
    created = state["created_server"]
    return choice == expected and (
        created is None or server == (None if original else created)
    )


def _read_state(path: Path) -> dict[str, Any] | None:
    state = read_provider_state(
        provider_state_path(ID), supported_schemas=STATE_SCHEMAS
    )
    if state is not None:
        validate_state_path(state, "config_path", path)
        _validate(state)
    return state


def check_record(path: Path, config: dict[str, Any]) -> None:
    if provider_journal_path(ID).exists():
        raise StateFileError(
            "interrupted footer change. Retry llm-hud codex-footer restore."
        )
    state = _read_state(path)
    if state and not _matches(state, *_current(config), original=False):
        raise StateFileError(
            "Codex footer changed after setup. Review llm-hud codex-footer status."
        )


def _status() -> Result:
    path = codex_config_path()
    _, config, _ = _load_config_snapshot()
    choice, server = _current(config)
    if provider_journal_path(ID).exists():
        raise StateFileError(
            "interrupted footer change. Retry the last operation to recover."
        )
    state = _read_state(path)
    if state and not _matches(state, choice, server, original=False):
        return Result(
            ID,
            "conflict",
            "Footer settings changed outside LLM HUD. Review /statusline.",
        )
    if choice == MCP:
        if not _mcp_launcher_available(server):
            raise StateFileError(
                "Missing or disabled LLM HUD MCP registration or launcher."
            )
        mode = "LLM HUD MCP"
    elif choice in (None, "default"):
        mode = "native"
    else:
        mode = "other MCP provider"
    backup = "restore available" if state else "no managed change"
    return Result(
        ID,
        "skipped",
        f"{mode} in {path}. {backup}. Profiles may override this selection.",
    )


def _change(action: str, launcher: str) -> Result:
    path = codex_config_path()
    target = resolve_file_target(path)
    text, config, snapshot = _load_config_snapshot(target=target)
    native = read_provider_state(
        provider_state_path("codex"), supported_schemas=NATIVE_SCHEMAS
    )
    if native is not None:
        validate_state_path(native, "config_path", path)
        _validate_installation_state(native)
    choice, server = _current(config)
    state_path, journal = provider_state_path(ID), provider_journal_path(ID)
    recover_interrupted_transaction(
        state_path,
        journal,
        lambda state: _matches(state, choice, server, original=False),
        config_matches_original=lambda state: _matches(
            state, choice, server, original=True
        ),
        supported_schemas=STATE_SCHEMAS,
        path_key="config_path",
        current_config_path=path,
        validate_state=_validate,
        write_state=atomic_write_provider_state,
        restore_state=restore_provider_state,
    )
    previous = _read_state(path)
    if not previous and action == "restore":
        return Result(
            ID, "skipped", "No managed footer change. Left Codex settings untouched."
        )
    if not previous and action == "native" and choice in (None, "default"):
        return Result(ID, "skipped", "Already using native status line items.")
    if previous and not _matches(previous, choice, server, original=False):
        if not _matches(previous, choice, server, original=True):
            return Result(
                ID,
                "conflict",
                "Footer or registration changed. Kept the configuration and backup.",
            )
        validate_text_snapshot(path, expected_target=target, expected_content=snapshot)
        state_path.unlink()
        if action == "restore":
            return Result(ID, "uninstalled", "Footer already restored.")
        previous = None
    original = previous["original"] if previous else choice
    created = previous["created_server"] if previous else None
    updated = text
    if action == "enable":
        requested = _registration(launcher)
        if server is not None and server != requested and created is None:
            return Result(
                ID,
                "conflict",
                "Existing mcp_servers.llm-hud differs. Left it untouched.",
            )
        if server != requested:
            updated = set_field(updated, "mcp_servers", SERVER, requested)
            created = requested
        desired = MCP
    else:
        desired = original if action == "restore" else "default"
        if created is not None:
            updated = remove_key(updated, "mcp_servers", SERVER)
            created = None

    if choice != desired:
        updated = (
            remove_key(updated, "tui", SELECTION)
            if desired is None
            else set_field(updated, "tui", SELECTION, desired)
        )
    restoring = action == "restore" or (
        previous is not None and desired == original and created is None
    )
    if updated == text and not restoring:
        return Result(ID, "skipped", "Already selected. No settings changed.")

    def write_config() -> None:
        atomic_write_text(
            path, updated, expected_target=target, expected_content=snapshot
        )

    if restoring:
        assert previous is not None
        failure = run_uninstall_transaction(
            ID,
            state_path,
            journal,
            previous_state=previous,
            write_state=atomic_write_provider_state,
            write_config=write_config,
        )
        return failure or Result(
            ID, "uninstalled", "Restored the previous footer. Restart Codex."
        )
    pending = {
        "schema": 1,
        "config_path": str(target),
        "original": original,
        "installed": desired,
        "created_server": created,
    }
    _validate(pending)
    failure = run_install_transaction(
        ID,
        state_path,
        journal,
        previous_state=previous,
        pending_state=pending,
        write_state=atomic_write_provider_state,
        restore_state=restore_provider_state,
        write_config=write_config,
    )
    name = "LLM HUD MCP" if action == "enable" else "native"
    return failure or Result(
        ID,
        "installed",
        f"Selected {name}. Restart Codex. Use llm-hud codex-footer restore to undo.",
    )


def codex_footer(action: str, launcher: str) -> Result:
    try:
        if action == "status":
            return _status()
        if action not in ("enable", "native", "restore"):
            raise ValueError("unknown footer action")
        if action != "restore":
            _check_support()
        # Both integrations edit the same config, so use the same lock.
        with ProviderLock(provider_state_path("codex")):
            if provider_journal_path("codex").exists():
                raise StateFileError(
                    "Recover the interrupted Codex installation before changing the footer."
                )
            return _change(action, launcher)
    except ContentChangedError as error:
        return Result(ID, "conflict", str(error))
    except (ValueError, OSError, RuntimeError) as error:
        return Result(ID, "error", str(error))
