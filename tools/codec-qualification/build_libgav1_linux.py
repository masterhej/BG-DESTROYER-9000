#!/usr/bin/env python3
"""Produce a two-run, offline, diagnostic libgav1 Linux x64 build record.

This is deliberately an evidence producer, not a package builder.  It consumes a
user-supplied copy of the exact upstream archive, makes two fresh source trees, and
only emits a successful content-addressed report when the reviewed static archive
and public-header snapshots reproduce byte-for-byte.  Nothing it writes is read by
the desktop application.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import selectors
import shlex
import signal
import stat
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping, Sequence


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
TARGET = "x86_64-unknown-linux-gnu"
REPORT_ID = "bgd-libgav1-source-build-linux-x64-v1"
REPORT_SCHEMA_VERSION = 1
VIRTUAL_BUILD_ROOT = Path("/tmp/bg-avif-libgav1-source")

ARCHIVE_SHA256 = "5c2a7b733392a31f4182644abb1e83c32d1aa2027efdd1915ba16bf6a294d731"
ARCHIVE_SIZE_BYTES = 1_218_353
ARCHIVE_MEMBER_COUNT = 408
ARCHIVE_REGULAR_FILE_COUNT = 391
ARCHIVE_DIRECTORY_COUNT = 17
ARCHIVE_REGULAR_BYTES = 7_383_465
EXPECTED_STATIC_SHA256 = "4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b"
EXPECTED_STATIC_SIZE_BYTES = 2_501_492

MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_TOTAL_LOG_BYTES = 16 * 1024 * 1024
LOG_READ_CHUNK_BYTES = 64 * 1024
COMMAND_TIMEOUT_SECONDS = 1_800

REQUIRED_ENVIRONMENT = {
    "HOME": "/nonexistent",
    "LANG": "C",
    "LC_ALL": "C",
    "PATH": "/usr/bin:/bin",
    "SOURCE_DATE_EPOCH": "0",
    "TZ": "UTC",
}

REQUIRED_DEFINITIONS = (
    "-DLIBGAV1_MAX_THREADS=1",
    "-DLIBGAV1_ENABLE_LOGGING=0",
    "-DLIBGAV1_MAX_BITDEPTH=8",
    "-DLIBGAV1_THREADPOOL_USE_STD_MUTEX=1",
)
PUBLIC_HEADERS = (
    "gav1/decoder.h",
    "gav1/decoder_buffer.h",
    "gav1/decoder_settings.h",
    "gav1/frame_buffer.h",
    "gav1/status_code.h",
    "gav1/symbol_visibility.h",
    "gav1/version.h",
)
REQUIRED_SYMBOLS = (
    "Libgav1ComputeFrameBufferInfo",
    "Libgav1DecoderCreate",
    "Libgav1DecoderDequeueFrame",
    "Libgav1DecoderDestroy",
    "Libgav1DecoderEnqueueFrame",
    "Libgav1DecoderGetMaxBitdepth",
    "Libgav1DecoderSignalEOS",
    "Libgav1GetErrorString",
    "Libgav1SetFrameBuffer",
)


@dataclass(frozen=True)
class ToolSpec:
    path: str
    version_argv: tuple[str, ...]
    expected_first_line: str


TOOL_SPECS = {
    "bubblewrap": ToolSpec("/usr/bin/bwrap", ("/usr/bin/bwrap", "--version"), "bubblewrap 0.11.2"),
    "cmake": ToolSpec("/usr/bin/cmake", ("/usr/bin/cmake", "--version"), "cmake version 4.4.2"),
    "ninja": ToolSpec("/usr/bin/ninja", ("/usr/bin/ninja", "--version"), "1.13.2"),
    "cc": ToolSpec("/usr/bin/gcc", ("/usr/bin/gcc", "--version"), "gcc (GCC) 16.1.1 20260728"),
    "cxx": ToolSpec("/usr/bin/c++", ("/usr/bin/c++", "--version"), "c++ (GCC) 16.1.1 20260728"),
    "ar": ToolSpec("/usr/bin/ar", ("/usr/bin/ar", "--version"), "GNU ar (GNU Binutils) 2.47"),
    "ranlib": ToolSpec("/usr/bin/ranlib", ("/usr/bin/ranlib", "--version"), "GNU ranlib (GNU Binutils) 2.47"),
    "nm": ToolSpec("/usr/bin/nm", ("/usr/bin/nm", "--version"), "GNU nm (GNU Binutils) 2.47"),
}


class BuildError(RuntimeError):
    """The diagnostic source build could not satisfy its sealed contract."""


def _canonical_json(payload: Any) -> bytes:
    return (
        json.dumps(payload, allow_nan=False, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    ).encode("utf-8")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _canonical_absolute(raw: str, *, label: str, exists: bool) -> Path:
    if not raw or "\x00" in raw or not os.path.isabs(raw) or os.path.normpath(raw) != raw:
        raise BuildError(f"{label} must be an absolute, lexically canonical path")
    path = Path(raw)
    probe = path if exists or path.exists() else path.parent
    try:
        resolved = probe.resolve(strict=True)
    except OSError as error:
        raise BuildError(f"cannot resolve {label}: {error}") from error
    if resolved != probe:
        raise BuildError(f"{label} must not contain symlinked path components")
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_identity(path: Path, *, relative_to: Path | None = None) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise BuildError(f"cannot stat {path}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
        raise BuildError(f"expected a regular non-symlink file: {path}")
    recorded = path.relative_to(relative_to).as_posix() if relative_to else str(path)
    return {"path": recorded, "sha256": sha256_file(path), "size_bytes": metadata.st_size}


def validate_archive_path(raw: str) -> Path:
    path = _canonical_absolute(raw, label="libgav1 archive", exists=True)
    if _inside(path, REPOSITORY_ROOT):
        raise BuildError("libgav1 archive must remain outside the repository")
    try:
        metadata = path.lstat()
    except OSError as error:
        raise BuildError(f"cannot stat libgav1 archive: {error}") from error
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
        raise BuildError("libgav1 archive must be a regular non-symlink file")
    if metadata.st_size != ARCHIVE_SIZE_BYTES:
        raise BuildError(
            f"libgav1 archive size mismatch: expected {ARCHIVE_SIZE_BYTES}, got {metadata.st_size}"
        )
    digest = sha256_file(path)
    if digest != ARCHIVE_SHA256:
        raise BuildError(f"libgav1 archive SHA-256 mismatch: expected {ARCHIVE_SHA256}, got {digest}")
    return path


def prepare_output_root(raw: str) -> Path:
    root = _canonical_absolute(raw, label="output root", exists=False)
    if root == Path(root.anchor) or root == Path.home() or _inside(root, REPOSITORY_ROOT) or _inside(REPOSITORY_ROOT, root):
        raise BuildError("output root is too broad or overlaps the repository")
    if root.exists():
        try:
            metadata = root.lstat()
            if not stat.S_ISDIR(metadata.st_mode) or root.is_symlink():
                raise BuildError("output root must be a non-symlink directory")
            if next(root.iterdir(), None) is not None:
                raise BuildError("output root must be empty")
        except OSError as error:
            raise BuildError(f"cannot inspect output root: {error}") from error
    else:
        try:
            root.mkdir(mode=0o700)
        except OSError as error:
            raise BuildError(f"cannot create output root: {error}") from error
    return root


def _identity_tuple(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)


def snapshot_archive(archive: Path, output_root: Path) -> dict[str, Any]:
    """Copy bytes from one no-follow descriptor and reject source replacement."""
    flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(archive, flags)
    except OSError as error:
        raise BuildError(f"cannot open libgav1 archive without following links: {error}") from error
    destination = output_root / "sources" / "libgav1.tar.gz"
    destination.parent.mkdir(mode=0o700)
    digest = hashlib.sha256()
    total = 0
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size != ARCHIVE_SIZE_BYTES:
            raise BuildError("libgav1 archive changed before the snapshot")
        with destination.open("xb", buffering=0) as target:
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > ARCHIVE_SIZE_BYTES:
                    raise BuildError("libgav1 archive grew while being copied")
                digest.update(chunk)
                if target.write(chunk) != len(chunk):
                    raise BuildError("libgav1 archive snapshot had a short write")
            target.flush()
            os.fsync(target.fileno())
        after = os.fstat(descriptor)
    except OSError as error:
        raise BuildError(f"cannot snapshot libgav1 archive: {error}") from error
    finally:
        os.close(descriptor)
    if _identity_tuple(before) != _identity_tuple(after) or total != ARCHIVE_SIZE_BYTES or digest.hexdigest() != ARCHIVE_SHA256:
        raise BuildError("libgav1 archive changed or did not match while being snapshotted")
    destination.chmod(0o444)
    parent_descriptor = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(parent_descriptor)
    finally:
        os.close(parent_descriptor)
    identity = file_identity(destination, relative_to=output_root)
    if identity["sha256"] != ARCHIVE_SHA256 or identity["size_bytes"] != ARCHIVE_SIZE_BYTES:
        raise BuildError("persisted libgav1 archive snapshot identity mismatch")
    identity.update({"revision": "7242c562cb83b18de96bd9a5df94bb1bff4fb329", "path_recorded": False, "fsynced_no_follow_snapshot": True})
    return identity


def _validated_member_name(name: str) -> str:
    if not name or "\\" in name or name.startswith("/"):
        raise BuildError(f"libgav1 archive has an unsafe member path: {name!r}")
    trimmed = name[:-1] if name.endswith("/") else name
    if not trimmed or any(part in ("", ".", "..") for part in trimmed.split("/")):
        raise BuildError(f"libgav1 archive has an unsafe member path: {name!r}")
    parts = PurePosixPath(trimmed).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise BuildError(f"libgav1 archive has an unsafe member path: {name!r}")
    return "/".join(parts)


def validate_archive_members(members: Iterable[tarfile.TarInfo]) -> None:
    entries = list(members)
    names: set[str] = set()
    regular = 0
    directories = 0
    regular_bytes = 0
    top_levels: set[str] = set()
    for member in entries:
        normalized = _validated_member_name(member.name)
        if normalized in names:
            raise BuildError(f"libgav1 archive has a duplicate member: {normalized!r}")
        names.add(normalized)
        top_levels.add(PurePosixPath(normalized).parts[0])
        if member.isdir():
            directories += 1
        elif member.isreg():
            regular += 1
            if member.size < 0:
                raise BuildError("libgav1 archive contains a negative-sized member")
            regular_bytes += member.size
        else:
            raise BuildError(f"libgav1 archive has an unsupported member type: {normalized!r}")
    observed = (len(entries), regular, directories, regular_bytes)
    expected = (ARCHIVE_MEMBER_COUNT, ARCHIVE_REGULAR_FILE_COUNT, ARCHIVE_DIRECTORY_COUNT, ARCHIVE_REGULAR_BYTES)
    if observed != expected:
        raise BuildError(f"libgav1 archive topology mismatch: expected {expected}, got {observed}")
    if len(top_levels) < 2:
        raise BuildError("libgav1 archive unexpectedly has one enclosing root directory")


def extract_snapshot(snapshot: Path, destination: Path) -> None:
    try:
        data = snapshot.read_bytes()
    except OSError as error:
        raise BuildError(f"cannot read verified libgav1 archive snapshot: {error}") from error
    if len(data) != ARCHIVE_SIZE_BYTES or hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256:
        raise BuildError("verified libgav1 archive snapshot drifted before extraction")
    destination.mkdir(mode=0o700)
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
            members = bundle.getmembers()
            validate_archive_members(members)
            bundle.extractall(destination, members=members, filter="data")
    except (OSError, tarfile.TarError) as error:
        raise BuildError(f"cannot extract verified libgav1 archive: {error}") from error
    for path in destination.rglob("*"):
        try:
            metadata = path.lstat()
        except OSError as error:
            raise BuildError(f"cannot inspect extracted libgav1 member: {error}") from error
        if path.is_symlink() or not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
            raise BuildError("extracted libgav1 tree contains an unsupported member")


def _run_host_version(spec: ToolSpec) -> str:
    path = Path(spec.path)
    try:
        metadata = path.lstat()
    except OSError as error:
        raise BuildError(f"cannot stat required tool {spec.path}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink() or path.resolve(strict=True) != path:
        raise BuildError(f"required tool must be an exact regular executable: {spec.path}")
    try:
        result = subprocess.run(spec.version_argv, check=False, capture_output=True, env={"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin:/bin"}, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BuildError(f"cannot probe required tool {spec.path}: {error}") from error
    output = (result.stdout + result.stderr).decode("utf-8", errors="strict").splitlines()
    if result.returncode != 0 or not output or output[0] != spec.expected_first_line:
        observed = output[0] if output else "<no output>"
        raise BuildError(f"tool version mismatch for {spec.path}: expected {spec.expected_first_line!r}, got {observed!r}")
    return output[0]


def probe_tools() -> dict[str, Any]:
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
        raise BuildError("libgav1 diagnostic source build requires Linux x86_64")
    tools: dict[str, Any] = {}
    for name, spec in TOOL_SPECS.items():
        _run_host_version(spec)
        identity = file_identity(Path(spec.path))
        identity.update({"path": spec.path, "version_first_line": spec.expected_first_line})
        tools[name] = identity
    return tools


def producer_identity() -> dict[str, Any]:
    return {"driver": file_identity(SCRIPT_PATH, relative_to=REPOSITORY_ROOT)}


class _LogBudget:
    def __init__(self) -> None:
        self.total = 0

    def consume(self, amount: int, label: str) -> None:
        if amount < 0 or self.total + amount > MAX_TOTAL_LOG_BYTES:
            raise BuildError(f"{label} exceeded the aggregate {MAX_TOTAL_LOG_BYTES}-byte log limit")
        self.total += amount


class OfflineRunner:
    def __init__(self, output_root: Path, run_root: Path, budget: _LogBudget) -> None:
        self.output_root = output_root
        self.run_root = run_root
        self.budget = budget
        self.logs = run_root / "logs"
        self.logs.mkdir(mode=0o700)
        self.records: list[dict[str, Any]] = []
        self.counter = 0

    def _sandbox_path(self, value: str) -> str:
        return value.replace(str(self.run_root), str(VIRTUAL_BUILD_ROOT))

    def _sandbox_command(self, argv: Sequence[str], cwd: Path) -> tuple[list[str], list[str], str]:
        sandbox_argv = [self._sandbox_path(str(value)) for value in argv]
        sandbox_cwd = self._sandbox_path(str(cwd))
        command = [
            "/usr/bin/bwrap", "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/",
            "--tmpfs", "/tmp", "--dir", str(VIRTUAL_BUILD_ROOT), "--bind", str(self.run_root),
            str(VIRTUAL_BUILD_ROOT), "--dev", "/dev", "--proc", "/proc", "--clearenv", "--chdir", sandbox_cwd,
        ]
        for key, value in sorted(REQUIRED_ENVIRONMENT.items()):
            command.extend(("--setenv", key, value))
        command.extend(("--", *sandbox_argv))
        return command, sandbox_argv, sandbox_cwd

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired as error:
            raise BuildError("cannot reap a terminated source-build command") from error

    def _execute(self, label: str, command: Sequence[str], stdout: Any, stderr: Any) -> int:
        selector = selectors.DefaultSelector()
        process: subprocess.Popen[bytes] | None = None
        streams: dict[str, tuple[Any, int]] = {"stdout": (stdout, 0), "stderr": (stderr, 0)}
        deadline = time.monotonic() + COMMAND_TIMEOUT_SECONDS
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin:/bin"}, start_new_session=True)
            if process.stdout is None or process.stderr is None:
                raise BuildError(f"{label} did not expose output pipes")
            for name, handle in (("stdout", process.stdout), ("stderr", process.stderr)):
                os.set_blocking(handle.fileno(), False)
                selector.register(handle, selectors.EVENT_READ, name)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BuildError(f"{label} exceeded {COMMAND_TIMEOUT_SECONDS} seconds")
                for key, _ in selector.select(min(remaining, 0.25)):
                    name = key.data
                    target, amount = streams[name]
                    limit = min(LOG_READ_CHUNK_BYTES, MAX_LOG_BYTES - amount + 1, MAX_TOTAL_LOG_BYTES - self.budget.total + 1)
                    chunk = os.read(key.fileobj.fileno(), max(1, limit))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    if amount + len(chunk) > MAX_LOG_BYTES:
                        raise BuildError(f"{label} {name} exceeded {MAX_LOG_BYTES} bytes")
                    self.budget.consume(len(chunk), f"{label} {name}")
                    if target.write(chunk) != len(chunk):
                        raise BuildError(f"{label} {name} had a short log write")
                    streams[name] = (target, amount + len(chunk))
            remaining = deadline - time.monotonic()
            if remaining <= 0 and process.poll() is None:
                raise BuildError(f"{label} exceeded {COMMAND_TIMEOUT_SECONDS} seconds")
            return process.wait(timeout=max(0.001, remaining))
        except BuildError:
            if process is not None:
                self._terminate(process)
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            if process is not None:
                self._terminate(process)
            raise BuildError(f"cannot execute {label}: {error}") from error
        finally:
            selector.close()
            if process is not None:
                for handle in (process.stdout, process.stderr):
                    if handle is not None and not handle.closed:
                        handle.close()

    def run(self, label: str, argv: Sequence[str], *, cwd: Path) -> str:
        self.counter += 1
        prefix = f"{self.counter:02d}-{label}"
        stdout_path = self.logs / f"{prefix}.stdout.log"
        stderr_path = self.logs / f"{prefix}.stderr.log"
        command, sandbox_argv, sandbox_cwd = self._sandbox_command(argv, cwd)
        try:
            with stdout_path.open("xb", buffering=0) as stdout, stderr_path.open("xb", buffering=0) as stderr:
                code = self._execute(label, command, stdout, stderr)
                os.fsync(stdout.fileno())
                os.fsync(stderr.fileno())
        except OSError as error:
            raise BuildError(f"cannot persist command logs for {label}: {error}") from error
        record = {
            "label": label,
            "argv": sandbox_argv,
            "cwd": sandbox_cwd,
            "environment": dict(sorted(REQUIRED_ENVIRONMENT.items())),
            "network_namespace": "bubblewrap-unshare-net",
            "ambient_environment_cleared": True,
            "exit_code": code,
            "stdout": file_identity(stdout_path, relative_to=self.output_root),
            "stderr": file_identity(stderr_path, relative_to=self.output_root),
        }
        self.records.append(record)
        if code != 0:
            raise BuildError(f"{label} failed with exit code {code}")
        try:
            return stdout_path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as error:
            raise BuildError(f"cannot read {label} output as UTF-8: {error}") from error


def validate_compile_commands(output: str) -> dict[str, Any]:
    cxx_commands: list[str] = []
    for line in output.splitlines():
        try:
            words = shlex.split(line)
        except ValueError as error:
            raise BuildError(f"cannot parse emitted ninja command: {error}") from error
        if "-c" in words and any(word.endswith(".cc") for word in words):
            cxx_commands.append(line)
    if len(cxx_commands) != 117:
        raise BuildError(f"expected 117 libgav1 C++ compile commands, got {len(cxx_commands)}")
    for definition in REQUIRED_DEFINITIONS:
        missing = [line for line in cxx_commands if definition not in line]
        if missing:
            raise BuildError(f"{len(missing)} libgav1 C++ commands lack required definition {definition}")
    return {"cxx_command_count": len(cxx_commands), "required_definitions": list(REQUIRED_DEFINITIONS), "all_commands_satisfied": True}


def _reject_warnings(run_root: Path) -> None:
    forbidden = ("warning:", "cmake warning", "manually-specified variables were not used")
    for path in sorted((run_root / "logs").glob("*.log")):
        text = path.read_text(encoding="utf-8", errors="strict").lower()
        if any(value in text for value in forbidden):
            raise BuildError(f"source-build warning or unused cache variable in {path.name}")


def _copy_read_only(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        with source.open("rb") as incoming, destination.open("xb", buffering=0) as outgoing:
            while True:
                chunk = incoming.read(1024 * 1024)
                if not chunk:
                    break
                if outgoing.write(chunk) != len(chunk):
                    raise BuildError(f"short artifact write to {destination}")
            outgoing.flush()
            os.fsync(outgoing.fileno())
        destination.chmod(0o444)
    except OSError as error:
        raise BuildError(f"cannot copy artifact {source}: {error}") from error


def _defined_symbols(output: str) -> set[str]:
    symbols: set[str] = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 3 and len(fields[-2]) == 1 and fields[-2].isalpha() and fields[-2].upper() != "U":
            symbols.add(fields[-1])
    return symbols


def _build_clean_run(output_root: Path, run_number: int, snapshot: Path, budget: _LogBudget) -> dict[str, Any]:
    run_root = output_root / f"clean-{run_number}"
    run_root.mkdir(mode=0o700)
    source_root = run_root / "source"
    extract_snapshot(snapshot, source_root)
    build_root = run_root / "build"
    runner = OfflineRunner(output_root, run_root, budget)
    configure = (
        "/usr/bin/cmake", "-Wno-deprecated", "-S", str(source_root), "-B", str(build_root), "-G", "Ninja",
        "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=OFF", "-DLIBGAV1_ENABLE_OPTIMIZATIONS=ON",
        "-DLIBGAV1_ENABLE_AVX2=ON", "-DLIBGAV1_ENABLE_NEON=OFF", "-DLIBGAV1_ENABLE_SSE4_1=ON",
        "-DLIBGAV1_ENABLE_EXAMPLES=OFF", "-DLIBGAV1_ENABLE_TESTS=OFF", "-DLIBGAV1_MAX_BITDEPTH=8",
        "-DLIBGAV1_THREADPOOL_USE_STD_MUTEX=1", "-DLIBGAV1_CXX_FLAGS=-DLIBGAV1_MAX_THREADS=1 -DLIBGAV1_ENABLE_LOGGING=0",
    )
    runner.run("configure", configure, cwd=run_root)
    runner.run("build", ("/usr/bin/cmake", "--build", str(build_root), "--", "-j2"), cwd=run_root)
    commands = runner.run("compile-commands", ("/usr/bin/ninja", "-C", str(build_root), "-t", "commands"), cwd=run_root)
    compile_contract = validate_compile_commands(commands)
    _reject_warnings(run_root)
    built_archive = build_root / "libgav1.a"
    if not built_archive.is_file():
        raise BuildError("libgav1 build did not produce libgav1.a")
    artifact = run_root / "artifacts" / "libgav1-static" / "libgav1.a"
    _copy_read_only(built_archive, artifact)
    artifact_identity = file_identity(artifact, relative_to=output_root)
    if artifact_identity["sha256"] != EXPECTED_STATIC_SHA256 or artifact_identity["size_bytes"] != EXPECTED_STATIC_SIZE_BYTES:
        raise BuildError(f"libgav1 static archive identity mismatch: expected {EXPECTED_STATIC_SHA256}/{EXPECTED_STATIC_SIZE_BYTES}, got {artifact_identity['sha256']}/{artifact_identity['size_bytes']}")
    headers: list[dict[str, Any]] = []
    for relative in PUBLIC_HEADERS:
        source = source_root / "src" / relative
        if not source.is_file() or source.is_symlink():
            raise BuildError(f"missing public libgav1 header {relative}")
        destination = run_root / "artifacts" / "libgav1-public-headers" / relative
        _copy_read_only(source, destination)
        identity = file_identity(destination, relative_to=output_root)
        identity["source_relative_path"] = f"src/{relative}"
        headers.append(identity)
    nm = runner.run("static-symbols", ("/usr/bin/nm", "-g", "--defined-only", str(artifact)), cwd=run_root)
    symbols = _defined_symbols(nm)
    missing = sorted(set(REQUIRED_SYMBOLS) - symbols)
    if missing:
        raise BuildError(f"libgav1 public static symbol contract missing {missing}")
    if file_identity(artifact, relative_to=output_root) != artifact_identity:
        raise BuildError("libgav1 static archive changed during symbol inventory")
    return {
        "run_id": f"clean-{run_number}",
        "fresh_source_extraction": True,
        "commands": runner.records,
        "compile_command_contract": compile_contract,
        "warnings_or_unused_cache_variables": False,
        "static_archive": artifact_identity,
        "public_headers": headers,
        "symbol_contract": {"required_defined_symbols": list(REQUIRED_SYMBOLS), "all_required_symbols_present": True},
    }


def _cross_run_identity(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if len(runs) != 2:
        raise BuildError("libgav1 source build requires exactly two clean runs")
    first_archive = runs[0]["static_archive"]
    second_archive = runs[1]["static_archive"]
    if {key: first_archive[key] for key in ("sha256", "size_bytes")} != {key: second_archive[key] for key in ("sha256", "size_bytes")}:
        raise BuildError("two clean libgav1 static archives did not reproduce")
    first_headers = [(item["source_relative_path"], item["sha256"], item["size_bytes"]) for item in runs[0]["public_headers"]]
    second_headers = [(item["source_relative_path"], item["sha256"], item["size_bytes"]) for item in runs[1]["public_headers"]]
    if first_headers != second_headers:
        raise BuildError("two clean libgav1 public-header snapshots did not reproduce")
    return {
        "two_clean_runs": True,
        "static_archive_byte_identical": True,
        "public_headers_byte_identical": True,
        "path_independent_reproducibility": False,
        "path_normalization": {"virtual_build_root": str(VIRTUAL_BUILD_ROOT), "claim": "same-host-path-normalized-two-clean-build-determinism"},
    }


def write_content_addressed(directory: Path, stem: str, payload: Any, *, relative_to: Path) -> dict[str, Any]:
    data = _canonical_json(payload)
    digest = hashlib.sha256(data).hexdigest()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    final = directory / f"{stem}.{digest}.json"
    temporary = directory / f".{stem}.{digest}.tmp"
    try:
        with temporary.open("xb", buffering=0) as handle:
            if handle.write(data) != len(data):
                raise BuildError("short content-addressed report write")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, final)
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise BuildError(f"cannot persist content-addressed report: {error}") from error
    return file_identity(final, relative_to=relative_to)


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libgav1-archive", required=True)
    parser.add_argument("--output-root", required=True)
    return parser.parse_args(argv)


def _failure_payload(error: BuildError, *, output_root: Path, archive: Mapping[str, Any] | None, tools: Mapping[str, Any] | None) -> dict[str, Any]:
    partial = [file_identity(path, relative_to=output_root) for path in sorted(output_root.rglob("*")) if path.is_file() and not path.is_symlink()]
    return {
        "schema_version": 1,
        "report_type": "qualification-libgav1-source-build-failure",
        "qualification_only": True,
        "promotion_eligible": False,
        "archive": archive,
        "toolchain": tools,
        "error": str(error),
        "partial_files": partial,
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        archive = validate_archive_path(arguments.libgav1_archive)
        output_root = prepare_output_root(arguments.output_root)
        tools = probe_tools()
        producer = producer_identity()
    except BuildError as error:
        print(f"libgav1 qualification build rejected: {error}", file=sys.stderr)
        return 1
    snapshot_identity: dict[str, Any] | None = None
    try:
        snapshot_identity = snapshot_archive(archive, output_root)
        snapshot = output_root / snapshot_identity["path"]
        budget = _LogBudget()
        runs = [_build_clean_run(output_root, number, snapshot, budget) for number in (1, 2)]
        reproducibility = _cross_run_identity(runs)
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "report_id": REPORT_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "target": TARGET,
            "producer": producer,
            "archive": snapshot_identity,
            "archive_topology": {
                "flat_archive": True,
                "member_count": ARCHIVE_MEMBER_COUNT,
                "regular_file_count": ARCHIVE_REGULAR_FILE_COUNT,
                "directory_count": ARCHIVE_DIRECTORY_COUNT,
                "regular_file_bytes": ARCHIVE_REGULAR_BYTES,
                "links_or_devices": False,
            },
            "toolchain": tools,
            "sandbox": {"virtual_build_root": str(VIRTUAL_BUILD_ROOT), "network_access": "forbidden-by-bubblewrap-unshare-net", "environment": dict(sorted(REQUIRED_ENVIRONMENT.items())), "ambient_environment_cleared": True},
            "recipe": {"cmake_generator": "Ninja", "cmake_deprecation_notice_suppressed": True, "build_parallelism": 2, "thread_cap": 1, "logging": "disabled", "max_bitdepth": 8, "build_shared_libraries": False},
            "runs": runs,
            "command_log_budget_bytes": MAX_TOTAL_LOG_BYTES,
            "command_log_bytes": budget.total,
            "reproducibility": reproducibility,
            "claims": {"same_host_linux_x64_diagnostic_only": True, "transitive_toolchain_closed": False, "independent_avif_container_parser_exists": False, "native_decoder_wrapper_exists": False, "candidate_parity_exists": False, "release_or_promotion_claim": False},
        }
        binding = write_content_addressed(output_root / "evidence", "libgav1-source-build-report", report, relative_to=output_root)
    except BuildError as error:
        failure = _failure_payload(error, output_root=output_root, archive=snapshot_identity, tools=tools)
        binding = write_content_addressed(output_root / "evidence", "libgav1-source-build-failure", failure, relative_to=output_root)
        print(f"libgav1 qualification build failed closed; evidence: {output_root / binding['path']}: {error}", file=sys.stderr)
        return 1
    print(f"libgav1 two-run diagnostic source build succeeded; report: {output_root / binding['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
