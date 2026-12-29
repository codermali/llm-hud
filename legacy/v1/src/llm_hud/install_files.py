"""Byte and identity snapshots for installer writes and compensating rollback."""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from llm_hud._platform import set_descriptor_mode
from llm_hud.runtime import RuntimeLayoutError
from llm_hud.storage import fsync_directory


@dataclass(frozen=True)
class _FileSnapshot:
    content: bytes | None
    identity: tuple[int, int] | None
    mode: int | None


def _metadata(path: Path, description: str) -> os.stat_result:
    try:
        return path.lstat()
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot inspect {description} {path}: {error}"
        ) from error


def _read_regular_bytes(path: Path, description: str) -> bytes:
    before = _metadata(path, description)
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise RuntimeLayoutError(f"{description} is not a regular file: {path}")
    # O_NONBLOCK keeps a FIFO swapped in after the lstat from blocking the
    # open; the fstat identity check below then rejects it. Reads from a
    # regular file are unaffected.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (
            opened.st_dev,
            opened.st_ino,
        ) != (before.st_dev, before.st_ino):
            raise RuntimeLayoutError(f"{description} changed while reading: {path}")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot read {description} {path}: {error}"
        ) from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _snapshot_regular_file(
    path: Path,
    description: str,
    *,
    maximum_size: int | None = None,
) -> _FileSnapshot:
    """Read a regular file and retain the identity needed for a later CAS."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return _FileSnapshot(content=None, identity=None, mode=None)
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot inspect {description} {path}: {error}"
        ) from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise RuntimeLayoutError(f"{description} is not a regular file: {path}")
    if maximum_size is not None and metadata.st_size > maximum_size:
        raise RuntimeLayoutError(f"{description} is too large: {path}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        identity = (opened.st_dev, opened.st_ino)
        if not stat.S_ISREG(opened.st_mode) or identity != (
            metadata.st_dev,
            metadata.st_ino,
        ):
            raise RuntimeLayoutError(f"{description} changed while reading: {path}")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(descriptor, 64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if maximum_size is not None and size > maximum_size:
                raise RuntimeLayoutError(f"{description} is too large: {path}")
            chunks.append(chunk)
        after = os.fstat(descriptor)
        if (
            (after.st_dev, after.st_ino) != identity
            or after.st_size != opened.st_size
            or after.st_mtime_ns != opened.st_mtime_ns
        ):
            raise RuntimeLayoutError(f"{description} changed while reading: {path}")
        return _FileSnapshot(
            content=b"".join(chunks),
            identity=identity,
            mode=stat.S_IMODE(opened.st_mode),
        )
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot read {description} {path}: {error}"
        ) from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _require_regular_directory(path: Path, description: str) -> None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        try:
            path.mkdir(mode=0o700)
        except OSError as error:
            raise RuntimeLayoutError(
                f"cannot create {description} {path}: {error}"
            ) from error
        return
    except OSError as error:
        raise RuntimeLayoutError(
            f"cannot inspect {description} {path}: {error}"
        ) from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeLayoutError(f"{description} is not a regular directory: {path}")


def _assert_unchanged_snapshot(
    path: Path,
    expected: _FileSnapshot,
    description: str,
    *,
    maximum_size: int | None = None,
) -> None:
    if (
        _snapshot_regular_file(
            path,
            description,
            maximum_size=maximum_size,
        )
        != expected
    ):
        raise RuntimeLayoutError(f"{description} changed while updating: {path}")


def _atomic_replace_bytes(
    path: Path,
    content: bytes,
    *,
    mode: int,
    temp_prefix: str,
    expected: _FileSnapshot,
    description: str,
    maximum_size: int | None = None,
    installed_result: list[_FileSnapshot] | None = None,
) -> _FileSnapshot:
    """Replace a file only while its byte/identity snapshot is unchanged."""
    _require_regular_directory(path.parent, f"{description} directory")
    descriptor, temp_name = tempfile.mkstemp(prefix=temp_prefix, dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            set_descriptor_mode(handle.fileno(), mode)
            handle.flush()
            os.fsync(handle.fileno())
            temp_metadata = os.fstat(handle.fileno())
            installed = _FileSnapshot(
                content=content,
                identity=(temp_metadata.st_dev, temp_metadata.st_ino),
                mode=stat.S_IMODE(temp_metadata.st_mode),
            )
        _assert_unchanged_snapshot(
            path,
            expected,
            description,
            maximum_size=maximum_size,
        )
        if installed_result is not None:
            # Record the exact temp inode before replace. If replace reports an
            # ambiguous failure, rollback can still distinguish our file from
            # a concurrent occupant of the same path.
            installed_result.append(installed)
        try:
            os.replace(temp, path)
        except OSError as error:
            raise RuntimeLayoutError(
                f"cannot replace {description} {path}: {error}"
            ) from error
        observed = _snapshot_regular_file(
            path,
            description,
            maximum_size=maximum_size,
        )
        if observed != installed:
            raise RuntimeLayoutError(f"{description} changed after replacement: {path}")
        fsync_directory(path.parent)
        return installed
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


def _restore_file_snapshot(
    path: Path,
    previous: _FileSnapshot,
    installed: _FileSnapshot,
    description: str,
    *,
    maximum_size: int | None = None,
) -> None:
    """Restore our replacement, but never overwrite a later path occupant."""
    current = _snapshot_regular_file(
        path,
        description,
        maximum_size=maximum_size,
    )
    if current == previous:
        return
    if current != installed:
        raise RuntimeLayoutError(
            f"{description} changed before rollback; left it untouched: {path}"
        )
    if previous.content is None:
        # The launcher lives outside the install root, where RuntimeLock only
        # excludes installs sharing the same root; re-check at the last moment
        # so a rollback cannot delete a file a cross-root install just wrote.
        _assert_unchanged_snapshot(
            path,
            installed,
            description,
            maximum_size=maximum_size,
        )
        try:
            path.unlink()
            fsync_directory(path.parent)
        except OSError as error:
            raise RuntimeLayoutError(
                f"cannot remove new {description} {path}: {error}"
            ) from error
        return
    if previous.mode is None:
        raise RuntimeLayoutError(f"invalid previous {description} snapshot: {path}")
    _atomic_replace_bytes(
        path,
        previous.content,
        mode=previous.mode,
        temp_prefix=f".{path.name}.rollback-",
        expected=installed,
        description=description,
        maximum_size=maximum_size,
    )
