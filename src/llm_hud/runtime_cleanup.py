"""Quarantine, interrupted repair and pruning of versioned runtime directories."""

from __future__ import annotations

import os
import secrets
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from llm_hud.install_files import _metadata, _read_regular_bytes
from llm_hud.runtime import (
    VERSIONS_DIR_NAME,
    RuntimeLayoutError,
    RuntimeLock,
    RuntimeMetadata,
    _fsync_directory_required,
    read_activation,
    validate_release_id,
    validate_runtime,
)
from llm_hud.storage import atomic_write_text, fsync_directory

RUNTIME_TRASH_PREFIX = ".llm-hud-trash-"
RUNTIME_TRASH_RECORD_SUFFIX = ".record"
RUNTIME_TRASH_PAYLOAD_SUFFIX = ".runtime"
RUNTIME_TRASH_RECORD_VALUE = "llm-hud-runtime-trash-v1"
RUNTIME_REPAIR_BACKUP_RECORD_VALUE = "llm-hud-runtime-repair-backup-v1"
RUNTIME_TRASH_TOKEN_BYTES = 16


@dataclass(frozen=True)
class _RuntimeTrash:
    record: Path
    payload: Path
    identity: tuple[int, int]


@dataclass(frozen=True)
class _ManagedRuntimeTrash:
    record: Path
    payload: Path
    release_id: str
    repair_backup: bool
    identity: tuple[int, int] | None


def _trash_paths(versions: Path, token: str) -> tuple[Path, Path]:
    stem = f"{RUNTIME_TRASH_PREFIX}{token}"
    return (
        versions / f"{stem}{RUNTIME_TRASH_RECORD_SUFFIX}",
        versions / f"{stem}{RUNTIME_TRASH_PAYLOAD_SUFFIX}",
    )


def _trash_token(name: str, suffix: str) -> str | None:
    if not name.startswith(RUNTIME_TRASH_PREFIX) or not name.endswith(suffix):
        return None
    token = name[len(RUNTIME_TRASH_PREFIX) : -len(suffix)]
    if len(token) != RUNTIME_TRASH_TOKEN_BYTES * 2:
        return None
    try:
        bytes.fromhex(token)
    except ValueError:
        return None
    return token


def _trash_record_payload(
    release_id: str,
    token: str,
    *,
    repair_backup: bool = False,
) -> str:
    record_value = (
        RUNTIME_REPAIR_BACKUP_RECORD_VALUE
        if repair_backup
        else RUNTIME_TRASH_RECORD_VALUE
    )
    return f"{record_value} {token} {release_id}\n"


def _same_directory(path: Path, identity: tuple[int, int]) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return (
        not stat.S_ISLNK(metadata.st_mode)
        and stat.S_ISDIR(metadata.st_mode)
        and (metadata.st_dev, metadata.st_ino) == identity
    )


def _managed_runtime_trash(versions: Path, token: str) -> _ManagedRuntimeTrash | None:
    record, payload = _trash_paths(versions, token)
    try:
        raw = _read_regular_bytes(record, "runtime trash record").decode("utf-8")
    except (OSError, RuntimeLayoutError, UnicodeError):
        return None
    parts = raw.removesuffix("\n").split(" ")
    if len(parts) != 3 or parts[1] != token:
        return None
    repair_backup = parts[0] == RUNTIME_REPAIR_BACKUP_RECORD_VALUE
    if parts[0] not in {
        RUNTIME_TRASH_RECORD_VALUE,
        RUNTIME_REPAIR_BACKUP_RECORD_VALUE,
    } or raw != _trash_record_payload(
        parts[2],
        token,
        repair_backup=repair_backup,
    ):
        return None
    try:
        validate_release_id(parts[2])
        metadata = payload.lstat()
    except FileNotFoundError:
        return _ManagedRuntimeTrash(
            record,
            payload,
            parts[2],
            repair_backup,
            None,
        )
    except (OSError, RuntimeLayoutError):
        return None
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        return None
    return _ManagedRuntimeTrash(
        record,
        payload,
        parts[2],
        repair_backup,
        (metadata.st_dev, metadata.st_ino),
    )


def _restore_interrupted_runtime_repair(
    versions: Path,
    managed: _ManagedRuntimeTrash,
) -> bool:
    """Restore a repair backup only while its release name remains absent."""
    if managed.identity is None or not _same_directory(
        managed.payload, managed.identity
    ):
        return False
    destination = versions / managed.release_id
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    else:
        return False
    try:
        os.rename(managed.payload, destination)
        _fsync_directory_required(versions)
        _fsync_directory_required(versions.parent)
    except (OSError, RuntimeLayoutError):
        return False
    try:
        managed.record.unlink()
    except OSError:
        pass
    fsync_directory(versions)
    return True


def _reconcile_managed_runtime_trash(versions: Path) -> None:
    """Recover interrupted repairs, then remove discardable managed trash."""
    try:
        entries = list(os.scandir(versions))
    except OSError:
        return
    tokens = {
        token
        for entry in entries
        if (token := _trash_token(entry.name, RUNTIME_TRASH_RECORD_SUFFIX)) is not None
    }
    changed = False
    for token in tokens:
        managed = _managed_runtime_trash(versions, token)
        if managed is None:
            continue
        if managed.identity is None:
            try:
                managed.record.unlink()
            except OSError:
                pass
            else:
                changed = True
            continue
        if managed.repair_backup:
            if _restore_interrupted_runtime_repair(versions, managed):
                changed = True
                continue
            try:
                validate_runtime(versions.parent, managed.release_id)
            except RuntimeLayoutError:
                # Never overwrite an occupied release name or discard the only
                # known backup while the replacement is also invalid.
                continue
        if not _same_directory(managed.payload, managed.identity):
            continue
        try:
            shutil.rmtree(managed.payload)
        except OSError:
            try:
                managed.payload.lstat()
            except FileNotFoundError:
                try:
                    managed.record.unlink()
                except OSError:
                    pass
                changed = True
            except OSError:
                pass
            continue
        try:
            managed.record.unlink()
        except OSError:
            # A missing record makes the empty trash name inert. Never delete
            # an unmarked directory merely because its name resembles ours.
            pass
        changed = True
    if changed:
        fsync_directory(versions)


def _quarantine_runtime(
    versions: Path,
    path: Path,
    release_id: str,
    *,
    expected_identity: tuple[int, int],
    repair_backup: bool = False,
) -> _RuntimeTrash | None:
    """Move one exact runtime inode aside and retain its managed trash record."""
    if not _same_directory(path, expected_identity):
        return None
    for _ in range(8):
        token = secrets.token_hex(RUNTIME_TRASH_TOKEN_BYTES)
        record, payload = _trash_paths(versions, token)
        try:
            record.lstat()
        except FileNotFoundError:
            pass
        except OSError:
            return None
        else:
            continue
        try:
            payload.lstat()
        except FileNotFoundError:
            break
        except OSError:
            return None
    else:
        return None
    try:
        atomic_write_text(
            record,
            _trash_record_payload(
                release_id,
                token,
                repair_backup=repair_backup,
            ),
            mode=0o600,
            follow_symlinks=False,
        )
    except OSError:
        return None
    try:
        os.rename(path, payload)
    except OSError:
        try:
            record.unlink()
        except OSError:
            pass
        return None
    fsync_directory(versions)
    if not _same_directory(payload, expected_identity):
        # The release name changed identity after validation. Never recurse
        # into or move that replacement; make it inert by dropping our record.
        try:
            record.unlink()
        except OSError:
            pass
        fsync_directory(versions)
        return None
    return _RuntimeTrash(record, payload, expected_identity)


def _discard_runtime_trash(versions: Path, trash: _RuntimeTrash) -> None:
    """Remove a quarantined runtime best-effort without following replacements."""
    if not _same_directory(trash.payload, trash.identity):
        return
    try:
        shutil.rmtree(trash.payload)
    except OSError:
        return
    try:
        trash.record.unlink()
    except OSError:
        pass
    fsync_directory(versions)


def _move_runtime_to_trash(
    versions: Path,
    path: Path,
    release_id: str,
    *,
    expected_identity: tuple[int, int],
) -> None:
    """Atomically free a release ID before its best-effort recursive removal."""
    trash = _quarantine_runtime(
        versions,
        path,
        release_id,
        expected_identity=expected_identity,
    )
    if trash is not None:
        _discard_runtime_trash(versions, trash)


def _restore_quarantined_runtime(
    root: Path,
    destination: Path,
    trash: _RuntimeTrash,
) -> None:
    versions = destination.parent
    if not _same_directory(trash.payload, trash.identity):
        raise RuntimeLayoutError(
            f"quarantined runtime changed before restoration: {trash.payload}"
        )
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot inspect runtime destination during restoration: {error}"
        ) from error
    else:
        raise RuntimeLayoutError(
            f"runtime destination was occupied during restoration: {destination}"
        )
    try:
        os.rename(trash.payload, destination)
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot restore quarantined runtime {destination}: {error}"
        ) from error
    _fsync_directory_required(versions)
    _fsync_directory_required(root)
    try:
        trash.record.unlink()
    except OSError:
        pass
    fsync_directory(versions)


def _replace_invalid_runtime_unlocked(
    root: Path,
    staging: Path,
    destination: Path,
    metadata: RuntimeMetadata,
    expected_identity: tuple[int, int],
) -> RuntimeMetadata:
    """Replace one corrupt release while ``RuntimeLock`` protects its name."""
    staging_metadata = _metadata(staging, "staged runtime repair")
    if stat.S_ISLNK(staging_metadata.st_mode) or not stat.S_ISDIR(
        staging_metadata.st_mode
    ):
        raise RuntimeLayoutError(f"staged runtime repair is not a directory: {staging}")
    staging_identity = (staging_metadata.st_dev, staging_metadata.st_ino)
    versions = destination.parent
    trash = _quarantine_runtime(
        versions,
        destination,
        metadata.release_id,
        expected_identity=expected_identity,
        repair_backup=True,
    )
    if trash is None:
        raise RuntimeLayoutError(
            f"cannot quarantine invalid runtime for repair: {destination}"
        )

    installed = False
    try:
        os.rename(staging, destination)
        installed = True
        _fsync_directory_required(versions)
        _fsync_directory_required(root)
        repaired = validate_runtime(root, metadata.release_id)
    except Exception as failure:
        rollback_errors: list[str] = []
        if installed:
            if _same_directory(destination, staging_identity):
                try:
                    os.rename(destination, staging)
                    _fsync_directory_required(versions)
                    _fsync_directory_required(root)
                except (OSError, RuntimeLayoutError) as error:
                    rollback_errors.append(
                        f"cannot move failed repair back to staging: {error}"
                    )
            else:
                rollback_errors.append(
                    f"repaired runtime changed before rollback: {destination}"
                )
        try:
            _restore_quarantined_runtime(root, destination, trash)
        except RuntimeLayoutError as error:
            rollback_errors.append(str(error))
        if rollback_errors:
            raise RuntimeLayoutError(
                f"runtime repair failed ({failure}); rollback incomplete: "
                + "; ".join(rollback_errors)
            ) from failure
        if isinstance(failure, OSError):
            raise RuntimeLayoutError(
                f"cannot install repaired runtime {destination}: {failure}"
            ) from failure
        raise

    _discard_runtime_trash(versions, trash)
    return repaired


def _prune_inactive_runtimes(root: Path, *, lock_timeout: float = 10.0) -> None:
    """Move unreachable releases aside, then remove their trash best-effort."""
    with RuntimeLock(root, timeout=lock_timeout):
        activation = read_activation(root)
        if activation is None:
            return
        keep = {activation.active}
        versions = root / VERSIONS_DIR_NAME
        _reconcile_managed_runtime_trash(versions)
        try:
            entries = list(os.scandir(versions))
        except OSError:
            return
        for entry in entries:
            if entry.name in keep:
                continue
            try:
                release_id = validate_release_id(entry.name)
            except RuntimeLayoutError:
                continue
            path = Path(entry.path)
            try:
                metadata = path.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                continue
            try:
                validate_runtime(root, release_id)
            except RuntimeLayoutError:
                continue
            _move_runtime_to_trash(
                versions,
                path,
                release_id,
                expected_identity=(metadata.st_dev, metadata.st_ino),
            )
