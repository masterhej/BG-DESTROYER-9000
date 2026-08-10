#!/usr/bin/env python3
"""Produce a two-clean-build record for the Linux libgav1 independent runner.

This qualification-only producer is deliberately outside the application build.
It snapshots the tiny standalone Rust/C source set, vendors the exact locked Rust
packages offline, and builds the opt-in independent AVIF join executable twice at
one virtual path.  A success is same-host diagnostic evidence only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import selectors
import signal
import stat
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping, Sequence


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
PROBE_ROOT = REPOSITORY_ROOT / "tools/codec-probes/avif-libgav1"
TARGET = "x86_64-unknown-linux-gnu"
REPORT_ID = "bgd-libgav1-independent-runner-build-linux-x64-v1"
REPORT_SCHEMA_VERSION = 1
SOURCE_REPORT_NAME = (
    "libgav1-source-build-report."
    "992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json"
)
SOURCE_REPORT_SHA256 = "992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12"
SOURCE_REPORT_SIZE_BYTES = 14_148
STATIC_SHA256 = "4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b"
STATIC_SIZE_BYTES = 2_501_492
PUBLIC_HEADERS = (
    "gav1/decoder.h",
    "gav1/decoder_buffer.h",
    "gav1/decoder_settings.h",
    "gav1/frame_buffer.h",
    "gav1/status_code.h",
    "gav1/symbol_visibility.h",
    "gav1/version.h",
)
RUNNER_SOURCES = (
    "Cargo.lock",
    "Cargo.toml",
    "build.rs",
    "native/libgav1_shim.c",
    "native/libgav1_shim.h",
    "src/lib.rs",
    "src/main.rs",
)
VIRTUAL_OUTPUT_ROOT = Path("/tmp/bg-avif-libgav1-independent-runner-output")
VIRTUAL_RUN_ROOT = Path("/tmp/bg-avif-libgav1-independent-runner")
VIRTUAL_NATIVE_ROOT = Path("/opt/bgd-libgav1-source-build")
VIRTUAL_VENDOR_ROOT = Path("/opt/bgd-cargo-vendor")
VIRTUAL_TOOLCHAIN_ROOT = Path("/opt/bgd-rust-toolchain")
VIRTUAL_REGISTRY_ROOT = Path("/opt/bgd-cargo-home/registry")
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_TOTAL_LOG_BYTES = 24 * 1024 * 1024
LOG_READ_CHUNK_BYTES = 64 * 1024
COMMAND_TIMEOUT_SECONDS = 1_800
MAX_VENDOR_FILE_BYTES = 64 * 1024 * 1024
MAX_VENDOR_TOTAL_BYTES = 256 * 1024 * 1024
MAX_VENDOR_FILES = 20_000
MAX_VENDOR_PACKAGES = 64
FORBIDDEN_DYNAMIC_TOKENS = ("avif", "aom", "dav1d", "heif", "libgav1")
BASE_ENVIRONMENT = {
    "HOME": "/nonexistent",
    "LANG": "C",
    "LC_ALL": "C",
    "SOURCE_DATE_EPOCH": "0",
    "TZ": "UTC",
}


class BuildError(RuntimeError):
    """A diagnostic build input or output did not meet this exact contract."""


@dataclass(frozen=True)
class Toolchain:
    root: Path
    cargo: Path
    rustc: Path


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


def _require_directory(path: Path, label: str) -> None:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise BuildError(f"cannot stat {label}: {error}") from error
    if not stat.S_ISDIR(metadata.st_mode) or path.is_symlink():
        raise BuildError(f"{label} must be a non-symlink directory")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as error:
        raise BuildError(f"cannot hash {path}: {error}") from error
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


def _identity_tuple(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)


def _copy_regular_checked(source: Path, destination: Path) -> dict[str, Any]:
    flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(source, flags)
    except OSError as error:
        raise BuildError(f"cannot open source file without following links: {source}: {error}") from error
    digest = hashlib.sha256()
    total = 0
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise BuildError(f"source must be a regular file: {source}")
        destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with destination.open("xb", buffering=0) as target:
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_VENDOR_FILE_BYTES:
                    raise BuildError(f"source file exceeds the {MAX_VENDOR_FILE_BYTES}-byte limit: {source}")
                digest.update(chunk)
                if target.write(chunk) != len(chunk):
                    raise BuildError(f"short snapshot write to {destination}")
            target.flush()
            os.fsync(target.fileno())
        after = os.fstat(descriptor)
    except OSError as error:
        raise BuildError(f"cannot snapshot {source}: {error}") from error
    finally:
        os.close(descriptor)
    if _identity_tuple(before) != _identity_tuple(after):
        raise BuildError(f"source changed while being snapshotted: {source}")
    destination.chmod(0o444)
    identity = file_identity(destination)
    if identity["sha256"] != digest.hexdigest() or identity["size_bytes"] != total:
        raise BuildError(f"persisted snapshot identity mismatch: {destination}")
    return identity


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise BuildError(f"cannot sync directory {path}: {error}") from error


def _safe_relative(value: str, label: str) -> PurePosixPath:
    if not value or "\x00" in value or "\\" in value or value.startswith("/"):
        raise BuildError(f"{label} must be a safe relative path")
    parts = PurePosixPath(value).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise BuildError(f"{label} must be a safe relative path")
    return PurePosixPath(*parts)


def prepare_output_root(raw: str) -> Path:
    root = _canonical_absolute(raw, label="output root", exists=False)
    if root == Path(root.anchor) or root == Path.home() or _inside(root, REPOSITORY_ROOT) or _inside(REPOSITORY_ROOT, root):
        raise BuildError("output root is too broad or overlaps the repository")
    if root.exists():
        _require_directory(root, "output root")
        try:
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


def _external_directory(raw: str, label: str, *, output_root: Path | None = None) -> Path:
    path = _canonical_absolute(raw, label=label, exists=True)
    _require_directory(path, label)
    if _inside(path, REPOSITORY_ROOT) or (output_root is not None and (_inside(path, output_root) or _inside(output_root, path))):
        raise BuildError(f"{label} must be repository- and output-external")
    return path


def validate_source_build_root(raw: str, *, output_root: Path | None = None) -> dict[str, Any]:
    root = _external_directory(raw, "libgav1 source-build root", output_root=output_root)
    report = root / "evidence" / SOURCE_REPORT_NAME
    identity = file_identity(report, relative_to=root)
    if identity["sha256"] != SOURCE_REPORT_SHA256 or identity["size_bytes"] != SOURCE_REPORT_SIZE_BYTES:
        raise BuildError("sealed libgav1 source-build report identity mismatch")
    try:
        report_value = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise BuildError(f"cannot parse sealed libgav1 source-build report: {error}") from error
    if not isinstance(report_value, dict) or report_value.get("report_id") != "bgd-libgav1-source-build-linux-x64-v1":
        raise BuildError("sealed libgav1 source-build report contract mismatch")
    static = root / "clean-1/artifacts/libgav1-static/libgav1.a"
    static_identity = file_identity(static, relative_to=root)
    if static_identity["sha256"] != STATIC_SHA256 or static_identity["size_bytes"] != STATIC_SIZE_BYTES:
        raise BuildError("sealed libgav1 static archive identity mismatch")
    headers_root = root / "clean-1/artifacts/libgav1-public-headers"
    _require_directory(headers_root, "sealed libgav1 public-header snapshot")
    headers: list[dict[str, Any]] = []
    observed: set[str] = set()
    for path in sorted(headers_root.rglob("*")):
        relative = path.relative_to(headers_root).as_posix()
        try:
            metadata = path.lstat()
        except OSError as error:
            raise BuildError(f"cannot stat sealed libgav1 public-header entry {path}: {error}") from error
        if path.is_symlink():
            raise BuildError("sealed libgav1 public-header snapshot must not contain symlinks")
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise BuildError("sealed libgav1 public-header snapshot has a non-regular entry")
        observed.add(relative)
        headers.append(file_identity(path, relative_to=root))
    if observed != set(PUBLIC_HEADERS):
        raise BuildError("sealed libgav1 public-header snapshot has an unexpected file set")
    return {"root_recorded": False, "report": identity, "static_archive": static_identity, "public_headers": headers}


def validate_toolchain(raw: str, *, output_root: Path | None = None) -> Toolchain:
    root = _external_directory(raw, "Rust toolchain", output_root=output_root)
    cargo = root / "bin/cargo"
    rustc = root / "bin/rustc"
    file_identity(cargo)
    file_identity(rustc)
    return Toolchain(root=root, cargo=cargo, rustc=rustc)


def validate_registry(raw: str, *, output_root: Path | None = None) -> Path:
    registry = _external_directory(raw, "Cargo registry", output_root=output_root)
    for child in ("cache", "index", "src"):
        _require_directory(registry / child, f"Cargo registry {child}")
    return registry


def snapshot_runner_sources(output_root: Path) -> list[dict[str, Any]]:
    destination_root = output_root / "sources" / "avif-libgav1"
    bindings: list[dict[str, Any]] = []
    for relative in RUNNER_SOURCES:
        source = PROBE_ROOT / relative
        destination = destination_root / relative
        identity = _copy_regular_checked(source, destination)
        bindings.append({"path": relative, "sha256": identity["sha256"], "size_bytes": identity["size_bytes"]})
    _fsync_directory(destination_root)
    return bindings


def _lock_registry_packages(lock_path: Path) -> dict[str, dict[str, str]]:
    try:
        document = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise BuildError(f"cannot parse snapped Cargo.lock: {error}") from error
    packages = document.get("package")
    if not isinstance(packages, list):
        raise BuildError("snapped Cargo.lock has no package list")
    result: dict[str, dict[str, str]] = {}
    for package in packages:
        if not isinstance(package, dict):
            raise BuildError("snapped Cargo.lock contains an invalid package")
        source = package.get("source")
        if source is None:
            continue
        name, version, checksum = package.get("name"), package.get("version"), package.get("checksum")
        if not isinstance(name, str) or not isinstance(version, str) or not isinstance(checksum, str):
            raise BuildError("registry package lock entry is incomplete")
        if not source.startswith("registry+") or not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise BuildError("runner lock contains an unsupported registry package binding")
        key = f"{name}-{version}"
        if key in result:
            raise BuildError(f"duplicate registry package in snapped lockfile: {key}")
        result[key] = {"name": name, "version": version, "checksum": checksum}
    if not result or len(result) > MAX_VENDOR_PACKAGES:
        raise BuildError("snapped Cargo.lock registry package count is outside the build contract")
    return result


def _walk_regular_files(root: Path) -> Iterable[tuple[str, Path]]:
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        try:
            metadata = path.lstat()
        except OSError as error:
            raise BuildError(f"cannot stat vendored source {path}: {error}") from error
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
            raise BuildError(f"vendored source has a non-regular entry: {path}")
        yield relative, path


def validate_vendor_tree(vendor_root: Path, lock_path: Path) -> list[dict[str, Any]]:
    _require_directory(vendor_root, "vendored Cargo source root")
    expected = _lock_registry_packages(lock_path)
    directories = [path for path in sorted(vendor_root.iterdir())]
    if any(not path.is_dir() or path.is_symlink() for path in directories):
        raise BuildError("vendored Cargo source root has a non-directory entry")
    observed = {path.name for path in directories}
    if observed != set(expected):
        raise BuildError("vendored Cargo source directories differ from the snapped lockfile")
    total_bytes = 0
    total_files = 0
    packages: list[dict[str, Any]] = []
    for directory in directories:
        checksum_path = directory / ".cargo-checksum.json"
        try:
            checksum = json.loads(checksum_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise BuildError(f"cannot parse vendored package checksum {directory.name}: {error}") from error
        if not isinstance(checksum, dict) or set(checksum) not in ({"files", "package"}, {"$comment", "files", "package"}):
            raise BuildError(f"vendored package checksum shape is invalid: {directory.name}")
        if "$comment" in checksum and checksum["$comment"] != "This file only protects against accidental modifications. It is not a security mechanism and does not protect against malicious changes.":
            raise BuildError(f"vendored package checksum comment is unsupported: {directory.name}")
        files = checksum["files"]
        if not isinstance(files, dict) or not isinstance(checksum["package"], str):
            raise BuildError(f"vendored package checksum values are invalid: {directory.name}")
        locked = expected[directory.name]
        if checksum["package"] != locked["checksum"]:
            raise BuildError(f"vendored package checksum disagrees with Cargo.lock: {directory.name}")
        normalized: dict[str, str] = {}
        for relative, digest in files.items():
            safe = _safe_relative(relative, f"vendored package path {directory.name}").as_posix()
            if safe in normalized or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise BuildError(f"vendored package file checksum is invalid: {directory.name}")
            normalized[safe] = digest
        physical = dict(_walk_regular_files(directory))
        if set(physical) != set(normalized) | {".cargo-checksum.json"}:
            raise BuildError(f"vendored package file set is not exactly checksummed: {directory.name}")
        entries: list[dict[str, Any]] = []
        package_bytes = 0
        for relative in sorted(normalized):
            identity = file_identity(physical[relative], relative_to=directory)
            if identity["sha256"] != normalized[relative] or identity["size_bytes"] > MAX_VENDOR_FILE_BYTES:
                raise BuildError(f"vendored package file hash/size mismatch: {directory.name}/{relative}")
            package_bytes += identity["size_bytes"]
            entries.append(identity)
        total_files += len(entries)
        total_bytes += package_bytes
        if total_files > MAX_VENDOR_FILES or total_bytes > MAX_VENDOR_TOTAL_BYTES:
            raise BuildError("vendored Cargo source set exceeds its resource budget")
        tree_sha256 = hashlib.sha256(_canonical_json(entries)).hexdigest()
        packages.append({"crate": locked["name"], "version": locked["version"], "package_checksum": locked["checksum"], "file_count": len(entries), "size_bytes": package_bytes, "tree_sha256": tree_sha256})
    return packages


def make_read_only(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        try:
            metadata = path.lstat()
            if stat.S_ISDIR(metadata.st_mode):
                path.chmod(0o555)
            elif stat.S_ISREG(metadata.st_mode) and not path.is_symlink():
                path.chmod(0o444)
            else:
                raise BuildError(f"cannot seal non-regular vendored entry: {path}")
        except OSError as error:
            raise BuildError(f"cannot make vendored tree read-only: {error}") from error
    try:
        root.chmod(0o555)
    except OSError as error:
        raise BuildError(f"cannot seal vendored root: {error}") from error


def _tool_identity(path: Path, *, logical_path: str, version_argv: Sequence[str]) -> dict[str, Any]:
    identity = file_identity(path)
    environment = {**BASE_ENVIRONMENT, "PATH": f"{path.parent}:/usr/bin:/bin"}
    try:
        result = subprocess.run(version_argv, check=False, capture_output=True, env=environment, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BuildError(f"cannot query tool {logical_path}: {error}") from error
    output = (result.stdout + result.stderr).decode("utf-8", errors="strict").splitlines()
    if result.returncode != 0 or not output:
        raise BuildError(f"cannot obtain a successful version identity for {logical_path}")
    return {"logical_path": logical_path, "sha256": identity["sha256"], "size_bytes": identity["size_bytes"], "version_first_line": output[0]}


def probe_tools(toolchain: Toolchain) -> dict[str, Any]:
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
        raise BuildError("independent runner diagnostic build requires Linux x86_64")
    tools = {
        "cargo": _tool_identity(toolchain.cargo, logical_path="rust-toolchain/bin/cargo", version_argv=(str(toolchain.cargo), "--version", "--verbose")),
        "rustc": _tool_identity(toolchain.rustc, logical_path="rust-toolchain/bin/rustc", version_argv=(str(toolchain.rustc), "--version", "--verbose")),
    }
    for name, argv in {
        "gcc": ("/usr/bin/gcc", "--version"), "cxx": ("/usr/bin/c++", "--version"),
        "ar": ("/usr/bin/ar", "--version"), "ranlib": ("/usr/bin/ranlib", "--version"),
        "readelf": ("/usr/bin/readelf", "--version"), "ldd": ("/usr/bin/ldd", "--version"),
        "bubblewrap": ("/usr/bin/bwrap", "--version"), "setpriv": ("/usr/bin/setpriv", "--version"),
    }.items():
        tools[name] = _tool_identity(Path(argv[0]), logical_path=argv[0], version_argv=argv)
    return tools


class LogBudget:
    def __init__(self) -> None:
        self.total = 0

    def consume(self, amount: int, label: str) -> None:
        if amount < 0 or self.total + amount > MAX_TOTAL_LOG_BYTES:
            raise BuildError(f"{label} exceeded the aggregate {MAX_TOTAL_LOG_BYTES}-byte log limit")
        self.total += amount


class SandboxRunner:
    def __init__(self, *, output_root: Path, actual_run_root: Path, source_build_root: Path, vendor_root: Path, toolchain: Toolchain, budget: LogBudget) -> None:
        self.output_root = output_root
        self.actual_run_root = actual_run_root
        self.source_build_root = source_build_root
        self.vendor_root = vendor_root
        self.toolchain = toolchain
        self.budget = budget
        self.logs = actual_run_root / "logs"
        self.logs.mkdir(mode=0o700)
        self.records: list[dict[str, Any]] = []
        self.counter = 0

    @staticmethod
    def _kill(process: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired as error:
            raise BuildError("cannot reap a terminated runner-build command") from error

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
            return process.wait(timeout=max(0.001, deadline - time.monotonic()))
        except BuildError:
            if process is not None:
                self._kill(process)
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            if process is not None:
                self._kill(process)
            raise BuildError(f"cannot execute {label}: {error}") from error
        finally:
            selector.close()
            if process is not None:
                for handle in (process.stdout, process.stderr):
                    if handle is not None and not handle.closed:
                        handle.close()

    def _command(self, argv: Sequence[str], *, cwd: Path, environment: Mapping[str, str]) -> tuple[list[str], list[str], str]:
        sandbox_cwd = str(VIRTUAL_RUN_ROOT / cwd.relative_to(self.actual_run_root))
        command = [
            "/usr/bin/bwrap", "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/", "--tmpfs", "/tmp", "--tmpfs", "/opt",
            "--bind", str(self.actual_run_root), str(VIRTUAL_RUN_ROOT),
            "--ro-bind", str(self.source_build_root), str(VIRTUAL_NATIVE_ROOT),
            "--ro-bind", str(self.vendor_root), str(VIRTUAL_VENDOR_ROOT),
            "--ro-bind", str(self.toolchain.root), str(VIRTUAL_TOOLCHAIN_ROOT),
            "--dev", "/dev", "--proc", "/proc", "--clearenv", "--chdir", sandbox_cwd,
        ]
        for key, value in sorted(environment.items()):
            command.extend(("--setenv", key, value))
        sandbox_argv = list(argv)
        command.extend(("--", "/usr/bin/setpriv", "--no-new-privs", "--", *sandbox_argv))
        return command, sandbox_argv, sandbox_cwd

    def run(self, label: str, argv: Sequence[str], *, cwd: Path, environment: Mapping[str, str]) -> str:
        self.counter += 1
        prefix = f"{self.counter:02d}-{label}"
        stdout_path = self.logs / f"{prefix}.stdout.log"
        stderr_path = self.logs / f"{prefix}.stderr.log"
        command, sandbox_argv, sandbox_cwd = self._command(argv, cwd=cwd, environment=environment)
        try:
            with stdout_path.open("xb", buffering=0) as stdout, stderr_path.open("xb", buffering=0) as stderr:
                code = self._execute(label, command, stdout, stderr)
                os.fsync(stdout.fileno())
                os.fsync(stderr.fileno())
        except OSError as error:
            raise BuildError(f"cannot persist command logs for {label}: {error}") from error
        record = {"label": label, "argv": sandbox_argv, "cwd": sandbox_cwd, "environment": dict(sorted(environment.items())), "network_namespace": "bubblewrap-unshare-net", "no_new_privs": True, "ambient_environment_cleared": True, "exit_code": code, "stdout": file_identity(stdout_path, relative_to=self.output_root), "stderr": file_identity(stderr_path, relative_to=self.output_root)}
        self.records.append(record)
        if code != 0:
            raise BuildError(f"{label} failed with exit code {code}")
        try:
            return stdout_path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as error:
            raise BuildError(f"cannot read {label} stdout as UTF-8: {error}") from error


def _vendor_source(output_root: Path, registry: Path, toolchain: Toolchain, budget: LogBudget) -> dict[str, Any]:
    source_root = output_root / "sources" / "avif-libgav1"
    vendor_root = output_root / "vendor"
    logs = output_root / "vendor-logs"
    logs.mkdir(mode=0o700)
    stdout = logs / "01-cargo-vendor.stdout.log"
    stderr = logs / "01-cargo-vendor.stderr.log"
    command = [
        "/usr/bin/bwrap", "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/", "--tmpfs", "/tmp", "--tmpfs", "/opt",
        "--bind", str(output_root), str(VIRTUAL_OUTPUT_ROOT), "--dir", "/opt/bgd-cargo-home",
        "--ro-bind", str(registry), str(VIRTUAL_REGISTRY_ROOT), "--ro-bind", str(toolchain.root), str(VIRTUAL_TOOLCHAIN_ROOT),
        "--dev", "/dev", "--proc", "/proc", "--clearenv", "--chdir", str(VIRTUAL_OUTPUT_ROOT / "sources/avif-libgav1"),
    ]
    environment = {**BASE_ENVIRONMENT, "PATH": f"{VIRTUAL_TOOLCHAIN_ROOT}/bin:/usr/bin:/bin", "CARGO_HOME": "/opt/bgd-cargo-home", "CARGO_NET_OFFLINE": "true"}
    for key, value in sorted(environment.items()):
        command.extend(("--setenv", key, value))
    argv = [str(VIRTUAL_TOOLCHAIN_ROOT / "bin/cargo"), "vendor", "--locked", "--offline", "--versioned-dirs", "--manifest-path", str(VIRTUAL_OUTPUT_ROOT / "sources/avif-libgav1/Cargo.toml"), str(VIRTUAL_OUTPUT_ROOT / "vendor")]
    command.extend(("--", "/usr/bin/setpriv", "--no-new-privs", "--", *argv))
    helper = SandboxRunner(output_root=output_root, actual_run_root=output_root, source_build_root=output_root, vendor_root=output_root, toolchain=toolchain, budget=budget)
    # The generic runner's mount layout is intentionally not reused: vendoring is
    # the sole command permitted to see the read-only registry input.
    try:
        with stdout.open("xb", buffering=0) as out, stderr.open("xb", buffering=0) as err:
            code = helper._execute("cargo-vendor", command, out, err)
            os.fsync(out.fileno())
            os.fsync(err.fileno())
    except OSError as error:
        raise BuildError(f"cannot persist cargo-vendor logs: {error}") from error
    record = {
        "label": "cargo-vendor",
        "argv": argv,
        "cwd": str(VIRTUAL_OUTPUT_ROOT / "sources/avif-libgav1"),
        "environment": dict(sorted(environment.items())),
        "network_namespace": "bubblewrap-unshare-net",
        "no_new_privs": True,
        "ambient_environment_cleared": True,
        "exit_code": code,
        "stdout": file_identity(stdout, relative_to=output_root),
        "stderr": file_identity(stderr, relative_to=output_root),
    }
    if code != 0:
        raise BuildError(f"cargo-vendor failed with exit code {code}")
    packages = validate_vendor_tree(vendor_root, source_root / "Cargo.lock")
    make_read_only(vendor_root)
    return {"command": record, "packages": packages}


def _copy_runner_source(snapshot_root: Path, destination: Path) -> None:
    for relative in RUNNER_SOURCES:
        source = snapshot_root / relative
        target = destination / relative
        identity = _copy_regular_checked(source, target)
        if identity["size_bytes"] < 1:
            raise BuildError(f"snapped runner source unexpectedly empty: {relative}")
    _fsync_directory(destination)


def _native_env() -> dict[str, str]:
    return {
        **BASE_ENVIRONMENT,
        "PATH": f"{VIRTUAL_TOOLCHAIN_ROOT}/bin:/usr/bin:/bin",
        "CARGO_HOME": str(VIRTUAL_RUN_ROOT / "cargo-home"),
        "CARGO_TARGET_DIR": str(VIRTUAL_RUN_ROOT / "target"),
        "CARGO_NET_OFFLINE": "true",
        "BG_DESTROYER_AVIF_LIBGAV1_NATIVE": "qualification-only",
        "BG_DESTROYER_AVIF_LIBGAV1_REPORT": str(VIRTUAL_NATIVE_ROOT / "evidence" / SOURCE_REPORT_NAME),
        "BG_DESTROYER_AVIF_LIBGAV1_STATIC": str(VIRTUAL_NATIVE_ROOT / "clean-1/artifacts/libgav1-static/libgav1.a"),
        "BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR": str(VIRTUAL_NATIVE_ROOT / "clean-1/artifacts/libgav1-public-headers"),
        "BG_DESTROYER_AVIF_LIBGAV1_CC": "/usr/bin/gcc",
        "BG_DESTROYER_AVIF_LIBGAV1_AR": "/usr/bin/ar",
        "BG_DESTROYER_AVIF_LIBGAV1_RANLIB": "/usr/bin/ranlib",
    }


def _write_vendor_config(cargo_home: Path) -> None:
    cargo_home.mkdir(mode=0o700)
    config = (
        "[net]\n"
        "offline = true\n\n"
        "[source.crates-io]\n"
        "replace-with = \"bgd-vendored-sources\"\n\n"
        "[source.bgd-vendored-sources]\n"
        f"directory = \"{VIRTUAL_VENDOR_ROOT}\"\n"
    ).encode("utf-8")
    path = cargo_home / "config.toml"
    try:
        with path.open("xb", buffering=0) as handle:
            if handle.write(config) != len(config):
                raise BuildError("short Cargo config write")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as error:
        raise BuildError(f"cannot write Cargo vendor configuration: {error}") from error


def _copy_read_only(source: Path, destination: Path) -> dict[str, Any]:
    identity = _copy_regular_checked(source, destination)
    destination.chmod(0o444)
    return identity


def _dynamic_inventory(readelf: str, ldd: str) -> dict[str, Any]:
    if "(RPATH)" in readelf or "(RUNPATH)" in readelf:
        raise BuildError("independent runner has RPATH/RUNPATH")
    needed = sorted(set(re.findall(r"Shared library: \[([^\]]+)\]", readelf)))
    if not needed:
        raise BuildError("independent runner has no readable dynamic dependency inventory")
    observed = "\n".join((readelf, ldd)).lower()
    forbidden = [token for token in FORBIDDEN_DYNAMIC_TOKENS if token in observed]
    if forbidden:
        raise BuildError(f"independent runner dynamically exposes forbidden codec dependencies: {forbidden}")
    return {"rpath_or_runpath": False, "needed": needed, "forbidden_dynamic_codec_tokens": []}


def _build_clean_run(output_root: Path, number: int, source_build_root: Path, vendor_root: Path, toolchain: Toolchain, budget: LogBudget) -> dict[str, Any]:
    run_root = output_root / f"clean-{number}"
    run_root.mkdir(mode=0o700)
    source = run_root / "source"
    _copy_runner_source(output_root / "sources" / "avif-libgav1", source)
    _write_vendor_config(run_root / "cargo-home")
    (run_root / "target").mkdir(mode=0o700)
    native_before = validate_source_build_root(str(source_build_root), output_root=output_root)
    runner = SandboxRunner(output_root=output_root, actual_run_root=run_root, source_build_root=source_build_root, vendor_root=vendor_root, toolchain=toolchain, budget=budget)
    environment = _native_env()
    cargo = str(VIRTUAL_TOOLCHAIN_ROOT / "bin/cargo")
    manifest = str(VIRTUAL_RUN_ROOT / "source/Cargo.toml")
    runner.run("cargo-test-release", (cargo, "test", "--locked", "--offline", "--release", "--features", "native-probe", "--manifest-path", manifest), cwd=run_root, environment=environment)
    runner.run("cargo-build-independent-release", (cargo, "build", "--locked", "--offline", "--release", "--features", "native-probe", "--bin", "bg-avif-libgav1-independent", "--manifest-path", manifest), cwd=run_root, environment=environment)
    built = run_root / "target/release/bg-avif-libgav1-independent"
    artifact = run_root / "artifacts/bg-avif-libgav1-independent"
    artifact_identity = _copy_read_only(built, artifact)
    artifact_virtual = str(VIRTUAL_RUN_ROOT / "artifacts/bg-avif-libgav1-independent")
    readelf = runner.run("readelf-dynamic", ("/usr/bin/readelf", "-d", artifact_virtual), cwd=run_root, environment=environment)
    ldd = runner.run("ldd", ("/usr/bin/ldd", artifact_virtual), cwd=run_root, environment=environment)
    inventory = _dynamic_inventory(readelf, ldd)
    if file_identity(artifact) != artifact_identity:
        raise BuildError("independent runner changed while being inventoried")
    native_after = validate_source_build_root(str(source_build_root), output_root=output_root)
    if native_after != native_before:
        raise BuildError("sealed libgav1 native inputs changed during runner build")
    return {"run_id": f"clean-{number}", "fresh_source_copy": True, "commands": runner.records, "runner": {"path": f"clean-{number}/artifacts/bg-avif-libgav1-independent", "sha256": artifact_identity["sha256"], "size_bytes": artifact_identity["size_bytes"]}, "dynamic_inventory": inventory, "native_input_before": native_before, "native_input_after": native_after}


def _cross_run_identity(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if len(runs) != 2:
        raise BuildError("independent runner build requires exactly two clean runs")
    first, second = runs[0]["runner"], runs[1]["runner"]
    if {key: first[key] for key in ("sha256", "size_bytes")} != {key: second[key] for key in ("sha256", "size_bytes")}:
        raise BuildError("two clean independent runner binaries did not reproduce")
    if runs[0]["dynamic_inventory"] != runs[1]["dynamic_inventory"]:
        raise BuildError("two clean independent runner dynamic inventories differ")
    return {"two_clean_runs": True, "runner_byte_identical": True, "dynamic_inventory_identical": True, "path_independent_reproducibility": False, "path_normalization": {"virtual_run_root": str(VIRTUAL_RUN_ROOT), "claim": "same-host-path-normalized-two-clean-build-determinism"}}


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
        _fsync_directory(directory)
    except OSError as error:
        raise BuildError(f"cannot persist content-addressed report: {error}") from error
    return file_identity(final, relative_to=relative_to)


def producer_identity() -> dict[str, Any]:
    return {"driver": file_identity(SCRIPT_PATH, relative_to=REPOSITORY_ROOT), "contract": file_identity(REPOSITORY_ROOT / "docs/codec-qualification/libgav1-independent-runner-build-contract.md", relative_to=REPOSITORY_ROOT)}


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-build-root", required=True)
    parser.add_argument("--cargo-registry", required=True)
    parser.add_argument("--rust-toolchain", required=True)
    parser.add_argument("--output-root", required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    output_root: Path | None = None
    try:
        source_build = validate_source_build_root(arguments.source_build_root)
        toolchain = validate_toolchain(arguments.rust_toolchain)
        registry = validate_registry(arguments.cargo_registry)
        output_root = prepare_output_root(arguments.output_root)
        if any(_inside(output_root, path) or _inside(path, output_root) for path in (Path(arguments.source_build_root), Path(arguments.cargo_registry), Path(arguments.rust_toolchain))):
            raise BuildError("output root must not overlap an external input")
        source_build = validate_source_build_root(arguments.source_build_root, output_root=output_root)
        toolchain = validate_toolchain(arguments.rust_toolchain, output_root=output_root)
        registry = validate_registry(arguments.cargo_registry, output_root=output_root)
        tools = probe_tools(toolchain)
        producer = producer_identity()
        sources = snapshot_runner_sources(output_root)
        budget = LogBudget()
        vendoring = _vendor_source(output_root, registry, toolchain, budget)
        runs = [_build_clean_run(output_root, number, Path(arguments.source_build_root), output_root / "vendor", toolchain, budget) for number in (1, 2)]
        report = {"schema_version": REPORT_SCHEMA_VERSION, "report_id": REPORT_ID, "qualification_only": True, "promotion_eligible": False, "target": TARGET, "profile": "release", "producer": producer, "runner_source_files": sources, "source_build": source_build, "vendoring": vendoring, "toolchain": tools, "sandbox": {"network_access": "forbidden-by-bubblewrap-unshare-net", "no_new_privs": True, "ambient_environment_cleared": True, "host_root_read_only_visible": True, "virtual_output_root": str(VIRTUAL_OUTPUT_ROOT), "virtual_run_root": str(VIRTUAL_RUN_ROOT), "virtual_native_root": str(VIRTUAL_NATIVE_ROOT), "virtual_vendor_root": str(VIRTUAL_VENDOR_ROOT), "virtual_toolchain_root": str(VIRTUAL_TOOLCHAIN_ROOT)}, "recipe": {"cargo_vendor": ["cargo", "vendor", "--locked", "--offline", "--versioned-dirs"], "cargo_test": ["cargo", "test", "--locked", "--offline", "--release", "--features", "native-probe"], "cargo_build": ["cargo", "build", "--locked", "--offline", "--release", "--features", "native-probe", "--bin", "bg-avif-libgav1-independent"], "source_date_epoch": 0}, "runs": runs, "command_log_budget_bytes": MAX_TOTAL_LOG_BYTES, "command_log_bytes": budget.total, "reproducibility": _cross_run_identity(runs), "claims": {"same_host_linux_x64_diagnostic_only": True, "locked_vendored_rust_sources_rehashed": True, "sealed_libgav1_source_build_rechecked": True, "transitive_toolchain_closed": False, "isolated_host_filesystem_proven": False, "fixture_or_receipt_exists": False, "release_or_promotion_claim": False}}
        binding = write_content_addressed(output_root / "evidence", "libgav1-independent-runner-build-report", report, relative_to=output_root)
    except BuildError as error:
        if output_root is not None:
            failure = {"schema_version": 1, "report_type": "qualification-libgav1-independent-runner-build-failure", "qualification_only": True, "promotion_eligible": False, "error": str(error)}
            try:
                binding = write_content_addressed(output_root / "evidence", "libgav1-independent-runner-build-failure", failure, relative_to=output_root)
                print(f"independent runner build failed closed; evidence: {output_root / binding['path']}: {error}", file=sys.stderr)
            except BuildError:
                print(f"independent runner build rejected: {error}", file=sys.stderr)
        else:
            print(f"independent runner build rejected: {error}", file=sys.stderr)
        return 1
    print(f"independent runner two-clean diagnostic build succeeded; report: {output_root / binding['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
