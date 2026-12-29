from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from llm_hud.paths import provider_journal_path, provider_state_path
from llm_hud.storage import (
    ContentChangedError,
    ProviderLock,
    StateFileError,
    read_provider_journal,
    read_provider_state,
    validate_state_path,
)


RESULT_STATUSES = frozenset(
    (
        "installed",
        "uninstalled",
        "skipped",
        "builtin",
        "conflict",
        "forgotten",
        "error",
        "planned",
        "unchanged",
    )
)

# Exported into delegated user status-line commands so a wrapper script that
# calls back into `llm-hud render` stops at depth 1 instead of fork-looping.
DELEGATION_ENV_VAR = "LLM_HUD_DELEGATING"

_LAUNCHER_NAMES = frozenset(
    ("llm-hud", "llm-hud.exe", "llm-hud.cmd", "llm-hud.bat", "llm-hud-dispatcher")
)
_PYTHON_SHORT_FLAGS = frozenset(("-I", "-B", "-u", "-E", "-s", "-S", "-O", "-OO"))
_PYTHON_NAME_RE = re.compile(
    r"^(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.(?:exe|cmd|bat))?$",
    re.IGNORECASE,
)
_ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")


def _basename(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name


def _is_python_executable(executable: str) -> bool:
    return bool(_PYTHON_NAME_RE.match(_basename(executable)))


def _is_valid_render_tail(
    tail: list[str], provider_id: str, *, allow_flags: bool = False
) -> bool:
    if not allow_flags:
        return tail == ["render", provider_id]
    if len(tail) < 2 or tail[0] != "render":
        return False
    rest = tail[1:]
    return rest.count(provider_id) == 1 and all(
        arg in (provider_id, "--no-color") for arg in rest
    )


def parse_renderer_argv(
    argv: list[str],
    provider_id: str,
    *,
    allow_self_variants: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...], str] | None:
    """Return (executables, scripts, launcher_basename) for a render argv.

    With ``allow_self_variants=False`` (the default), only the canonical command
    shapes written by ``llm-hud install`` match so user-authored configurations
    such as ``llm-hud render claude --no-color`` are preserved as originals and
    restored on uninstall.  With ``allow_self_variants=True``, delegation
    recognizes flags, ``python -m llm_hud``, and leading ``VAR=val`` prefixes so
    rendering never recurses into itself.
    """
    tokens = list(argv)
    if allow_self_variants:
        if tokens and _basename(tokens[0]).lower() in ("env", "env.exe"):
            tokens = tokens[1:]
        while tokens and _ENV_ASSIGNMENT_RE.match(tokens[0]):
            tokens = tokens[1:]
    if len(tokens) < 3:
        return None
    for index in range(1, len(tokens) - 1):
        if tokens[index] != "render" or not _is_valid_render_tail(
            tokens[index:], provider_id, allow_flags=allow_self_variants
        ):
            continue
        prefix = tokens[:index]
        if len(prefix) == 1:
            exe = prefix[0]
            if not exe or exe.startswith("-"):
                continue
            return (exe,), (), _basename(exe)
        if not allow_self_variants:
            if (
                len(prefix) == 4
                and prefix[1:3] == ["-I", "-B"]
                and prefix[0]
                and prefix[3]
                and not prefix[3].startswith("-")
            ):
                return (prefix[0],), (prefix[3],), _basename(prefix[3])
            continue
        if (
            len(prefix) >= 3
            and prefix[-2] == "-m"
            and prefix[-1] in ("llm_hud", "llm_hud.cli")
            and _is_python_executable(prefix[0])
            and all(flag in _PYTHON_SHORT_FLAGS for flag in prefix[1:-2])
        ):
            return (prefix[0],), (), "llm-hud"
        if len(prefix) >= 2:
            exe = prefix[0]
            py_flags = prefix[1:-1]
            script = prefix[-1]
            if not exe or not script or script.startswith("-"):
                continue
            if all(flag in _PYTHON_SHORT_FLAGS for flag in py_flags) and (
                py_flags == ["-I", "-B"] or _is_python_executable(exe)
            ):
                return (exe,), (script,), _basename(script)
    return None


def is_recognized_launcher_name(name: str) -> bool:
    return name.lower() in _LAUNCHER_NAMES


@dataclass(frozen=True)
class Result:
    provider: str
    status: str
    message: str

    def __post_init__(self) -> None:
        if self.status not in RESULT_STATUSES:
            raise ValueError(f"unknown result status: {self.status}")

    @property
    def failed(self) -> bool:
        """Statuses that must make the CLI exit non-zero."""
        return self.status in ("error", "conflict")


@dataclass(frozen=True)
class ProviderCapabilities:
    class_name: str
    command: str
    integration: Literal["command", "native", "builtin"]
    persistent_metrics: tuple[str, ...]
    on_demand_metrics: tuple[str, ...] = ()
    watch: bool = False
    mcp: bool = False
    minimum_version: tuple[int, int, int] | None = None


def _validate_journaled_state(
    candidate: dict[str, Any],
    *,
    label: str,
    journal_path: Path,
    supported_schemas: frozenset[int],
    path_key: str,
    current_config_path: Path,
    validate_state: Callable[[dict[str, Any]], None],
) -> None:
    schema = candidate.get("schema")
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise StateFileError(
            f"installation journal {label} has no valid schema: {journal_path}"
        )
    if schema not in supported_schemas:
        newest = max(supported_schemas)
        if schema > newest:
            detail = f"schema {schema} is newer than supported schema {newest}"
        else:
            detail = f"schema {schema} is not supported"
        raise StateFileError(
            f"installation journal {label} {journal_path} {detail}"
        )
    validate_state_path(candidate, path_key, current_config_path)
    validate_state(candidate)


def recover_interrupted_transaction(
    state_path: Path,
    journal_path: Path,
    config_matches_installed: Callable[[dict[str, Any]], bool],
    *,
    config_matches_original: Callable[[dict[str, Any]], bool],
    supported_schemas: frozenset[int],
    path_key: str,
    current_config_path: Path,
    validate_state: Callable[[dict[str, Any]], None],
    write_state: Callable[[Path, Any], None],
    restore_state: Callable[[Path, dict[str, Any] | None], None],
) -> None:
    """Commit or roll back a provider transaction interrupted mid-write.

    Fail closed before touching disk whenever an existing state file or
    journaled state carries an unsupported/future schema or targets a different
    provider configuration path than ``current_config_path``.
    """
    journal = read_provider_journal(journal_path)
    if journal is None:
        return

    existing_on_disk = read_provider_state(
        state_path, supported_schemas=supported_schemas
    )
    if existing_on_disk is not None:
        validate_state_path(existing_on_disk, path_key, current_config_path)
        validate_state(existing_on_disk)

    previous = journal.get("previous_state")
    pending = journal.get("pending_state")
    op = journal.get("op")
    if op == "install" and not isinstance(pending, dict):
        raise StateFileError(
            f"installation journal has no pending_state for install: {journal_path}"
        )
    if op == "uninstall" and not isinstance(previous, dict):
        raise StateFileError(
            f"installation journal has no previous_state for uninstall: {journal_path}"
        )
    for label, candidate in (("previous_state", previous), ("pending_state", pending)):
        if isinstance(candidate, dict):
            _validate_journaled_state(
                candidate,
                label=label,
                journal_path=journal_path,
                supported_schemas=supported_schemas,
                path_key=path_key,
                current_config_path=current_config_path,
                validate_state=validate_state,
            )

    if op == "install":
        assert isinstance(pending, dict)
        if config_matches_installed(pending):
            write_state(state_path, pending)
        elif isinstance(previous, dict) and config_matches_installed(previous):
            restore_state(state_path, previous)
        elif config_matches_original(pending):
            restore_state(
                state_path, previous if isinstance(previous, dict) else None
            )
        else:
            # The install write landed and the user subsequently adjusted the
            # live configuration (e.g. added padding): keep pending_state so
            # the saved pre-install backup is never discarded.
            write_state(state_path, pending)
        journal_path.unlink(missing_ok=True)
        return

    assert op == "uninstall" and isinstance(previous, dict)
    if config_matches_original(previous) and not config_matches_installed(previous):
        state_path.unlink(missing_ok=True)
    else:
        write_state(state_path, previous)
    journal_path.unlink(missing_ok=True)


def run_install_transaction(
    provider_id: str,
    state_path: Path,
    journal_path: Path,
    *,
    previous_state: dict[str, Any] | None,
    pending_state: dict[str, Any],
    write_state: Callable[[Path, Any], None],
    restore_state: Callable[[Path, dict[str, Any] | None], None],
    write_config: Callable[[], None],
) -> Result | None:
    """Write journal, then state, then configuration; roll back on failure.

    Returns ``None`` once the transaction committed so the caller supplies its
    own success Result.  The state writers are parameters instead of imports
    so each provider module stays the single seam through which all of its
    state writes flow.
    """
    journal = {
        "schema": 1,
        "op": "install",
        "previous_state": previous_state,
        "pending_state": pending_state,
    }
    state_written = False
    try:
        write_state(journal_path, journal)
        write_state(state_path, pending_state)
        state_written = True
        write_config()
    except OSError as error:
        try:
            if state_written:
                restore_state(state_path, previous_state)
            journal_path.unlink(missing_ok=True)
        except OSError as rollback_error:
            return Result(
                provider_id,
                "error",
                f"{error}; also failed to restore installation state: "
                f"{rollback_error}",
            )
        status = "conflict" if isinstance(error, ContentChangedError) else "error"
        return Result(provider_id, status, str(error))
    try:
        journal_path.unlink(missing_ok=True)
    except OSError:
        pass  # the next operation recovers a stale journal
    return None


def run_uninstall_transaction(
    provider_id: str,
    state_path: Path,
    journal_path: Path,
    *,
    previous_state: dict[str, Any],
    write_state: Callable[[Path, Any], None],
    write_config: Callable[[], None],
) -> Result | None:
    """Write journal, restore configuration, then drop state and journal.

    Returns ``None`` once the transaction committed so the caller supplies its
    own success Result.  ``write_state`` is a parameter for the same reason as
    in ``run_install_transaction``.
    """
    journal = {
        "schema": 1,
        "op": "uninstall",
        "previous_state": previous_state,
        "pending_state": None,
    }
    try:
        write_state(journal_path, journal)
        write_config()
        state_path.unlink(missing_ok=True)
        journal_path.unlink(missing_ok=True)
    except ContentChangedError as error:
        try:
            journal_path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            return Result(
                provider_id,
                "error",
                f"{error}; also failed to clear transaction journal: "
                f"{cleanup_error}",
            )
        return Result(provider_id, "conflict", str(error))
    except OSError as error:
        return Result(provider_id, "error", str(error))
    return None


class Provider:
    id: str
    command: str
    capabilities: ProviderCapabilities

    def executable(self) -> str | None:
        override = os.environ.get(f"LLM_HUD_{self.id.upper()}_BIN")
        if override is not None:
            return override or None
        import shutil

        return shutil.which(self.command)

    def available(self) -> bool:
        return self.executable() is not None

    def has_recovery_records(self) -> bool:
        return False

    def install(self, command_path: str, *, dry_run: bool = False) -> Result:
        raise NotImplementedError

    def uninstall(self) -> Result:
        raise NotImplementedError

    def forget(self) -> Result:
        """Abandon saved installation state without touching provider config."""
        journal_removed = False
        try:
            path = provider_state_path(self.id)
            journal_path = provider_journal_path(self.id)
            with ProviderLock(path):
                try:
                    journal_path.unlink()
                    journal_removed = True
                except FileNotFoundError:
                    pass
                path.unlink()
        except FileNotFoundError:
            if journal_removed:
                return Result(
                    self.id,
                    "forgotten",
                    f"abandoned interrupted transaction journal {journal_path}; "
                    "no installation state",
                )
            return Result(self.id, "skipped", "no installation state")
        except (OSError, RuntimeError) as error:
            return Result(self.id, "error", str(error))
        if journal_removed:
            return Result(
                self.id,
                "forgotten",
                f"abandoned installation state {path} and its interrupted "
                "transaction journal",
            )
        return Result(self.id, "forgotten", f"abandoned installation state {path}")

    def configured(self) -> tuple[bool, str]:
        raise NotImplementedError

    def render(self, raw: bytes, no_color: bool = False) -> str:
        del raw, no_color
        raise NotImplementedError(f"{self.id} does not support external HUD rendering")


class TransactionalProvider(Provider):
    """A provider whose install/uninstall are journaled config transactions."""

    def _conflict(self, path: Path, field: str) -> Result:
        return Result(
            self.id, "conflict",
            f"{field} was customized after installation in {path}. "
            f"Kept the file and backup. Review the change before retrying. "
            f"Only to abandon this backup, run llm-hud uninstall --provider {self.id} --forget",
        )

    def has_recovery_records(self) -> bool:
        """A removed CLI can still have pending work or a damaged backup."""
        try:
            for path in (provider_state_path(self.id), provider_journal_path(self.id)):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                return True
        except (OSError, RuntimeError):
            return True
        return False

    def install(self, command_path: str, *, dry_run: bool = False) -> Result:
        try:
            if dry_run:
                # Even opening the lock creates a directory. Never recover or
                # consume a journal while inspecting a point-in-time snapshot.
                journal = provider_journal_path(self.id)
                try:
                    journal.lstat()
                except FileNotFoundError:
                    return self._prepare_install(command_path, dry_run=True)
                return Result(
                    self.id,
                    "conflict",
                    f"pending transaction at {journal}. "
                    "Recover it before previewing installation.",
                )
            with ProviderLock(provider_state_path(self.id)):
                return self._prepare_install(command_path, dry_run=False)
        except (OSError, RuntimeError) as error:
            return Result(self.id, "error", str(error))

    def _prepare_install(self, command_path: str, *, dry_run: bool) -> Result:
        raise NotImplementedError

    def _plan(
        self,
        path: Path,
        fields: str,
        *,
        present: bool,
        changed: bool,
        previous: dict[str, Any] | None,
        pending: dict[str, Any],
    ) -> Result:
        """Describe managed values only. Never echo arbitrary config or old commands."""

        def operation(exists: bool, modified: bool) -> str:
            if not exists:
                return "create"
            return "update" if modified else "keep"

        action = operation(present, changed)
        backup = operation(previous is not None, pending != previous)
        status = "unchanged" if action == backup == "keep" else "planned"
        return Result(
            self.id,
            status,
            f"{action} {path} ({fields}). "
            f"{backup} recovery record {provider_state_path(self.id)}",
        )

    def uninstall(self) -> Result:
        try:
            with ProviderLock(provider_state_path(self.id)):
                return self._uninstall_locked()
        except (OSError, RuntimeError) as error:
            return Result(self.id, "error", str(error))

    def _uninstall_locked(self) -> Result:
        raise NotImplementedError

    def _interrupted_journal_problem(self) -> str | None:
        """configured() must fail while a transaction awaits recovery."""
        journal_path = provider_journal_path(self.id)
        if not journal_path.is_file():
            return None
        return (
            f"interrupted transaction journal {journal_path}; "
            "run llm-hud install or uninstall to recover it"
        )
