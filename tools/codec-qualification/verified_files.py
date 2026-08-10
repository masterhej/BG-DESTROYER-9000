"""Race-resistant readers for content-addressed qualification files.

The qualification tools treat every path as untrusted.  Callers first perform
their own root-containment checks, then use these helpers so the file that is
hashed is also the already-open file handle consumed by the parser/comparator.
"""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator


class VerifiedFileError(ValueError):
    """A file could not be opened as one stable, verified regular file."""


def _stable_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


@contextmanager
def open_verified_reader(
    path: Path,
    label: str,
    *,
    maximum: int,
    minimum: int = 0,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> Iterator[BinaryIO]:
    """Open, hash, and yield one no-follow file handle after stable fstat checks."""

    try:
        path_metadata = path.lstat()
    except OSError as error:
        raise VerifiedFileError(f"cannot stat {label}: {error}") from error
    if not stat.S_ISREG(path_metadata.st_mode):
        raise VerifiedFileError(f"{label} must be a regular file, not a symlink")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise VerifiedFileError(f"cannot open {label} without following symlinks: {error}") from error

    handle: BinaryIO | None = None
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise VerifiedFileError(f"{label} must be a regular file")
        if (path_metadata.st_dev, path_metadata.st_ino) != (
            opened.st_dev,
            opened.st_ino,
        ):
            raise VerifiedFileError(f"{label} changed between path validation and open")
        if not minimum <= opened.st_size <= maximum:
            raise VerifiedFileError(f"{label} has an invalid byte size")
        if expected_size is not None and opened.st_size != expected_size:
            raise VerifiedFileError(
                f"{label} size mismatch: expected {expected_size}, got {opened.st_size}"
            )

        handle = os.fdopen(descriptor, "rb", closefd=True)
        descriptor = -1
        hasher = hashlib.sha256()
        while chunk := handle.read(1024 * 1024):
            hasher.update(chunk)
        hashed = os.fstat(handle.fileno())
        if _stable_identity(opened) != _stable_identity(hashed):
            raise VerifiedFileError(f"{label} changed while its identity was verified")
        actual_sha256 = hasher.hexdigest()
        if expected_sha256 is not None and actual_sha256 != expected_sha256:
            raise VerifiedFileError(
                f"{label} hash mismatch: expected {expected_sha256}, got {actual_sha256}"
            )
        handle.seek(0)
        yield handle
        consumed = os.fstat(handle.fileno())
        if _stable_identity(hashed) != _stable_identity(consumed):
            raise VerifiedFileError(f"{label} changed while its verified handle was consumed")
    finally:
        if handle is not None:
            handle.close()
        elif descriptor >= 0:
            os.close(descriptor)


def read_verified_bytes(
    path: Path,
    label: str,
    *,
    maximum: int,
    minimum: int = 0,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> bytes:
    """Return the exact bytes hashed through one stable no-follow handle."""

    with open_verified_reader(
        path,
        label,
        maximum=maximum,
        minimum=minimum,
        expected_size=expected_size,
        expected_sha256=expected_sha256,
    ) as handle:
        return handle.read()
