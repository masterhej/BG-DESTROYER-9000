#!/usr/bin/env python3
"""Generate one frozen procedural raster for AVIF fixture-definition work.

This qualification-only producer writes deterministic raw straight-RGBA8 and
alpha8 artifacts to an explicit empty repository-external directory.  Its
output is definition input only: it is not independently decoded reference
media, licensed/approved fixture evidence, candidate execution evidence, or a
codec-promotion result.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]

RECIPE_SCHEMA_VERSION = 1
REPORT_SCHEMA_VERSION = 2
FIXTURE_ID = "avif-encode-dirty-rgba-37x29-v1"
RECIPE_ID = "bgd-procedural-dirty-straight-rgba8-v1"
REPORT_ID = "bgd-procedural-raster-generation-report-v2"
REPORT_HASH_CONTRACT = (
    "sha256-canonical-json-with-report_sha256-omitted-no-newline-v1"
)

WIDTH = 37
HEIGHT = 29
PIXEL_COUNT = WIDTH * HEIGHT
RGBA8_SIZE_BYTES = PIXEL_COUNT * 4
ALPHA8_SIZE_BYTES = PIXEL_COUNT

EXPECTED_RGBA8_SHA256 = (
    "4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1"
)
EXPECTED_ALPHA8_SHA256 = (
    "eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8"
)
EXPECTED_HIDDEN_RGB_SHA256 = (
    "e4039ac494a3c20cdc582c7a101d00e613b6ab24578d9dabd9e7454157ca7cd1"
)
EXPECTED_ZERO_ALPHA_SAMPLES = 62
EXPECTED_PARTIAL_ALPHA_SAMPLES = 940
EXPECTED_FULL_ALPHA_SAMPLES = 71

MAX_SCRIPT_BYTES = 8 * 1024 * 1024
MAX_PYTHON_EXECUTABLE_BYTES = 256 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
PROC_SELF_EXE = Path("/proc/self/exe")
REQUIRED_INTERPRETER_FLAGS = {
    "ignore_environment": True,
    "isolated": True,
    "no_site": True,
    "no_user_site": True,
    "optimize": 0,
    "safe_path": True,
}


class FixtureGenerationError(RuntimeError):
    """The procedural producer or verifier must fail closed."""


def canonical_json_bytes(value: Any, *, newline: bool = False) -> bytes:
    suffix = "\n" if newline else ""
    try:
        encoded = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as error:
        raise FixtureGenerationError(
            f"cannot encode canonical JSON: {error}"
        ) from error
    return (encoded + suffix).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def object_sha256(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def _identity(data: bytes, *, path: str) -> dict[str, Any]:
    return {
        "path": path,
        "sha256": sha256_bytes(data),
        "size_bytes": len(data),
    }


def _stable_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _read_regular_file(path: Path, label: str, *, maximum: int) -> bytes:
    try:
        path_metadata = path.lstat()
    except OSError as error:
        raise FixtureGenerationError(f"cannot stat {label}: {error}") from error
    if not stat.S_ISREG(path_metadata.st_mode):
        raise FixtureGenerationError(f"{label} must be a regular file, not a symlink")
    if not 1 <= path_metadata.st_size <= maximum:
        raise FixtureGenerationError(f"{label} has an invalid byte size")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise FixtureGenerationError(f"{label} must be a regular file")
        if _stable_identity(path_metadata) != _stable_identity(opened):
            raise FixtureGenerationError(
                f"{label} changed between path validation and open"
            )
        data = bytearray()
        while True:
            chunk = os.read(descriptor, min(1024 * 1024, maximum + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > maximum:
                raise FixtureGenerationError(f"{label} exceeds its byte limit")
        consumed = os.fstat(descriptor)
        if _stable_identity(opened) != _stable_identity(consumed):
            raise FixtureGenerationError(f"{label} changed while read")
        return bytes(data)
    except FixtureGenerationError:
        raise
    except OSError as error:
        raise FixtureGenerationError(f"cannot read {label}: {error}") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


# Python has already compiled this module when its body starts executing. Capture
# the selected source bytes as early as the bounded reader is available, then
# require the path to retain those exact bytes every time a report is built or
# verified. This rejects post-import replacement; it deliberately does not claim
# access to the loader's earlier private source buffer.
SCRIPT_BYTES_AT_MODULE_INITIALIZATION = _read_regular_file(
    SCRIPT_PATH,
    "fixture generator script",
    maximum=MAX_SCRIPT_BYTES,
)


def _interpreter_execution_flags() -> dict[str, bool | int]:
    observed: dict[str, bool | int] = {
        "ignore_environment": bool(sys.flags.ignore_environment),
        "isolated": bool(sys.flags.isolated),
        "no_site": bool(sys.flags.no_site),
        "no_user_site": bool(sys.flags.no_user_site),
        "optimize": int(sys.flags.optimize),
        "safe_path": bool(sys.flags.safe_path),
    }
    if observed != REQUIRED_INTERPRETER_FLAGS:
        raise FixtureGenerationError(
            "fixture generation and verification require an unoptimized "
            "isolated no-site interpreter; run with python3 -I -S"
        )
    return observed


def _read_actual_python_executable() -> tuple[Path, bytes]:
    """Read the running Linux process image, not mutable ``sys.executable``."""

    if sys.platform != "linux" or not PROC_SELF_EXE.is_symlink():
        raise FixtureGenerationError(
            "actual interpreter binding requires Linux /proc/self/exe"
        )
    try:
        executable_path = PROC_SELF_EXE.resolve(strict=True)
        path_metadata = executable_path.lstat()
    except (OSError, RuntimeError) as error:
        raise FixtureGenerationError(
            f"cannot resolve the running Python executable: {error}"
        ) from error
    if not stat.S_ISREG(path_metadata.st_mode):
        raise FixtureGenerationError(
            "the running Python executable must resolve to a regular file"
        )
    if not 1 <= path_metadata.st_size <= MAX_PYTHON_EXECUTABLE_BYTES:
        raise FixtureGenerationError(
            "the running Python executable has an invalid byte size"
        )

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    descriptor = -1
    try:
        descriptor = os.open(PROC_SELF_EXE, flags)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise FixtureGenerationError(
                "the running Python process image must be a regular file"
            )
        if _stable_identity(path_metadata) != _stable_identity(opened):
            raise FixtureGenerationError(
                "the running Python executable path does not match /proc/self/exe"
            )
        data = bytearray()
        while True:
            chunk = os.read(
                descriptor,
                min(
                    1024 * 1024,
                    MAX_PYTHON_EXECUTABLE_BYTES + 1 - len(data),
                ),
            )
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_PYTHON_EXECUTABLE_BYTES:
                raise FixtureGenerationError(
                    "the running Python executable exceeds its byte limit"
                )
        consumed = os.fstat(descriptor)
        current = executable_path.lstat()
        if (
            _stable_identity(opened) != _stable_identity(consumed)
            or _stable_identity(opened) != _stable_identity(current)
        ):
            raise FixtureGenerationError(
                "the running Python executable changed while it was read"
            )
        return executable_path, bytes(data)
    except FixtureGenerationError:
        raise
    except OSError as error:
        raise FixtureGenerationError(
            f"cannot read the running Python executable: {error}"
        ) from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _lexically_normal_absolute(raw_path: str, label: str) -> Path:
    if not raw_path or "\x00" in raw_path:
        raise FixtureGenerationError(f"{label} path is empty or contains NUL")
    path = Path(raw_path)
    if not path.is_absolute():
        raise FixtureGenerationError(f"{label} path must be absolute")
    if str(path) != raw_path or any(part in {".", ".."} for part in path.parts):
        raise FixtureGenerationError(f"{label} path must be lexically normalized")
    if path == Path(path.anchor):
        raise FixtureGenerationError(f"{label} must not be a filesystem root")
    return path


def _reject_symlink_components(path: Path, label: str) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            metadata = current.lstat()
        except OSError as error:
            raise FixtureGenerationError(
                f"cannot inspect {label} path component {current}: {error}"
            ) from error
        if stat.S_ISLNK(metadata.st_mode):
            raise FixtureGenerationError(
                f"{label} path must not contain symlink components"
            )


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _require_anchored_root_membership(
    path: Path,
    descriptor: int,
    *,
    label: str = "bundle root",
) -> None:
    """Require the caller's path to still select the anchored external root."""

    _reject_symlink_components(path, label)
    try:
        resolved = path.resolve(strict=True)
        repository = REPOSITORY_ROOT.resolve(strict=True)
        current = path.lstat()
        opened = os.fstat(descriptor)
    except (OSError, RuntimeError) as error:
        raise FixtureGenerationError(
            f"cannot revalidate anchored {label} membership: {error}"
        ) from error
    if resolved != path:
        raise FixtureGenerationError(f"anchored {label} is no longer canonical")
    if not stat.S_ISDIR(current.st_mode) or not stat.S_ISDIR(opened.st_mode):
        raise FixtureGenerationError(f"anchored {label} must remain a directory")
    if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
        raise FixtureGenerationError(
            f"anchored {label} path no longer selects its opened directory"
        )
    if _is_within(path, repository) or _is_within(repository, path):
        raise FixtureGenerationError(
            f"anchored {label} must remain disjoint from and outside the repository"
        )


def _require_descriptor_platform(*, for_writes: bool) -> None:
    required_dir_fd = {os.open, os.stat}
    required_fd = {os.listdir}
    if for_writes:
        required_dir_fd.update({os.link, os.mkdir, os.rmdir, os.unlink})
    if (
        not hasattr(os, "O_NOFOLLOW")
        or not isinstance(os.O_NOFOLLOW, int)
        or not hasattr(os, "O_DIRECTORY")
        or not isinstance(os.O_DIRECTORY, int)
        or not required_dir_fd.issubset(os.supports_dir_fd)
        or not required_fd.issubset(os.supports_fd)
        or os.stat not in os.supports_follow_symlinks
        or (for_writes and os.link not in os.supports_follow_symlinks)
    ):
        raise FixtureGenerationError(
            "this operation requires no-follow descriptor-anchored filesystem support"
        )


def _directory_open_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
    )


def _open_directory_chain(path: Path, label: str) -> int:
    descriptor = -1
    try:
        descriptor = os.open(path.anchor, _directory_open_flags())
        for part in path.parts[1:]:
            next_descriptor = os.open(
                part,
                _directory_open_flags(),
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = next_descriptor
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise FixtureGenerationError(f"{label} must be a directory")
        return descriptor
    except FixtureGenerationError:
        if descriptor >= 0:
            os.close(descriptor)
        raise
    except (NotImplementedError, OSError) as error:
        if descriptor >= 0:
            os.close(descriptor)
        raise FixtureGenerationError(
            f"cannot open {label} through no-follow directory descriptors: {error}"
        ) from error


def _open_external_root(
    raw_path: str,
    *,
    require_empty: bool,
    for_writes: bool,
) -> tuple[Path, int]:
    _require_descriptor_platform(for_writes=for_writes)
    path = _lexically_normal_absolute(raw_path, "bundle root")
    _reject_symlink_components(path, "bundle root")
    try:
        resolved = path.resolve(strict=True)
        repository = REPOSITORY_ROOT.resolve(strict=True)
        initial_metadata = path.lstat()
    except (OSError, RuntimeError) as error:
        raise FixtureGenerationError(f"cannot resolve bundle root: {error}") from error
    if resolved != path:
        raise FixtureGenerationError("bundle root path changed when resolved")
    if _is_within(path, repository) or _is_within(repository, path):
        raise FixtureGenerationError(
            "bundle root must be disjoint from and outside the repository"
        )
    if not stat.S_ISDIR(initial_metadata.st_mode):
        raise FixtureGenerationError("bundle root must be a directory")
    descriptor = _open_directory_chain(path, "bundle root")
    try:
        opened = os.fstat(descriptor)
        if (initial_metadata.st_dev, initial_metadata.st_ino) != (
            opened.st_dev,
            opened.st_ino,
        ):
            raise FixtureGenerationError(
                "bundle root changed before its descriptor was anchored"
            )
        _require_anchored_root_membership(path, descriptor)
        if require_empty and os.listdir(descriptor):
            raise FixtureGenerationError("bundle root must be empty")
        return path, descriptor
    except FixtureGenerationError:
        os.close(descriptor)
        raise
    except (NotImplementedError, OSError) as error:
        os.close(descriptor)
        raise FixtureGenerationError(
            f"cannot inspect descriptor-anchored bundle root: {error}"
        ) from error


def _open_child_directory(parent_fd: int, name: str, label: str) -> int:
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise FixtureGenerationError(f"{label} name must be one safe component")
    try:
        descriptor = os.open(name, _directory_open_flags(), dir_fd=parent_fd)
        metadata = os.fstat(descriptor)
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot open descriptor-anchored {label}: {error}"
        ) from error
    if not stat.S_ISDIR(metadata.st_mode):
        os.close(descriptor)
        raise FixtureGenerationError(f"{label} must be a directory")
    return descriptor


def _require_anchored_child_membership(
    parent_fd: int,
    name: str,
    child_fd: int,
    label: str,
) -> None:
    """Require an opened child directory to remain selected by its parent entry."""

    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise FixtureGenerationError(f"{label} name must be one safe component")
    try:
        current = os.stat(
            name,
            dir_fd=parent_fd,
            follow_symlinks=False,
        )
        opened = os.fstat(child_fd)
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot revalidate descriptor-anchored {label}: {error}"
        ) from error
    if not stat.S_ISDIR(current.st_mode) or not stat.S_ISDIR(opened.st_mode):
        raise FixtureGenerationError(f"anchored {label} must remain a directory")
    if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
        raise FixtureGenerationError(
            f"anchored {label} parent entry no longer selects its opened directory"
        )


def _fsync_directory(descriptor: int, label: str) -> None:
    try:
        os.fsync(descriptor)
    except OSError as error:
        raise FixtureGenerationError(f"cannot sync {label}: {error}") from error


def _atomic_publish_at(
    directory_fd: int,
    final_name: str,
    data: bytes,
    *,
    mode: int = 0o400,
    created_entries: list[tuple[str, int, int]] | None = None,
) -> None:
    if (
        not final_name
        or final_name in {".", ".."}
        or "/" in final_name
        or "\\" in final_name
        or "\x00" in final_name
    ):
        raise FixtureGenerationError("atomic output name must be one safe component")

    nonce = hashlib.sha256(final_name.encode("utf-8") + data).hexdigest()[:16]
    temporary_name = f".{final_name}.tmp-{os.getpid()}-{nonce}"
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    descriptor = -1
    temporary_exists = False
    opened_identity: tuple[int, int] | None = None
    try:
        descriptor = os.open(
            temporary_name,
            flags,
            mode,
            dir_fd=directory_fd,
        )
        temporary_exists = True
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise FixtureGenerationError(
                "atomic temporary output is not a regular file"
            )
        opened_identity = (opened.st_dev, opened.st_ino)
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("write returned no progress")
            view = view[written:]
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, mode)
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1

        os.link(
            temporary_name,
            final_name,
            src_dir_fd=directory_fd,
            dst_dir_fd=directory_fd,
            follow_symlinks=False,
        )
        if created_entries is not None:
            if opened_identity is None:
                raise FixtureGenerationError(
                    "atomic output identity was not captured before publication"
                )
            created_entries.append((final_name, *opened_identity))
        os.unlink(temporary_name, dir_fd=directory_fd)
        temporary_exists = False
        _fsync_directory(directory_fd, "output directory")
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot atomically publish {final_name} without overwrite: {error}"
        ) from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary_exists:
            try:
                os.unlink(temporary_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            except OSError:
                pass


def _rollback_created_files_at(
    directory_fd: int,
    entries: Sequence[tuple[str, int, int]],
    *,
    label: str,
) -> list[str]:
    errors: list[str] = []
    changed = False
    for name, expected_device, expected_inode in reversed(entries):
        try:
            current = os.stat(
                name,
                dir_fd=directory_fd,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            continue
        except (NotImplementedError, OSError) as error:
            errors.append(f"cannot inspect created {label} {name}: {error}")
            continue
        if not stat.S_ISREG(current.st_mode) or (
            current.st_dev,
            current.st_ino,
        ) != (expected_device, expected_inode):
            errors.append(
                f"refused to remove changed created {label} {name} during rollback"
            )
            continue
        try:
            os.unlink(name, dir_fd=directory_fd)
            changed = True
        except (NotImplementedError, OSError) as error:
            errors.append(f"cannot remove created {label} {name}: {error}")
    if changed:
        try:
            _fsync_directory(directory_fd, f"{label} directory after rollback")
        except FixtureGenerationError as error:
            errors.append(str(error))
    return errors


def _rollback_generated_entries(
    root_fd: int,
    artifacts_fd: int,
    *,
    root_entries: Sequence[tuple[str, int, int]],
    artifact_entries: Sequence[tuple[str, int, int]],
    artifact_directory_identity: tuple[int, int] | None,
) -> list[str]:
    """Best-effort rollback limited to inodes this invocation created."""

    errors = _rollback_created_files_at(
        root_fd,
        root_entries,
        label="bundle-root file",
    )
    if artifacts_fd >= 0:
        errors.extend(
            _rollback_created_files_at(
                artifacts_fd,
                artifact_entries,
                label="artifact",
            )
        )
    elif artifact_entries:
        errors.append("cannot remove created artifacts without their directory handle")

    if artifact_directory_identity is not None:
        expected_device, expected_inode = artifact_directory_identity
        try:
            current = os.stat(
                "artifacts",
                dir_fd=root_fd,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            current = None
        except (NotImplementedError, OSError) as error:
            errors.append(f"cannot inspect created artifact directory: {error}")
            current = None
        if current is not None:
            if not stat.S_ISDIR(current.st_mode) or (
                current.st_dev,
                current.st_ino,
            ) != (expected_device, expected_inode):
                errors.append(
                    "refused to remove changed created artifact directory "
                    "during rollback"
                )
            else:
                try:
                    os.rmdir("artifacts", dir_fd=root_fd)
                    _fsync_directory(root_fd, "bundle root after rollback")
                except (NotImplementedError, OSError, FixtureGenerationError) as error:
                    errors.append(f"cannot remove created artifact directory: {error}")
    try:
        remaining_root_entries = sorted(os.listdir(root_fd))
    except (NotImplementedError, OSError) as error:
        errors.append(f"cannot inspect bundle root after rollback: {error}")
    else:
        if remaining_root_entries:
            errors.append(
                "bundle root is not empty after rollback; preserved entries: "
                + ", ".join(remaining_root_entries)
            )
    return errors


def generate_pixels() -> tuple[bytes, bytes]:
    rgba8 = bytearray()
    alpha8 = bytearray()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            index = y * WIDTH + x
            red = (47 * x + 11 * y + (73 if x >= 18 else 0)) & 0xFF
            green = (13 * x + 53 * y + (91 if y >= 14 else 0)) & 0xFF
            blue = (
                29 * x + 31 * y + (127 if (x + y) % 7 == 0 else 0)
            ) & 0xFF
            alpha = (index * 73) & 0xFF

            if x < 5 and y < 5:
                alpha = 0
            elif x >= 31 and y >= 23:
                alpha = 255
            elif x == 18 or y == 14:
                alpha = 0 if (x + y) % 2 == 0 else 255

            if alpha == 0:
                red = (red + 17) & 0xFF
                green = (green + 31) & 0xFF
                blue = (blue + 47) & 0xFF
                if red == green == blue == 0:
                    blue = 1

            rgba8.extend((red, green, blue, alpha))
            alpha8.append(alpha)

    rgba_bytes = bytes(rgba8)
    alpha_bytes = bytes(alpha8)
    _pixel_facts(rgba_bytes, alpha_bytes)
    return rgba_bytes, alpha_bytes


def _pixel_facts(rgba8: bytes, alpha8: bytes) -> dict[str, Any]:
    if len(rgba8) != RGBA8_SIZE_BYTES:
        raise FixtureGenerationError(
            f"RGBA8 byte size changed: expected {RGBA8_SIZE_BYTES}, got {len(rgba8)}"
        )
    if len(alpha8) != ALPHA8_SIZE_BYTES:
        raise FixtureGenerationError(
            f"alpha8 byte size changed: expected {ALPHA8_SIZE_BYTES}, got {len(alpha8)}"
        )
    extracted_alpha = rgba8[3::4]
    if extracted_alpha != alpha8:
        raise FixtureGenerationError("alpha8 is not the exact RGBA8 alpha plane")

    rgba_digest = sha256_bytes(rgba8)
    alpha_digest = sha256_bytes(alpha8)
    if rgba_digest != EXPECTED_RGBA8_SHA256:
        raise FixtureGenerationError(
            f"frozen RGBA8 identity changed: expected {EXPECTED_RGBA8_SHA256}, "
            f"got {rgba_digest}"
        )
    if alpha_digest != EXPECTED_ALPHA8_SHA256:
        raise FixtureGenerationError(
            f"frozen alpha8 identity changed: expected {EXPECTED_ALPHA8_SHA256}, "
            f"got {alpha_digest}"
        )

    alpha_values = set(alpha8)
    zero_count = alpha8.count(0)
    full_count = alpha8.count(255)
    partial_count = len(alpha8) - zero_count - full_count
    hidden_rgb = bytearray()
    for offset, alpha in enumerate(alpha8):
        if alpha == 0:
            base = offset * 4
            hidden_rgb.extend(rgba8[base : base + 3])
    hidden_bytes = bytes(hidden_rgb)
    hidden_samples = [
        hidden_bytes[offset : offset + 3]
        for offset in range(0, len(hidden_bytes), 3)
    ]

    if alpha_values != set(range(256)):
        raise FixtureGenerationError(
            "frozen raster no longer contains all alpha values"
        )
    if (
        zero_count,
        partial_count,
        full_count,
    ) != (
        EXPECTED_ZERO_ALPHA_SAMPLES,
        EXPECTED_PARTIAL_ALPHA_SAMPLES,
        EXPECTED_FULL_ALPHA_SAMPLES,
    ):
        raise FixtureGenerationError("frozen alpha population changed")
    if any(sample == b"\x00\x00\x00" for sample in hidden_samples):
        raise FixtureGenerationError("transparent sample lost its nonzero hidden RGB")
    hidden_digest = sha256_bytes(hidden_bytes)
    if hidden_digest != EXPECTED_HIDDEN_RGB_SHA256:
        raise FixtureGenerationError("frozen hidden-RGB identity changed")

    return {
        "alpha": {
            "all_u8_values_present": True,
            "distinct_value_count": len(alpha_values),
            "extracted_from_source_rgba8": True,
            "full_sample_count": full_count,
            "maximum": max(alpha_values),
            "minimum": min(alpha_values),
            "partial_sample_count": partial_count,
            "sha256": alpha_digest,
            "size_bytes": len(alpha8),
            "zero_sample_count": zero_count,
        },
        "dimensions": {"height": HEIGHT, "width": WIDTH},
        "hidden_rgb_at_zero_alpha": {
            "all_samples_nonzero": True,
            "distinct_sample_count": len(set(hidden_samples)),
            "sample_count": len(hidden_samples),
            "sha256": hidden_digest,
            "size_bytes": len(hidden_bytes),
        },
        "pixel_count": PIXEL_COUNT,
        "row_stride_bytes": WIDTH * 4,
        "source_rgba8": {
            "channel_order": "RGBA",
            "channel_type": "unsigned-8-bit",
            "color_encoding": "sRGB",
            "orientation": "identity",
            "pixel_order": "row-major-top-to-bottom-left-to-right",
            "sha256": rgba_digest,
            "size_bytes": len(rgba8),
            "straight_unassociated_alpha": True,
        },
        "structure": {
            "alpha_base_multiplier_modulo_256": 73,
            "alpha_hard_edge_cross_sample_count": WIDTH + HEIGHT - 1,
            "bottom_right_forced_full_rectangle_samples": 6 * 6,
            "dimensions_are_asymmetric": WIDTH != HEIGHT,
            "top_left_forced_zero_rectangle_samples": 5 * 5,
        },
    }


def build_recipe() -> dict[str, Any]:
    return {
        "algorithm": {
            "alpha": {
                "base": "((y * 37 + x) * 73) modulo 256",
                "ordered_overrides": [
                    {
                        "condition": "x < 5 and y < 5",
                        "value": "0",
                    },
                    {
                        "condition": "x >= 31 and y >= 23",
                        "value": "255",
                    },
                    {
                        "condition": "x == 18 or y == 14",
                        "value": "0 when (x + y) modulo 2 == 0, otherwise 255",
                    },
                ],
            },
            "arithmetic": "nonnegative integer arithmetic with final modulo 256",
            "blue": (
                "(29 * x + 31 * y + (127 when (x + y) modulo 7 == 0, "
                "otherwise 0)) modulo 256"
            ),
            "coordinate_domain": {
                "x": "integers 0 through 36 inclusive",
                "y": "integers 0 through 28 inclusive",
            },
            "green": (
                "(13 * x + 53 * y + (91 when y >= 14, otherwise 0)) modulo 256"
            ),
            "hidden_rgb_after_alpha": {
                "condition": "alpha == 0",
                "operations_in_order": [
                    "red = (red + 17) modulo 256",
                    "green = (green + 31) modulo 256",
                    "blue = (blue + 47) modulo 256",
                    "if red == green == blue == 0 then blue = 1",
                ],
            },
            "iteration_order": "y outer ascending, x inner ascending",
            "red": (
                "(47 * x + 11 * y + (73 when x >= 18, otherwise 0)) modulo 256"
            ),
        },
        "artifact_contract": {
            "alpha8": {
                "byte_size": ALPHA8_SIZE_BYTES,
                "channel_order": "A",
                "channel_type": "unsigned-8-bit",
                "derivation": "every fourth source RGBA8 byte starting at offset 3",
            },
            "source_rgba8": {
                "alpha_semantics": "straight-unassociated-dirty-hidden-rgb",
                "byte_size": RGBA8_SIZE_BYTES,
                "channel_order": "RGBA",
                "channel_type": "unsigned-8-bit",
                "color_encoding": "sRGB",
                "orientation": "identity",
                "pixel_order": "row-major-top-to-bottom-left-to-right",
                "row_stride_bytes": WIDTH * 4,
            },
        },
        "dimensions": {"height": HEIGHT, "width": WIDTH},
        "fixture_id": FIXTURE_ID,
        "origin": {
            "external_source_media": False,
            "kind": "deterministic-procedural-raster",
        },
        "purpose": "candidate-agnostic-avif-encode-fixture-definition-input",
        "recipe_id": RECIPE_ID,
        "required_properties": {
            "alpha_values": "every integer from 0 through 255 inclusive",
            "asymmetric_dimensions": True,
            "hard_edge_structure": True,
            "hidden_rgb_nonzero_at_every_zero_alpha_sample": True,
            "ramp_structure": True,
        },
        "schema_version": RECIPE_SCHEMA_VERSION,
    }


def producer_identity() -> dict[str, Any]:
    execution_flags = _interpreter_execution_flags()
    current_script_data = _read_regular_file(
        SCRIPT_PATH, "fixture generator script", maximum=MAX_SCRIPT_BYTES
    )
    if current_script_data != SCRIPT_BYTES_AT_MODULE_INITIALIZATION:
        raise FixtureGenerationError(
            "fixture generator script changed after module initialization"
        )
    python_path, python_data = _read_actual_python_executable()
    try:
        script_relative_path = SCRIPT_PATH.relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError as error:
        raise FixtureGenerationError(
            "fixture generator script must remain inside its repository root"
        ) from error
    version = sys.version_info
    return {
        "interpreter": {
            "cache_tag": sys.implementation.cache_tag,
            "execution_flags": execution_flags,
            "executable": _identity(python_data, path=str(python_path)),
            "executable_binding": "linux-proc-self-exe-and-canonical-path-v1",
            "implementation": sys.implementation.name,
            "version": {
                "major": version.major,
                "micro": version.micro,
                "minor": version.minor,
                "releaselevel": version.releaselevel,
                "serial": version.serial,
            },
        },
        "script": _identity(
            SCRIPT_BYTES_AT_MODULE_INITIALIZATION,
            path=script_relative_path,
        ),
        "script_binding": {
            "contract": "module-initialization-snapshot-rechecked-before-report-v1",
            "loader_source_buffer_directly_observed": False,
            "post_initialization_path_replacement_rejected": True,
        },
        "declared_source_dependency_scope": "python-standard-library-only",
        "loaded_module_origins_fully_content_addressed": False,
        "transitive_python_runtime_fully_content_addressed": False,
    }


def _artifact_identity(
    data: bytes,
    *,
    path: str,
    artifact_contract: str,
) -> dict[str, Any]:
    return {
        "artifact_contract": artifact_contract,
        **_identity(data, path=path),
    }


def _build_report_base(
    *,
    recipe_identity: Mapping[str, Any],
    rgba_identity: Mapping[str, Any],
    alpha_identity: Mapping[str, Any],
    pixel_facts: Mapping[str, Any],
    producer: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "artifacts": {
            "derived_alpha8_plane": dict(alpha_identity),
            "source_straight_rgba8": dict(rgba_identity),
        },
        "claims": {
            "candidate_execution_evidence": False,
            "candidate_promotion_claim": False,
            "fixture_definition_complete": False,
            "fixture_manifest_entry": False,
            "human_license_approval": False,
            "promotion_evidence_eligible": False,
            "redistribution_approval": False,
        },
        "definition_input_only": True,
        "diagnostic_only": True,
        "fixture_id": FIXTURE_ID,
        "limitations": [
            "The generated source is not an independently decoded AVIF reference.",
            "No named human has approved tool or generated-media licensing.",
            "No named human has approved redistribution of these artifacts.",
            "No fixture manifest entry is created or approved by this producer.",
            "The Python standard library and host runtime are not transitively pinned.",
            (
                "The module-initialization source snapshot rejects later path changes "
                "but does not directly observe the loader's earlier source buffer."
            ),
            (
                "The run was not network-isolated or network-observed; only the "
                "checked-in script's declared network-operation set is recorded."
            ),
            (
                "Descriptor anchoring and repeated membership checks reject a moved "
                "root, but cannot prevent a same-user rename between a check and a "
                "write; use an isolated stable output parent."
            ),
        ],
        "network_contract": {
            "declared_source_network_operations": [],
            "network_isolation_enforced": False,
            "runtime_network_observation_performed": False,
        },
        "pixel_facts": dict(pixel_facts),
        "producer": dict(producer),
        "recipe": dict(recipe_identity),
        "report_hash_contract": REPORT_HASH_CONTRACT,
        "report_id": REPORT_ID,
        "schema_version": REPORT_SCHEMA_VERSION,
    }


def _seal_report(report_base: Mapping[str, Any]) -> dict[str, Any]:
    if "report_sha256" in report_base:
        raise FixtureGenerationError("unsealed report unexpectedly has a self-hash")
    digest = object_sha256(report_base)
    return {**dict(report_base), "report_sha256": digest}


def _decode_canonical_json(data: bytes, label: str) -> Any:
    if not 1 <= len(data) <= MAX_JSON_BYTES:
        raise FixtureGenerationError(f"{label} has an invalid byte size")

    def reject_float(_: str) -> Any:
        raise FixtureGenerationError(f"{label} must not contain floating-point values")

    def reject_constant(_: str) -> Any:
        raise FixtureGenerationError(f"{label} contains a non-JSON numeric constant")

    def strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise FixtureGenerationError(f"{label} contains duplicate key {key!r}")
            result[key] = value
        return result

    try:
        text = data.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=strict_pairs,
            parse_float=reject_float,
            parse_constant=reject_constant,
        )
    except UnicodeDecodeError as error:
        raise FixtureGenerationError(f"{label} is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise FixtureGenerationError(f"{label} is not valid JSON: {error}") from error
    if canonical_json_bytes(value, newline=True) != data:
        raise FixtureGenerationError(
            f"{label} is not canonical newline-terminated JSON"
        )
    return value


def _safe_bound_parts(raw_path: Any, label: str) -> tuple[str, ...]:
    if not isinstance(raw_path, str) or not raw_path:
        raise FixtureGenerationError(f"{label} path must be a nonempty string")
    pure = PurePosixPath(raw_path)
    if (
        pure.is_absolute()
        or str(pure) != raw_path
        or any(part in {"", ".", ".."} for part in pure.parts)
        or "\\" in raw_path
    ):
        raise FixtureGenerationError(f"{label} path is unsafe")
    return pure.parts


def _read_regular_at(
    directory_fd: int,
    name: str,
    label: str,
    *,
    maximum: int,
) -> bytes:
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise FixtureGenerationError(f"{label} name must be one safe component")
    try:
        path_metadata = os.stat(
            name,
            dir_fd=directory_fd,
            follow_symlinks=False,
        )
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(f"cannot stat {label}: {error}") from error
    if not stat.S_ISREG(path_metadata.st_mode):
        raise FixtureGenerationError(f"{label} must be a regular file, not a symlink")
    if not 1 <= path_metadata.st_size <= maximum:
        raise FixtureGenerationError(f"{label} has an invalid byte size")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW
    descriptor = -1
    try:
        descriptor = os.open(name, flags, dir_fd=directory_fd)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise FixtureGenerationError(f"{label} must be a regular file")
        if (path_metadata.st_dev, path_metadata.st_ino) != (
            opened.st_dev,
            opened.st_ino,
        ):
            raise FixtureGenerationError(
                f"{label} changed between descriptor-relative stat and open"
            )
        data = bytearray()
        while True:
            chunk = os.read(descriptor, min(1024 * 1024, maximum + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > maximum:
                raise FixtureGenerationError(f"{label} exceeds its byte limit")
        consumed = os.fstat(descriptor)
        if _stable_identity(opened) != _stable_identity(consumed):
            raise FixtureGenerationError(f"{label} changed while read")
        return bytes(data)
    except FixtureGenerationError:
        raise
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(f"cannot read {label}: {error}") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _verify_identity(
    artifacts_fd: int,
    identity: Any,
    *,
    label: str,
    maximum: int,
    expected_contract: str,
    filename_prefix: str,
    filename_suffix: str,
) -> bytes:
    if not isinstance(identity, dict):
        raise FixtureGenerationError(f"{label} identity must be an object")
    expected_keys = {"artifact_contract", "path", "sha256", "size_bytes"}
    if set(identity) != expected_keys:
        raise FixtureGenerationError(f"{label} identity keys changed")
    if identity["artifact_contract"] != expected_contract:
        raise FixtureGenerationError(f"{label} artifact contract changed")
    if (
        not isinstance(identity["sha256"], str)
        or len(identity["sha256"]) != 64
        or any(character not in "0123456789abcdef" for character in identity["sha256"])
    ):
        raise FixtureGenerationError(f"{label} SHA-256 is invalid")
    if (
        isinstance(identity["size_bytes"], bool)
        or not isinstance(identity["size_bytes"], int)
        or not 1 <= identity["size_bytes"] <= maximum
    ):
        raise FixtureGenerationError(f"{label} size is invalid")
    parts = _safe_bound_parts(identity["path"], label)
    if len(parts) != 2 or parts[0] != "artifacts":
        raise FixtureGenerationError(
            f"{label} must be directly inside the artifact directory"
        )
    expected_name = f"{filename_prefix}{identity['sha256']}{filename_suffix}"
    if parts[1] != expected_name:
        raise FixtureGenerationError(f"{label} filename is not content-addressed")
    data = _read_regular_at(artifacts_fd, parts[1], label, maximum=maximum)
    if len(data) != identity["size_bytes"]:
        raise FixtureGenerationError(f"{label} size does not match its binding")
    if sha256_bytes(data) != identity["sha256"]:
        raise FixtureGenerationError(f"{label} hash does not match its binding")
    return data


def _verify_bundle_at(root_fd: int, artifacts_fd: int) -> dict[str, Any]:
    _require_anchored_child_membership(
        root_fd,
        "artifacts",
        artifacts_fd,
        "artifact directory",
    )
    try:
        root_entries = sorted(os.listdir(root_fd))
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot list descriptor-anchored bundle root: {error}"
        ) from error
    report_names = [
        name
        for name in root_entries
        if name.startswith("generation-report.") and name.endswith(".json")
    ]
    recipe_names = [
        name
        for name in root_entries
        if name.startswith("recipe.") and name.endswith(".json")
    ]
    if len(report_names) != 1 or len(recipe_names) != 1:
        raise FixtureGenerationError(
            "bundle must contain exactly one generation report and one recipe"
        )
    expected_root_entries = sorted(
        ["artifacts", report_names[0], recipe_names[0]]
    )
    if sorted(root_entries) != expected_root_entries:
        raise FixtureGenerationError("bundle root contains unexpected entries")

    report_name = report_names[0]
    report_data = _read_regular_at(
        root_fd,
        report_name,
        "generation report",
        maximum=MAX_JSON_BYTES,
    )
    report = _decode_canonical_json(report_data, "generation report")
    if not isinstance(report, dict):
        raise FixtureGenerationError("generation report must be an object")
    expected_report_keys = {
        "artifacts",
        "claims",
        "definition_input_only",
        "diagnostic_only",
        "fixture_id",
        "limitations",
        "network_contract",
        "pixel_facts",
        "producer",
        "recipe",
        "report_hash_contract",
        "report_id",
        "report_sha256",
        "schema_version",
    }
    if set(report) != expected_report_keys:
        raise FixtureGenerationError("generation report keys changed")
    if report["report_hash_contract"] != REPORT_HASH_CONTRACT:
        raise FixtureGenerationError("generation report hash contract changed")
    self_hash = report["report_sha256"]
    if not isinstance(self_hash, str) or len(self_hash) != 64:
        raise FixtureGenerationError("generation report self-hash is invalid")
    unsealed = dict(report)
    del unsealed["report_sha256"]
    if object_sha256(unsealed) != self_hash:
        raise FixtureGenerationError("generation report self-hash mismatch")
    if report_name != f"generation-report.{self_hash}.json":
        raise FixtureGenerationError(
            "generation report filename does not bind self-hash"
        )

    recipe_identity = report["recipe"]
    if not isinstance(recipe_identity, dict) or set(recipe_identity) != {
        "path",
        "sha256",
        "size_bytes",
    }:
        raise FixtureGenerationError("recipe identity keys changed")
    recipe_parts = _safe_bound_parts(recipe_identity["path"], "recipe")
    if len(recipe_parts) != 1 or recipe_parts[0] != recipe_names[0]:
        raise FixtureGenerationError(
            "recipe binding does not select the only root-level recipe"
        )
    recipe_data = _read_regular_at(
        root_fd,
        recipe_parts[0],
        "recipe",
        maximum=MAX_JSON_BYTES,
    )
    if (
        len(recipe_data) != recipe_identity["size_bytes"]
        or sha256_bytes(recipe_data) != recipe_identity["sha256"]
        or recipe_parts[0] != f"recipe.{recipe_identity['sha256']}.json"
    ):
        raise FixtureGenerationError("recipe identity mismatch")
    recipe = _decode_canonical_json(recipe_data, "recipe")
    expected_recipe = build_recipe()
    if recipe != expected_recipe:
        raise FixtureGenerationError("recipe contract changed")

    artifacts = report["artifacts"]
    if not isinstance(artifacts, dict) or set(artifacts) != {
        "derived_alpha8_plane",
        "source_straight_rgba8",
    }:
        raise FixtureGenerationError("artifact identity set changed")
    rgba8 = _verify_identity(
        artifacts_fd,
        artifacts["source_straight_rgba8"],
        label="source RGBA8 artifact",
        maximum=RGBA8_SIZE_BYTES,
        expected_contract="raw-straight-srgb-rgba8-v1",
        filename_prefix="source-rgba8.",
        filename_suffix=".rgba8",
    )
    alpha8 = _verify_identity(
        artifacts_fd,
        artifacts["derived_alpha8_plane"],
        label="derived alpha8 artifact",
        maximum=ALPHA8_SIZE_BYTES,
        expected_contract="raw-alpha8-extracted-from-source-rgba8-v1",
        filename_prefix="source-alpha8.",
        filename_suffix=".alpha8",
    )
    expected_rgba8, expected_alpha8 = generate_pixels()
    if rgba8 != expected_rgba8 or alpha8 != expected_alpha8:
        raise FixtureGenerationError("artifact bytes do not match the frozen recipe")
    facts = _pixel_facts(rgba8, alpha8)

    expected_report = _seal_report(
        _build_report_base(
            recipe_identity=recipe_identity,
            rgba_identity=artifacts["source_straight_rgba8"],
            alpha_identity=artifacts["derived_alpha8_plane"],
            pixel_facts=facts,
            producer=producer_identity(),
        )
    )
    if report != expected_report:
        raise FixtureGenerationError("generation report contract or producer changed")

    try:
        artifact_entries = sorted(os.listdir(artifacts_fd))
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot list descriptor-anchored artifact directory: {error}"
        ) from error
    expected_artifact_names = sorted(
        [
            PurePosixPath(artifacts["source_straight_rgba8"]["path"]).name,
            PurePosixPath(artifacts["derived_alpha8_plane"]["path"]).name,
        ]
    )
    if artifact_entries != expected_artifact_names:
        raise FixtureGenerationError("artifact directory contains unexpected entries")

    try:
        final_root_entries = sorted(os.listdir(root_fd))
    except (NotImplementedError, OSError) as error:
        raise FixtureGenerationError(
            f"cannot re-list descriptor-anchored bundle root: {error}"
        ) from error
    if final_root_entries != expected_root_entries:
        raise FixtureGenerationError(
            "bundle root membership changed during verification"
        )
    _require_anchored_child_membership(
        root_fd,
        "artifacts",
        artifacts_fd,
        "artifact directory",
    )

    return {
        "definition_input_only": True,
        "fixture_id": FIXTURE_ID,
        "promotion_evidence_eligible": False,
        "report_file_sha256": sha256_bytes(report_data),
        "report_path": report_name,
        "report_self_sha256": self_hash,
        "source_alpha8_sha256": EXPECTED_ALPHA8_SHA256,
        "source_rgba8_sha256": EXPECTED_RGBA8_SHA256,
        "verified": True,
    }


def verify_bundle(raw_root: str) -> dict[str, Any]:
    root, root_fd = _open_external_root(
        raw_root,
        require_empty=False,
        for_writes=False,
    )
    artifacts_fd = -1
    try:
        _require_anchored_root_membership(root, root_fd)
        artifacts_fd = _open_child_directory(
            root_fd,
            "artifacts",
            "artifact directory",
        )
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)
        result = _verify_bundle_at(root_fd, artifacts_fd)
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)
        return result
    finally:
        if artifacts_fd >= 0:
            os.close(artifacts_fd)
        os.close(root_fd)


def generate_bundle(raw_root: str) -> dict[str, Any]:
    rgba8, alpha8 = generate_pixels()
    pixel_facts = _pixel_facts(rgba8, alpha8)
    recipe_data = canonical_json_bytes(build_recipe(), newline=True)
    recipe_digest = sha256_bytes(recipe_data)

    rgba_name = f"source-rgba8.{EXPECTED_RGBA8_SHA256}.rgba8"
    alpha_name = f"source-alpha8.{EXPECTED_ALPHA8_SHA256}.alpha8"
    recipe_name = f"recipe.{recipe_digest}.json"
    rgba_relative = f"artifacts/{rgba_name}"
    alpha_relative = f"artifacts/{alpha_name}"

    rgba_identity = _artifact_identity(
        rgba8,
        path=rgba_relative,
        artifact_contract="raw-straight-srgb-rgba8-v1",
    )
    alpha_identity = _artifact_identity(
        alpha8,
        path=alpha_relative,
        artifact_contract="raw-alpha8-extracted-from-source-rgba8-v1",
    )
    recipe_identity = _identity(recipe_data, path=recipe_name)
    report = _seal_report(
        _build_report_base(
            recipe_identity=recipe_identity,
            rgba_identity=rgba_identity,
            alpha_identity=alpha_identity,
            pixel_facts=pixel_facts,
            producer=producer_identity(),
        )
    )
    report_data = canonical_json_bytes(report, newline=True)
    report_name = f"generation-report.{report['report_sha256']}.json"

    root, root_fd = _open_external_root(
        raw_root,
        require_empty=True,
        for_writes=True,
    )
    artifacts_fd = -1
    artifact_directory_identity: tuple[int, int] | None = None
    created_artifact_entries: list[tuple[str, int, int]] = []
    created_root_entries: list[tuple[str, int, int]] = []
    result: dict[str, Any] | None = None
    try:
        _require_anchored_root_membership(root, root_fd)
        if os.listdir(root_fd):
            raise FixtureGenerationError("bundle root changed and is no longer empty")
        try:
            os.mkdir("artifacts", mode=0o700, dir_fd=root_fd)
        except OSError as error:
            raise FixtureGenerationError(
                f"cannot create artifact directory: {error}"
            ) from error
        artifact_directory = os.stat(
            "artifacts",
            dir_fd=root_fd,
            follow_symlinks=False,
        )
        if not stat.S_ISDIR(artifact_directory.st_mode):
            raise FixtureGenerationError(
                "created artifact directory is not a directory"
            )
        artifact_directory_identity = (
            artifact_directory.st_dev,
            artifact_directory.st_ino,
        )
        _fsync_directory(root_fd, "bundle root")
        _require_anchored_root_membership(root, root_fd)

        artifacts_fd = _open_child_directory(
            root_fd,
            "artifacts",
            "artifact directory",
        )
        opened_artifacts = os.fstat(artifacts_fd)
        if (
            opened_artifacts.st_dev,
            opened_artifacts.st_ino,
        ) != artifact_directory_identity:
            raise FixtureGenerationError(
                "created artifact directory changed before it was anchored"
            )
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)

        _atomic_publish_at(
            artifacts_fd,
            rgba_name,
            rgba8,
            created_entries=created_artifact_entries,
        )
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)
        _atomic_publish_at(
            artifacts_fd,
            alpha_name,
            alpha8,
            created_entries=created_artifact_entries,
        )
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)
        _atomic_publish_at(
            root_fd,
            recipe_name,
            recipe_data,
            created_entries=created_root_entries,
        )
        _require_anchored_root_membership(root, root_fd)
        _atomic_publish_at(
            root_fd,
            report_name,
            report_data,
            created_entries=created_root_entries,
        )
        _require_anchored_root_membership(root, root_fd)
        result = _verify_bundle_at(root_fd, artifacts_fd)
        _require_anchored_child_membership(
            root_fd,
            "artifacts",
            artifacts_fd,
            "artifact directory",
        )
        _require_anchored_root_membership(root, root_fd)
    except (FixtureGenerationError, OSError) as error:
        if isinstance(error, FixtureGenerationError):
            primary_error = error
        else:
            primary_error = FixtureGenerationError(
                f"cannot write fixture bundle: {error}"
            )
        rollback_errors = _rollback_generated_entries(
            root_fd,
            artifacts_fd,
            root_entries=created_root_entries,
            artifact_entries=created_artifact_entries,
            artifact_directory_identity=artifact_directory_identity,
        )
        if rollback_errors:
            raise FixtureGenerationError(
                f"{primary_error}; safe rollback incomplete: "
                + "; ".join(rollback_errors)
            ) from error
        raise primary_error
    finally:
        if artifacts_fd >= 0:
            os.close(artifacts_fd)
        os.close(root_fd)

    if result is None:
        raise FixtureGenerationError("fixture bundle verification produced no result")
    return {**result, "output_root": str(root)}


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--output-root",
        help="absolute canonical path to an existing empty external directory",
    )
    action.add_argument(
        "--verify-root",
        help="absolute canonical path to an existing generated external bundle",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        _interpreter_execution_flags()
        if arguments.output_root is not None:
            result = generate_bundle(arguments.output_root)
        else:
            result = verify_bundle(arguments.verify_root)
    except FixtureGenerationError as error:
        print(f"procedural raster fixture operation failed: {error}", file=sys.stderr)
        return 1
    print(canonical_json_bytes(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
