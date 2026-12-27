from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from llm_hud.paths import (
    kiro_config_path,
    provider_journal_path,
    provider_state_path,
)
from llm_hud.providers import CAPABILITIES
from llm_hud.providers.base import (
    Result,
    TransactionalProvider,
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

SURFACES = ("tui", "lite")
SURFACE_KEYS: dict[str, str] = {
    "tui": "chat.statusLine.tui",
    "lite": "chat.statusLine.lite",
}
# Kiro CLI shows model, effort, working directory, git/jj branch, and context
# window usage by default, while hiding plan allowance usage and credit counts
# unless enabled in chat.statusLine.{tui,lite}.
MANAGED_SEGMENTS = ("usage", "credits", "sessionCredits")

# State ABI: bump the written schema only together with tests/test_state_abi.py.
STATE_SCHEMAS = frozenset((1,))


SurfaceMap = dict[str, tuple[bool, dict[str, bool]]]


def _load_config_snapshot(
    path: Path, *, target: Path | None = None
) -> tuple[dict[str, Any], bytes | None]:
    target = target or resolve_file_target(path)
    text, snapshot = read_text_snapshot(target)
    if snapshot is None:
        return {}, None
    if text.startswith("\ufeff"):
        raise ValueError(
            f"Kiro settings {path} begin with a UTF-8 byte order mark; "
            "save the file without a BOM and retry"
        )
    payload = loads_json_strict(text)
    if not isinstance(payload, dict):
        raise ValueError(f"Kiro settings must be a JSON object: {path}")
    return payload, snapshot


def _load_config(path: Path, *, target: Path | None = None) -> dict[str, Any]:
    settings, _ = _load_config_snapshot(path, target=target)
    return settings


def _validate_segments_dict(value: object, description: str) -> dict[str, bool]:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, bool) for k, v in value.items()
    ):
        raise ValueError(f"{description} must be a JSON object of boolean flags")
    return dict(value)


def _extract_surfaces(settings: dict[str, Any]) -> SurfaceMap:
    extracted: SurfaceMap = {}
    for surface in SURFACES:
        key = SURFACE_KEYS[surface]
        if key not in settings:
            extracted[surface] = (False, {})
        else:
            extracted[surface] = (True, _validate_segments_dict(settings[key], key))
    return extracted


def _with_hud(segments: dict[str, bool]) -> dict[str, bool]:
    merged = dict(segments)
    for segment in MANAGED_SEGMENTS:
        merged[segment] = True
    return merged


def _matches_original(surfaces: SurfaceMap, state: dict[str, Any]) -> bool:
    saved_surfaces = state.get("surfaces")
    if not isinstance(saved_surfaces, dict):
        return False
    for surface in SURFACES:
        entry = saved_surfaces.get(surface)
        if not isinstance(entry, dict):
            return False
        present, current = surfaces[surface]
        if present != bool(entry.get("original_present")) or current != entry.get(
            "original_segments"
        ):
            return False
    return True


def _restore_surface(
    present: bool, current: dict[str, bool], entry: dict[str, Any]
) -> tuple[bool, dict[str, bool]] | None:
    installed = entry.get("installed_segments")
    original = entry.get("original_segments")
    if not isinstance(installed, dict) or not isinstance(original, dict):
        return None
    if not present:
        return None
    for segment in MANAGED_SEGMENTS:
        if current.get(segment) is not True or installed.get(segment) is not True:
            return None
    restored = dict(current)
    for segment in MANAGED_SEGMENTS:
        if segment in original:
            restored[segment] = original[segment]
        else:
            restored.pop(segment, None)
    if entry.get("original_present") or restored:
        return True, restored
    return False, {}


def _restore_surfaces(
    surfaces: SurfaceMap, state: dict[str, Any]
) -> SurfaceMap | None:
    saved_surfaces = state.get("surfaces")
    if not isinstance(saved_surfaces, dict):
        return None
    restored: SurfaceMap = {}
    for surface in SURFACES:
        entry = saved_surfaces.get(surface)
        if not isinstance(entry, dict):
            return None
        present, current = surfaces[surface]
        candidate = _restore_surface(present, current, entry)
        if candidate is None:
            return None
        restored[surface] = candidate
    return restored


def _has_managed_segments(surfaces: SurfaceMap) -> bool:
    return all(
        surfaces[surface][0]
        and all(surfaces[surface][1].get(segment) is True for segment in MANAGED_SEGMENTS)
        for surface in SURFACES
    )


def _managed_differs_from_original(
    surfaces: SurfaceMap, state: dict[str, Any]
) -> bool:
    saved_surfaces = state.get("surfaces")
    if not isinstance(saved_surfaces, dict):
        return False
    differs = False
    for surface in SURFACES:
        entry = saved_surfaces.get(surface)
        if not isinstance(entry, dict):
            return False
        original = entry.get("original_segments")
        if not isinstance(original, dict) or not isinstance(
            entry.get("original_present"), bool
        ):
            return False
        present, current = surfaces[surface]
        orig_present = entry["original_present"]
        current_managed = {
            seg: current[seg]
            for seg in MANAGED_SEGMENTS
            if present and seg in current
        }
        original_managed = {
            seg: original[seg]
            for seg in MANAGED_SEGMENTS
            if orig_present and seg in original
        }
        if current_managed != original_managed:
            differs = True
    return differs


def _recover_interrupted(
    state_path: Path,
    journal_path: Path,
    surfaces: SurfaceMap,
    *,
    config_path: Path,
) -> None:
    """Recover an interrupted transaction from the live settings content."""

    def config_matches_installed(state: dict[str, Any]) -> bool:
        return _restore_surfaces(surfaces, state) is not None

    def config_matches_original(state: dict[str, Any]) -> bool:
        return not _managed_differs_from_original(surfaces, state)

    recover_interrupted_transaction(
        state_path,
        journal_path,
        config_matches_installed,
        config_matches_original=config_matches_original,
        supported_schemas=STATE_SCHEMAS,
        path_key="config_path",
        current_config_path=config_path,
        validate_state=_validate_installation_state,
        write_state=atomic_write_provider_state,
        restore_state=restore_provider_state,
    )


def _validate_installation_state(state: dict[str, Any]) -> None:
    saved_surfaces = state.get("surfaces")
    if not isinstance(saved_surfaces, dict) or set(saved_surfaces) != set(SURFACES):
        raise StateFileError("installation state has invalid surfaces")
    for surface in SURFACES:
        entry = saved_surfaces.get(surface)
        if not isinstance(entry, dict):
            raise StateFileError(f"installation state has invalid {surface} entry")
        if not isinstance(entry.get("original_present"), bool):
            raise StateFileError(
                f"installation state has no valid {surface}.original_present flag"
            )
        for key in ("original_segments", "installed_segments"):
            value = entry.get(key)
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and isinstance(v, bool) for k, v in value.items()
            ):
                raise StateFileError(
                    f"installation state has no valid {surface}.{key}"
                )
        if not entry["original_present"] and entry["original_segments"]:
            raise StateFileError(
                f"installation state has non-empty {surface}.original_segments "
                "when original_present is false"
            )


class KiroProvider(TransactionalProvider):
    id = "kiro"
    capabilities = CAPABILITIES[id]
    command = capabilities.command

    def _prepare_install(self, command_path: str, *, dry_run: bool) -> Result:
        del command_path
        path = kiro_config_path()
        state_path = provider_state_path(self.id)
        journal_path = provider_journal_path(self.id)
        try:
            config_target = resolve_file_target(path)
            settings, config_snapshot = _load_config_snapshot(
                path, target=config_target
            )
            surfaces = _extract_surfaces(settings)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return Result(self.id, "error", f"cannot read {path}: {error}")

        try:
            if not dry_run:
                _recover_interrupted(
                    state_path, journal_path, surfaces, config_path=path
                )
            existing_state = read_provider_state(
                state_path, supported_schemas=STATE_SCHEMAS
            )
            if existing_state is not None:
                validate_state_path(existing_state, "config_path", path)
                _validate_installation_state(existing_state)
        except (OSError, StateFileError) as error:
            return Result(self.id, "error", str(error))

        if existing_state is not None:
            restored = _restore_surfaces(surfaces, existing_state)
            if restored is not None:
                live_bases = {surface: surfaces[surface][1] for surface in SURFACES}
            elif _matches_original(surfaces, existing_state):
                live_bases = {
                    surface: dict(
                        existing_state["surfaces"][surface]["original_segments"]
                    )
                    for surface in SURFACES
                }
            else:
                return self._conflict(path, "chat.statusLine")
            originals = {
                surface: (
                    bool(existing_state["surfaces"][surface]["original_present"]),
                    dict(existing_state["surfaces"][surface]["original_segments"]),
                )
                for surface in SURFACES
            }
        else:
            originals = surfaces
            live_bases = {surface: surfaces[surface][1] for surface in SURFACES}

        state_surfaces: dict[str, dict[str, Any]] = {}
        for surface in SURFACES:
            orig_present, orig_segments = originals[surface]
            installed = _with_hud(live_bases[surface])
            state_surfaces[surface] = {
                "original_present": orig_present,
                "original_segments": orig_segments,
                "installed_segments": installed,
            }
            settings[SURFACE_KEYS[surface]] = installed

        state = {
            "schema": 1,
            "config_path": str(config_target),
            "surfaces": state_surfaces,
        }

        if dry_run:
            changes = [
                f"{SURFACE_KEYS[surface]}.{key}"
                for surface in SURFACES
                for key in MANAGED_SEGMENTS
                if surfaces[surface][1].get(key) is not True
            ]
            return self._plan(
                path,
                "enable " + ", ".join(changes)
                if changes
                else "chat.statusLine already enabled",
                present=config_snapshot is not None,
                changed=bool(changes),
                previous=existing_state,
                pending=state,
            )

        def write_config() -> None:
            atomic_write_json(
                path,
                settings,
                mode=None,
                expected_target=config_target,
                expected_content=config_snapshot,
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
        return Result(self.id, "installed", f"configured {path}")

    def _uninstall_locked(self) -> Result:
        path = kiro_config_path()
        state_path = provider_state_path(self.id)
        journal_path = provider_journal_path(self.id)
        try:
            config_target = resolve_file_target(path)
            settings, config_snapshot = _load_config_snapshot(
                path, target=config_target
            )
            surfaces = _extract_surfaces(settings)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return Result(self.id, "error", f"cannot read {path}: {error}")

        try:
            _recover_interrupted(
                state_path, journal_path, surfaces, config_path=path
            )
            state = read_provider_state(state_path, supported_schemas=STATE_SCHEMAS)
            if state is not None:
                validate_state_path(state, "config_path", path)
                _validate_installation_state(state)
        except (OSError, StateFileError) as error:
            return Result(self.id, "error", str(error))
        if state is None:
            return Result(self.id, "skipped", "no installation state")

        restored = _restore_surfaces(surfaces, state)
        if restored is None:
            if _matches_original(surfaces, state):
                try:
                    validate_text_snapshot(
                        path,
                        expected_target=config_target,
                        expected_content=config_snapshot,
                    )
                    state_path.unlink(missing_ok=True)
                except ContentChangedError as error:
                    return Result(self.id, "conflict", str(error))
                except OSError as error:
                    return Result(self.id, "error", str(error))
                return Result(
                    self.id,
                    "uninstalled",
                    "chat.statusLine already restored; removed installation state",
                )
            return self._conflict(path, "chat.statusLine")

        for surface in SURFACES:
            keep, segments = restored[surface]
            key = SURFACE_KEYS[surface]
            if keep:
                settings[key] = segments
            else:
                settings.pop(key, None)

        def write_config() -> None:
            atomic_write_json(
                path,
                settings,
                mode=None,
                expected_target=config_target,
                expected_content=config_snapshot,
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
        return Result(self.id, "uninstalled", f"restored {path}")

    def configured(self) -> tuple[bool, str]:
        try:
            path = kiro_config_path()
            problem = self._interrupted_journal_problem()
        except (OSError, RuntimeError) as error:
            return False, str(error)
        if problem is not None:
            return False, problem
        try:
            settings = _load_config(path)
            surfaces = _extract_surfaces(settings)
        except (OSError, RuntimeError, json.JSONDecodeError, ValueError) as error:
            return False, str(error)
        try:
            state = read_provider_state(
                provider_state_path(self.id), supported_schemas=STATE_SCHEMAS
            )
            if state is not None:
                validate_state_path(state, "config_path", path)
                _validate_installation_state(state)
        except (OSError, RuntimeError, StateFileError) as error:
            return False, str(error)
        detail = (
            f"{path}; checked global CLI settings only; workspace "
            ".kiro/settings/cli.json may override it at runtime"
        )
        if not _has_managed_segments(surfaces):
            if state is not None and _restore_surfaces(surfaces, state) is None:
                return False, f"chat.statusLine changed after installation in {path}"
            return False, detail
        if state is None:
            return (
                False,
                f"LLM HUD chat.statusLine settings are present in {path}, but "
                "installation state is missing; run llm-hud install to repair it",
            )
        if _restore_surfaces(surfaces, state) is None:
            return False, f"chat.statusLine changed after installation in {path}"
        return True, detail
