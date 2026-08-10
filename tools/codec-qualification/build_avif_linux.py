#!/usr/bin/env python3
"""Build the pinned qualification-only AVIF native stack twice, fully offline."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping, Sequence

import validate_registry
import verified_files


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
REGISTRY_PATH = REPOSITORY_ROOT / "codecs" / "candidates.json"
WRAPPER_ROOT = SCRIPT_PATH.parent / "avif-native-linux"
REGISTRY_VALIDATOR_PATH = SCRIPT_PATH.parent / "validate_registry.py"
VERIFIED_FILES_PATH = SCRIPT_PATH.parent / "verified_files.py"
CANDIDATE_ID = "avif-libavif-1.4.2-dav1d-1.5.3-libaom-3.14.1"
TARGET = "x86_64-unknown-linux-gnu"
SOURCE_BUILD_REPORT_ID = "bgd-avif-source-build-linux-x64-v4"
SOURCE_BUILD_REPORT_SCHEMA_VERSION = 4
NATIVE_INVENTORY_ID = "bgd-avif-native-linux-x64-v3"
NATIVE_INVENTORY_SCHEMA_VERSION = 3
SANDBOX_BUILD_ROOT = Path("/tmp/bg-avif-source-id.k9Dxsy")
MAX_ARCHIVE_MEMBERS = 100_000
MAX_EXTRACTED_BYTES = 2_000_000_000
MAX_COMMAND_LOG_BYTES = 8 * 1024 * 1024
MAX_TOTAL_COMMAND_LOG_BYTES = 16 * 1024 * 1024
LOG_READ_CHUNK_BYTES = 64 * 1024


class BuildError(RuntimeError):
    """Raised when the qualification build must fail closed."""


@dataclass(frozen=True)
class ArchiveSpec:
    component_id: str
    version: str
    sha256: str
    size_bytes: int
    top_level: str


ARCHIVE_SPECS = {
    "libavif": ArchiveSpec(
        component_id="libavif",
        version="1.4.2",
        sha256="5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf",
        size_bytes=14_677_263,
        top_level="libavif-c5240fc79fe5c2407e10afd35f5505ef6333ea49",
    ),
    "dav1d": ArchiveSpec(
        component_id="dav1d",
        version="1.5.3",
        sha256="732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011",
        size_bytes=1_022_836,
        top_level="dav1d-1.5.3",
    ),
    "libaom": ArchiveSpec(
        component_id="libaom",
        version="3.14.1",
        sha256="44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5",
        size_bytes=6_368_868,
        top_level="libaom-3.14.1",
    ),
}


EXPECTED_ARTIFACTS = {
    "dav1d-static": {
        "sha256": "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5",
        "size_bytes": 2_036_884,
    },
    "libaom-encode-static": {
        "sha256": "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4",
        "size_bytes": 7_372_012,
    },
    "libavif-decoder-backend-only-diagnostic": {
        "sha256": "72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0",
        "size_bytes": 447_034,
    },
    "libavif-combined-candidate-stack": {
        "sha256": "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7",
        "size_bytes": 468_228,
    },
}

RUNTIME_PROBE_ARTIFACT_ID = "combined-runtime-probe"
RUNTIME_PROBE_ROUNDTRIP_CONTRACT = (
    "fixed-in-memory-rgba8-2x2-aom-encode-dav1d-decode-v1"
)


TOOL_SPECS: dict[str, tuple[tuple[str, ...], str]] = {
    "bubblewrap": (("/usr/bin/bwrap", "--version"), "bubblewrap 0.11.2"),
    "cmake": (("/usr/bin/cmake", "--version"), "cmake version 4.4.2"),
    "meson": (("/usr/bin/meson", "--version"), "1.11.2"),
    "ninja": (("/usr/bin/ninja", "--version"), "1.13.2"),
    "nasm": (
        ("/usr/bin/nasm", "-v"),
        "NASM version 3.02 compiled on Jun 30 2026",
    ),
    "pkg-config": (("/usr/bin/pkg-config", "--version"), "3.0.5"),
    "cc": (("/usr/bin/cc", "--version"), "cc (GCC) 16.1.1 20260728"),
    "c++": (("/usr/bin/c++", "--version"), "c++ (GCC) 16.1.1 20260728"),
    "ar": (("/usr/bin/ar", "--version"), "GNU ar (GNU Binutils) 2.47"),
    "ranlib": (
        ("/usr/bin/ranlib", "--version"),
        "GNU ranlib (GNU Binutils) 2.47",
    ),
    "ld": (("/usr/bin/ld", "--version"), "GNU ld (GNU Binutils) 2.47"),
    "nm": (("/usr/bin/nm", "--version"), "GNU nm (GNU Binutils) 2.47"),
    "readelf": (
        ("/usr/bin/readelf", "--version"),
        "GNU readelf (GNU Binutils) 2.47",
    ),
    "gcc-ar": (
        ("/usr/bin/gcc-ar", "--version"),
        "GNU ar (GNU Binutils) 2.47",
    ),
    "gcc-ranlib": (
        ("/usr/bin/gcc-ranlib", "--version"),
        "GNU ranlib (GNU Binutils) 2.47",
    ),
    "perl": (("/usr/bin/perl", "-e", "print qq{$^V\\n}"), "v5.42.2"),
}
TOOL_REALPATHS = {
    "bubblewrap": "/usr/bin/bwrap",
    "cmake": "/usr/bin/cmake",
    "meson": "/usr/bin/meson",
    "ninja": "/usr/bin/ninja",
    "nasm": "/usr/bin/nasm",
    "pkg-config": "/usr/bin/pkgconf",
    "cc": "/usr/bin/gcc",
    "c++": "/usr/bin/c++",
    "ar": "/usr/bin/ar",
    "ranlib": "/usr/bin/ranlib",
    "ld": "/usr/bin/ld",
    "nm": "/usr/bin/nm",
    "readelf": "/usr/bin/readelf",
    "gcc-ar": "/usr/bin/gcc-ar",
    "gcc-ranlib": "/usr/bin/gcc-ranlib",
    "perl": "/usr/bin/perl",
}
EXPECTED_PYTHON = "3.14.6"
REQUIRED_BUILD_OPTIONS_CONTRACT = "bgd-codec-component-required-build-options-v1"
EFFECTIVE_BUILD_OPTIONS_CONTRACT = "bgd-codec-complete-effective-build-options-v1"


PATH_NORMALIZATION_EVIDENCE = {
    "virtual_build_root": str(SANDBOX_BUILD_ROOT),
    "path_independent_reproducibility": False,
    "claim": "same-host-path-normalized-two-clean-build-determinism",
    "reason": (
        "NASM records source paths in selected ELF objects. Every clean host tree is "
        "therefore mounted at the original diagnostic path inside Bubblewrap."
    ),
    "unmapped_path_failure": {
        "failure_report_sha256": (
            "a4899cfa6d5aac717c58e2f0c166865acc41e75bebf064cb42a5290e9b4a7310"
        ),
        "failure_report_size_bytes": 475_365,
        "failure_report_repository_relative_path": None,
        "preserved_external_to_repository": True,
        "dav1d_observed_sha256": (
            "687a199ca1a4feae87ced33f99d1d09d8f160dc28ad4b908a9ae013da6833172"
        ),
        "dav1d_observed_size_bytes": 2_036_916,
        "dav1d_recorded_size_bytes": 2_036_884,
        "changed_members": {
            "cdef_avx512.obj": "+16 bytes",
            "looprestoration_avx2.obj": "+16 bytes",
        },
        "libaom_post_failure_observation": {
            "sha256": (
                "0ba748ff10c6c64abacf0c246d76b1b07f9f023b34a4b737a2350011f58b73b0"
            ),
            "size_bytes": 7_372_188,
            "recorded_size_bytes": 7_372_012,
            "cause": "eleven path-bearing NASM objects grew by 16 bytes each",
        },
    },
}


DAV1D_OPTIONS = (
    "--backend=ninja",
    "--buildtype=release",
    "--default-library=static",
    "--libdir=lib",
    "--wrap-mode=nodownload",
    "-Dbitdepths=8",
    "-Denable_asm=true",
    "-Denable_tools=false",
    "-Denable_examples=false",
    "-Denable_tests=false",
    "-Denable_seek_stress=false",
    "-Denable_docs=false",
    "-Dlogging=true",
    "-Dtestdata_tests=false",
    "-Dfuzzing_engine=none",
    "-Dxxhash_muxer=disabled",
    "-Dtrim_dsp=true",
    "-Dmacos_kperf=false",
    "-Db_lto=false",
    "-Db_ndebug=true",
    "-Db_staticpic=true",
)


AOM_OPTIONS = (
    "-DAOM_TARGET_CPU=x86_64",
    "-DCONFIG_AV1_DECODER=0",
    "-DCONFIG_AV1_ENCODER=1",
    "-DCONFIG_LIBYUV=0",
    "-DCONFIG_AV1_HIGHBITDEPTH=0",
    "-DCONFIG_MULTITHREAD=1",
    "-DCONFIG_PIC=1",
    "-DCONFIG_REALTIME_ONLY=0",
    "-DCONFIG_RUNTIME_CPU_DETECT=1",
    "-DCONFIG_WEBM_IO=0",
    "-DCONFIG_TUNE_BUTTERAUGLI=0",
    "-DCONFIG_TUNE_VMAF=0",
    "-DCONFIG_HIGHWAY=0",
    "-DENABLE_CCACHE=0",
    "-DENABLE_DISTCC=0",
    "-DENABLE_DOCS=0",
    "-DENABLE_EXAMPLES=0",
    "-DENABLE_GOMA=0",
    "-DENABLE_NASM=1",
    "-DENABLE_TESTDATA=0",
    "-DENABLE_TESTS=0",
    "-DENABLE_TOOLS=0",
    "-DENABLE_WERROR=1",
)


LIBAVIF_COMMON_OPTIONS = (
    "-DBUILD_SHARED_LIBS=OFF",
    "-DAVIF_CODEC_AVM=OFF",
    "-DAVIF_CODEC_LIBGAV1=OFF",
    "-DAVIF_CODEC_RAV1E=OFF",
    "-DAVIF_CODEC_SVT=OFF",
    "-DAVIF_ZLIBPNG=OFF",
    "-DAVIF_JPEG=OFF",
    "-DAVIF_LIBYUV=OFF",
    "-DAVIF_LIBSHARPYUV=OFF",
    "-DAVIF_LIBXML2=OFF",
    "-DAVIF_GTEST=OFF",
    "-DAVIF_FUZZTEST=OFF",
    "-DAVIF_BUILD_APPS=OFF",
    "-DAVIF_BUILD_TESTS=OFF",
    "-DAVIF_BUILD_EXAMPLES=OFF",
    "-DAVIF_BUILD_GDK_PIXBUF=OFF",
    "-DAVIF_BUILD_MAN_PAGES=OFF",
    "-DAVIF_ENABLE_COMPLIANCE_WARDEN=OFF",
    "-DAVIF_ENABLE_COVERAGE=OFF",
    "-DAVIF_ENABLE_EXPERIMENTAL_EXTENDED_PIXI=OFF",
    "-DAVIF_ENABLE_EXPERIMENTAL_MINI=OFF",
    "-DAVIF_ENABLE_GOLDEN_TESTS=OFF",
    "-DAVIF_ENABLE_WERROR=ON",
    "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",
    "-DFETCHCONTENT_UPDATES_DISCONNECTED=ON",
)


MINIMUM_CANDIDATE_REQUIRED_BUILD_OPTIONS = {
    "dav1d": {
        "--default-library=static",
        "--wrap-mode=nodownload",
        "-Db_staticpic=true",
        "-Dbitdepths=8",
        "-Denable_docs=false",
        "-Denable_examples=false",
        "-Denable_tests=false",
        "-Denable_tools=false",
    },
    "libaom": {
        "-DBUILD_SHARED_LIBS=OFF",
        "-DCONFIG_AV1_DECODER=0",
        "-DCONFIG_AV1_ENCODER=1",
        "-DCONFIG_AV1_HIGHBITDEPTH=0",
        "-DCONFIG_LIBYUV=0",
        "-DCONFIG_MULTITHREAD=1",
        "-DCONFIG_PIC=1",
        "-DCONFIG_RUNTIME_CPU_DETECT=1",
        "-DCONFIG_WEBM_IO=0",
        "-DENABLE_CCACHE=0",
        "-DENABLE_DISTCC=0",
        "-DENABLE_DOCS=0",
        "-DENABLE_EXAMPLES=0",
        "-DENABLE_GOMA=0",
        "-DENABLE_TESTDATA=0",
        "-DENABLE_TESTS=0",
        "-DENABLE_TOOLS=0",
    },
    "libavif": {
        "-DAVIF_BUILD_APPS=OFF",
        "-DAVIF_BUILD_EXAMPLES=OFF",
        "-DAVIF_BUILD_TESTS=OFF",
        "-DAVIF_CODEC_AOM=SYSTEM",
        "-DAVIF_CODEC_AOM_DECODE=OFF",
        "-DAVIF_CODEC_AOM_ENCODE=ON",
        "-DAVIF_CODEC_AVM=OFF",
        "-DAVIF_CODEC_DAV1D=SYSTEM",
        "-DAVIF_CODEC_LIBGAV1=OFF",
        "-DAVIF_CODEC_RAV1E=OFF",
        "-DAVIF_CODEC_SVT=OFF",
        "-DAVIF_GTEST=OFF",
        "-DAVIF_JPEG=OFF",
        "-DAVIF_LIBSHARPYUV=OFF",
        "-DAVIF_LIBXML2=OFF",
        "-DAVIF_LIBYUV=OFF",
        "-DAVIF_ZLIBPNG=OFF",
        "-DBUILD_SHARED_LIBS=OFF",
        "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",
        "-DFETCHCONTENT_UPDATES_DISCONNECTED=ON",
    },
}


LINUX_EFFECTIVE_BUILD_OPTIONS = {
    "dav1d": [*DAV1D_OPTIONS],
    "libaom": [
        "-DBUILD_SHARED_LIBS=OFF",
        "-DCMAKE_BUILD_TYPE=Release",
        "-G=Ninja",
        *AOM_OPTIONS,
    ],
    "libavif-combined": [
        "-DCMAKE_BUILD_TYPE=Release",
        "-G=Ninja",
        "-DAVIF_CODEC_DAV1D=SYSTEM",
        "-DAVIF_CODEC_AOM=SYSTEM",
        "-DAVIF_CODEC_AOM_DECODE=OFF",
        "-DAVIF_CODEC_AOM_ENCODE=ON",
        "-DCMAKE_DISABLE_FIND_PACKAGE_PkgConfig=ON",
        *LIBAVIF_COMMON_OPTIONS,
    ],
    "libavif-decoder-backend-only-diagnostic": [
        "-DCMAKE_BUILD_TYPE=Release",
        "-G=Ninja",
        "-DAVIF_CODEC_DAV1D=SYSTEM",
        "-DAVIF_CODEC_AOM=OFF",
        "-DAVIF_CODEC_AOM_DECODE=OFF",
        "-DAVIF_CODEC_AOM_ENCODE=OFF",
        *LIBAVIF_COMMON_OPTIONS,
    ],
}


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _canonical_absolute(raw: str, *, label: str, must_exist: bool) -> Path:
    if not raw or "\x00" in raw:
        raise BuildError(f"{label} must be a nonempty path without NUL")
    if not os.path.isabs(raw) or os.path.normpath(raw) != raw:
        raise BuildError(f"{label} must be an absolute, lexically canonical path")
    path = Path(raw)
    probe = path if must_exist or path.exists() else path.parent
    try:
        resolved = probe.resolve(strict=True)
    except OSError as error:
        raise BuildError(f"cannot resolve {label}: {error}") from error
    if resolved != probe:
        raise BuildError(f"{label} must not contain symlinked path components")
    return path


def validate_archive_path(raw: str, spec: ArchiveSpec) -> tuple[Path, dict[str, Any]]:
    path = _canonical_absolute(raw, label=f"{spec.component_id} archive", must_exist=True)
    if _inside(path, REPOSITORY_ROOT):
        raise BuildError(f"{spec.component_id} archive must remain outside the repository")
    try:
        metadata = path.lstat()
    except OSError as error:
        raise BuildError(f"cannot stat {spec.component_id} archive: {error}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise BuildError(f"{spec.component_id} archive must be a regular file")
    if metadata.st_size != spec.size_bytes:
        raise BuildError(
            f"{spec.component_id} archive size mismatch: expected {spec.size_bytes}, "
            f"got {metadata.st_size}"
        )
    digest = sha256_file(path)
    if digest != spec.sha256:
        raise BuildError(
            f"{spec.component_id} archive SHA-256 mismatch: expected {spec.sha256}, "
            f"got {digest}"
        )
    return path, {
        "component_id": spec.component_id,
        "version": spec.version,
        "sha256": digest,
        "size_bytes": metadata.st_size,
        "path_recorded": False,
    }


def prepare_output_root(raw: str) -> Path:
    path = _canonical_absolute(raw, label="output root", must_exist=False)
    if path == Path(path.anchor) or path == Path.home():
        raise BuildError("output root is too broad")
    if _inside(path, REPOSITORY_ROOT):
        raise BuildError("output root must remain outside the repository")
    if path.exists():
        try:
            metadata = path.lstat()
        except OSError as error:
            raise BuildError(f"cannot stat output root: {error}") from error
        if not stat.S_ISDIR(metadata.st_mode):
            raise BuildError("output root must be a directory")
        try:
            if next(path.iterdir(), None) is not None:
                raise BuildError("output root must be empty")
        except OSError as error:
            raise BuildError(f"cannot inspect output root: {error}") from error
    else:
        try:
            path.mkdir(mode=0o700)
        except OSError as error:
            raise BuildError(f"cannot create output root: {error}") from error
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_registry_snapshot(path: Path) -> tuple[bytes, dict[str, Any]]:
    """Read once, then derive both validation input and identity from those bytes."""

    flags = os.O_RDONLY | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise BuildError(f"cannot open codec registry without following: {error}") from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise BuildError("codec registry must be a regular file")
        if before.st_size > validate_registry.MAX_REGISTRY_BYTES:
            raise BuildError("codec registry exceeds its byte limit")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                raise BuildError("codec registry changed or truncated while reading")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise BuildError("codec registry grew while reading")
        after = os.fstat(descriptor)
    except OSError as error:
        raise BuildError(f"cannot read codec registry snapshot: {error}") from error
    finally:
        os.close(descriptor)
    stable_identity = (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    )
    if stable_identity != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise BuildError("codec registry changed while reading")
    data = b"".join(chunks)
    try:
        label = path.relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        label = path.name
    return data, {
        "path": label,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "parsed_and_hashed_from_identical_bytes": True,
    }


def _verified_file_bytes(path: Path, spec: ArchiveSpec) -> bytes:
    flags = os.O_RDONLY | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise BuildError(
            f"cannot open {spec.component_id} archive without following: {error}"
        ) from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise BuildError(f"{spec.component_id} archive must be a regular file")
        if before.st_size != spec.size_bytes:
            raise BuildError(
                f"{spec.component_id} archive size mismatch: expected {spec.size_bytes}, "
                f"got {before.st_size}"
            )
        chunks = []
        digest = hashlib.sha256()
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
            digest.update(chunk)
        after = os.fstat(descriptor)
        stable_fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, field) != getattr(after, field) for field in stable_fields):
            raise BuildError(f"{spec.component_id} archive changed while it was read")
        observed_digest = digest.hexdigest()
        if observed_digest != spec.sha256:
            raise BuildError(
                f"{spec.component_id} archive SHA-256 mismatch: expected {spec.sha256}, "
                f"got {observed_digest}"
            )
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def snapshot_verified_archive(
    source: Path, output_root: Path, spec: ArchiveSpec
) -> tuple[Path, dict[str, Any]]:
    data = _verified_file_bytes(source, spec)
    snapshot_root = output_root / "inputs"
    snapshot_root.mkdir(mode=0o700, exist_ok=True)
    snapshot = snapshot_root / f"{spec.component_id}.{spec.sha256}.source-archive"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(snapshot, flags, 0o400)
    except OSError as error:
        raise BuildError(f"cannot create {spec.component_id} archive snapshot: {error}") from error
    try:
        view = memoryview(data)
        written = 0
        while written < len(view):
            count = os.write(descriptor, view[written:])
            if count <= 0:
                raise BuildError(f"short write while snapshotting {spec.component_id}")
            written += count
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory_descriptor = os.open(snapshot_root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_descriptor)
    finally:
        os.close(directory_descriptor)
    snapshot_data = _verified_file_bytes(snapshot, spec)
    if snapshot_data != data:
        raise BuildError(f"{spec.component_id} snapshot bytes changed after persistence")
    identity = file_identity(snapshot, relative_to=output_root)
    identity.update(
        {
            "component_id": spec.component_id,
            "version": spec.version,
            "source_path_recorded": False,
            "fsynced_no_follow_snapshot": True,
            "snapshot_used_for_every_extraction": True,
        }
    )
    return snapshot, identity


def file_identity(path: Path, *, relative_to: Path | None = None) -> dict[str, Any]:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
        raise BuildError(f"evidence artifact is not a regular non-symlink file: {path}")
    label = path.name if relative_to is None else path.relative_to(relative_to).as_posix()
    return {
        "path": label,
        "sha256": sha256_file(path),
        "size_bytes": metadata.st_size,
    }


def producer_identity() -> dict[str, dict[str, Any]]:
    """Bind every repository file whose code or wrapper affects this report."""

    loaded_paths = {
        "registry_validator": Path(validate_registry.__file__).resolve(strict=True),
        "verified_file_reader": Path(verified_files.__file__).resolve(strict=True),
    }
    expected_paths = {
        "registry_validator": REGISTRY_VALIDATOR_PATH.resolve(strict=True),
        "verified_file_reader": VERIFIED_FILES_PATH.resolve(strict=True),
    }
    if loaded_paths != expected_paths:
        raise BuildError(
            "qualification builder loaded codec-validation code outside the expected "
            f"repository paths: {loaded_paths}"
        )
    return {
        "driver": file_identity(SCRIPT_PATH, relative_to=REPOSITORY_ROOT),
        "registry_validator": file_identity(
            REGISTRY_VALIDATOR_PATH, relative_to=REPOSITORY_ROOT
        ),
        "verified_file_reader": file_identity(
            VERIFIED_FILES_PATH, relative_to=REPOSITORY_ROOT
        ),
        "wrapper_cmake": file_identity(
            WRAPPER_ROOT / "CMakeLists.txt", relative_to=REPOSITORY_ROOT
        ),
        "wrapper_probe": file_identity(
            WRAPPER_ROOT / "probe.c", relative_to=REPOSITORY_ROOT
        ),
    }


def validate_tool_observations(observed: Mapping[str, str]) -> None:
    expected = {name: value for name, (_, value) in TOOL_SPECS.items()}
    expected["python"] = EXPECTED_PYTHON
    missing = sorted(set(expected) - set(observed))
    extra = sorted(set(observed) - set(expected))
    if missing or extra:
        raise BuildError(f"tool identity key mismatch: missing={missing}, extra={extra}")
    mismatches = {
        name: {"expected": expected[name], "observed": observed[name]}
        for name in sorted(expected)
        if observed[name] != expected[name]
    }
    if mismatches:
        raise BuildError(f"tool version mismatch: {json.dumps(mismatches, sort_keys=True)}")


def probe_tool_versions(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, str]:
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise BuildError("this qualification recipe supports Linux x86_64 only")
    observed: dict[str, str] = {}
    for name, (argv, _) in TOOL_SPECS.items():
        executable = Path(argv[0])
        try:
            resolved_executable = executable.resolve(strict=True)
        except OSError as error:
            raise BuildError(f"cannot resolve pinned tool path {executable}: {error}") from error
        if (
            not resolved_executable.is_file()
            or str(resolved_executable) != TOOL_REALPATHS[name]
        ):
            raise BuildError(f"pinned tool path identity changed: {executable}")
        completed = run(
            list(argv),
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
            env={"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin"},
        )
        if completed.returncode != 0:
            raise BuildError(f"tool identity command failed for {name}")
        lines = completed.stdout.splitlines()
        if not lines:
            raise BuildError(f"tool identity command returned no output for {name}")
        observed[name] = lines[0]
    observed["python"] = platform.python_version()
    validate_tool_observations(observed)
    return observed


def toolchain_identity(versions: Mapping[str, str]) -> dict[str, Any]:
    executables: dict[str, Any] = {}
    for name, (argv, _) in TOOL_SPECS.items():
        executable = Path(argv[0]).resolve(strict=True)
        identity = file_identity(executable)
        identity["path"] = str(executable)
        identity["invoked_path"] = argv[0]
        identity["version"] = versions[name]
        executables[name] = identity
    python_executable = Path(sys.executable).resolve(strict=True)
    python_identity = file_identity(python_executable)
    python_identity["path"] = str(python_executable)
    python_identity["invoked_path"] = sys.executable
    python_identity["version"] = versions["python"]
    executables["python"] = python_identity
    return {
        "versions": dict(sorted(versions.items())),
        "executables": dict(sorted(executables.items())),
        "transitive_host_toolchain_fully_content_addressed": False,
        "transitive_identity_blocker": (
            "Compiler subprograms, system headers/libraries, Python modules used by "
            "Meson, libc, and the kernel are not yet a closed source-build bundle."
        ),
    }


def _validate_tar_members(members: Sequence[tarfile.TarInfo], spec: ArchiveSpec) -> None:
    if not members or len(members) > MAX_ARCHIVE_MEMBERS:
        raise BuildError(f"{spec.component_id} archive has an invalid member count")
    seen: set[str] = set()
    extracted_bytes = 0
    for member in members:
        name = member.name
        pure = PurePosixPath(name)
        parts = pure.parts
        if (
            not name
            or pure.is_absolute()
            or "\\" in name
            or any(part in ("", ".", "..") for part in parts)
            or not parts
            or parts[0] != spec.top_level
        ):
            raise BuildError(f"{spec.component_id} archive has unsafe path: {name!r}")
        normalized = pure.as_posix().rstrip("/")
        if normalized in seen:
            raise BuildError(f"{spec.component_id} archive has duplicate path: {name!r}")
        seen.add(normalized)
        if not (member.isfile() or member.isdir()):
            raise BuildError(
                f"{spec.component_id} archive has unsupported member type: {name!r}"
            )
        if member.size < 0:
            raise BuildError(f"{spec.component_id} archive has a negative member size")
        extracted_bytes += member.size
        if extracted_bytes > MAX_EXTRACTED_BYTES:
            raise BuildError(f"{spec.component_id} archive expands beyond its limit")


def extract_verified_archive(archive: Path, destination: Path, spec: ArchiveSpec) -> Path:
    destination.mkdir(mode=0o700)
    data = _verified_file_bytes(archive, spec)
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as bundle:
            members = bundle.getmembers()
            _validate_tar_members(members, spec)
            bundle.extractall(destination, members=members, filter="data")
    except (OSError, tarfile.TarError) as error:
        raise BuildError(f"cannot extract {spec.component_id} archive: {error}") from error
    root = destination / spec.top_level
    if not root.is_dir() or root.is_symlink():
        raise BuildError(f"{spec.component_id} archive did not produce its exact source root")
    return root


def _options_digest(contract: str, options: list[str]) -> str:
    payload = json.dumps(
        {"contract": contract, "value": options},
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def load_candidate_binding() -> dict[str, Any]:
    registry_bytes, registry_identity = _read_registry_snapshot(REGISTRY_PATH)
    try:
        registry = validate_registry.decode_registry(
            registry_bytes,
            evidence_root=REPOSITORY_ROOT,
        )
    except validate_registry.CodecRegistryError as error:
        raise BuildError(f"codec registry is invalid: {error}") from error
    matches = [
        candidate
        for candidate in registry["candidates"]
        if candidate["candidate_id"] == CANDIDATE_ID
    ]
    if len(matches) != 1:
        raise BuildError(f"registry must contain exactly one {CANDIDATE_ID!r} record")
    candidate = matches[0]
    components = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    if set(components) != set(ARCHIVE_SPECS):
        raise BuildError("candidate native component set no longer matches this recipe")
    for component_id, spec in ARCHIVE_SPECS.items():
        component = components[component_id]
        archive = component["source_archive"]
        if (
            component["version"] != spec.version
            or archive["sha256"] != spec.sha256
            or archive["size_bytes"] != spec.size_bytes
        ):
            raise BuildError(f"candidate source identity drifted for {component_id}")
        candidate_required = set(component["required_build_options"])
        minimum_required = MINIMUM_CANDIDATE_REQUIRED_BUILD_OPTIONS[component_id]
        missing = sorted(minimum_required - candidate_required)
        if missing:
            raise BuildError(
                f"candidate registry is missing the recipe's minimum {component_id} "
                f"required build options: {missing}"
            )
    candidate_required_options = {
        component_id: list(components[component_id]["required_build_options"])
        for component_id in sorted(components)
    }
    effective_by_component = {
        "dav1d": list(LINUX_EFFECTIVE_BUILD_OPTIONS["dav1d"]),
        "libaom": list(LINUX_EFFECTIVE_BUILD_OPTIONS["libaom"]),
        "libavif": list(LINUX_EFFECTIVE_BUILD_OPTIONS["libavif-combined"]),
    }
    all_effective_options = {
        **effective_by_component,
        "libavif-decoder-backend-only-diagnostic": list(
            LINUX_EFFECTIVE_BUILD_OPTIONS[
                "libavif-decoder-backend-only-diagnostic"
            ]
        ),
    }
    decoder_backend_only_required_covered = set(
        candidate_required_options["libavif"]
    ).issubset(all_effective_options["libavif-decoder-backend-only-diagnostic"])
    option_delta = {
        component_id: sorted(
            set(effective_by_component[component_id])
            - set(candidate_required_options[component_id])
        )
        for component_id in sorted(effective_by_component)
    }
    missing_from_effective = {
        component_id: sorted(
            set(candidate_required_options[component_id])
            - set(effective_by_component[component_id])
        )
        for component_id in sorted(effective_by_component)
    }
    uncovered = {
        component_id: options
        for component_id, options in missing_from_effective.items()
        if options
    }
    if uncovered:
        raise BuildError(
            "Linux x64 effective build options do not cover the candidate-required "
            f"minimum: {json.dumps(uncovered, sort_keys=True)}"
        )
    required_hashes = {
        component_id: _options_digest(
            REQUIRED_BUILD_OPTIONS_CONTRACT,
            candidate_required_options[component_id],
        )
        for component_id in sorted(candidate_required_options)
    }
    effective_hashes = {
        component_id: _options_digest(
            EFFECTIVE_BUILD_OPTIONS_CONTRACT,
            all_effective_options[component_id],
        )
        for component_id in sorted(all_effective_options)
    }
    return {
        "candidate_id": CANDIDATE_ID,
        "candidate_record_sha256": candidate["record_sha256"],
        "candidate_execution_contract_scope": "combined-libavif-dav1d-libaom-only",
        "registry": registry_identity,
        "candidate_required_build_options_contract": REQUIRED_BUILD_OPTIONS_CONTRACT,
        "candidate_required_build_options": candidate_required_options,
        "candidate_required_build_options_sha256": required_hashes,
        "linux_x64_complete_effective_build_options_contract": (
            EFFECTIVE_BUILD_OPTIONS_CONTRACT
        ),
        "linux_x64_complete_effective_build_options": all_effective_options,
        "linux_x64_complete_effective_build_options_sha256": effective_hashes,
        "linux_x64_effective_option_delta_from_candidate_requirements": option_delta,
        "linux_x64_combined_candidate_required_build_options_covered": True,
        "linux_x64_decoder_backend_only_candidate_required_build_options_covered": (
            decoder_backend_only_required_covered
        ),
        "build_option_promotion_blocker": (
            "The candidate carries only a cross-target required minimum. This report "
            "binds the complete Linux x64 effective option lists and deltas, but the "
            "registry promotion interlock remains closed until the source-build "
            "payload bridge validates this report and equivalent target-native "
            "evidence for the other release targets."
        ),
    }


def _canonical_json(payload: Any) -> bytes:
    return (
        json.dumps(
            payload,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def write_content_addressed(directory: Path, stem: str, payload: Any) -> dict[str, Any]:
    data = _canonical_json(payload)
    digest = hashlib.sha256(data).hexdigest()
    final_path = directory / f"{stem}.{digest}.json"
    temporary = directory / f".{stem}.{digest}.tmp"
    directory.mkdir(parents=True, exist_ok=True)
    with temporary.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, final_path)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return file_identity(final_path, relative_to=directory.parent)


def _normalize_text(value: str, substitutions: Sequence[tuple[str, str]]) -> str:
    normalized = value
    for actual, replacement in substitutions:
        normalized = normalized.replace(actual, replacement)
    return normalized


class _CommandLogBudget:
    def __init__(self, maximum: int = MAX_TOTAL_COMMAND_LOG_BYTES) -> None:
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum <= 0:
            raise BuildError("command-log budget must be a positive integer")
        self.maximum = maximum
        self.total = 0

    @property
    def remaining(self) -> int:
        return self.maximum - self.total

    def consume(self, amount: int, label: str) -> None:
        if amount < 0 or amount > self.remaining:
            raise BuildError(
                f"{label} exceeded the aggregate {self.maximum}-byte command-log budget"
            )
        self.total += amount


class OfflineRunner:
    def __init__(
        self,
        output_root: Path,
        run_root: Path,
        log_budget: _CommandLogBudget | None = None,
    ) -> None:
        self.output_root = output_root
        self.run_root = run_root
        self.logs = run_root / "logs"
        self.logs.mkdir(parents=True)
        self.records: list[dict[str, Any]] = []
        self.counter = 0
        self.log_budget = log_budget or _CommandLogBudget()
        self.substitutions = (
            (str(run_root), "<RUN_ROOT>"),
            (str(output_root), "<OUTPUT_ROOT>"),
            (str(REPOSITORY_ROOT), "<REPOSITORY_ROOT>"),
            (str(SANDBOX_BUILD_ROOT), "<SANDBOX_BUILD_ROOT>"),
        )

    def _sandbox_path(self, value: str) -> str:
        return value.replace(str(self.run_root), str(SANDBOX_BUILD_ROOT))

    def sandbox_command(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        environment: Mapping[str, str],
    ) -> tuple[list[str], list[str], str, dict[str, str]]:
        sandbox_argv = [self._sandbox_path(str(argument)) for argument in argv]
        sandbox_cwd = self._sandbox_path(str(cwd))
        sandbox_environment = {
            key: self._sandbox_path(value) for key, value in environment.items()
        }
        command = [
            "/usr/bin/bwrap",
            "--die-with-parent",
            "--unshare-net",
            "--ro-bind",
            "/",
            "/",
            "--tmpfs",
            "/tmp",
            "--dir",
            str(SANDBOX_BUILD_ROOT),
            "--bind",
            str(self.run_root),
            str(SANDBOX_BUILD_ROOT),
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--clearenv",
            "--chdir",
            sandbox_cwd,
        ]
        for key, value in sorted(sandbox_environment.items()):
            command.extend(("--setenv", key, value))
        command.extend(("--", *sandbox_argv))
        return command, sandbox_argv, sandbox_cwd, sandbox_environment

    @staticmethod
    def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if process.poll() is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired as error:
                raise BuildError(
                    "cannot reap a terminated build-command process group"
                ) from error

    def _run_bounded_process(
        self,
        label: str,
        command: Sequence[str],
        *,
        stdout_handle: Any,
        stderr_handle: Any,
        timeout_seconds: int,
        host_environment: Mapping[str, str],
    ) -> int:
        if timeout_seconds <= 0:
            raise BuildError(f"{label} timeout must be positive")
        selector = selectors.DefaultSelector()
        process: subprocess.Popen[bytes] | None = None
        streams: dict[str, tuple[Any, int]] = {
            "stdout": (stdout_handle, 0),
            "stderr": (stderr_handle, 0),
        }
        deadline = time.monotonic() + timeout_seconds
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=dict(host_environment),
                start_new_session=True,
            )
            if process.stdout is None or process.stderr is None:
                raise BuildError(f"{label} did not expose bounded output pipes")
            for name, source in (("stdout", process.stdout), ("stderr", process.stderr)):
                os.set_blocking(source.fileno(), False)
                selector.register(source, selectors.EVENT_READ, name)

            while selector.get_map():
                remaining_seconds = deadline - time.monotonic()
                if remaining_seconds <= 0:
                    raise BuildError(f"{label} exceeded {timeout_seconds} seconds")
                events = selector.select(min(remaining_seconds, 0.25))
                for key, _ in events:
                    name = key.data
                    destination, stream_total = streams[name]
                    stream_remaining = MAX_COMMAND_LOG_BYTES - stream_total
                    aggregate_remaining = self.log_budget.remaining
                    read_limit = max(
                        1,
                        min(
                            LOG_READ_CHUNK_BYTES,
                            stream_remaining + 1,
                            aggregate_remaining + 1,
                        ),
                    )
                    try:
                        chunk = os.read(key.fileobj.fileno(), read_limit)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    if len(chunk) > stream_remaining:
                        raise BuildError(
                            f"{label} {name} exceeded {MAX_COMMAND_LOG_BYTES} bytes"
                        )
                    if len(chunk) > aggregate_remaining:
                        raise BuildError(
                            f"{label} exceeded the aggregate "
                            f"{self.log_budget.maximum}-byte command-log budget"
                        )
                    written = destination.write(chunk)
                    if written != len(chunk):
                        raise BuildError(f"{label} {name} produced a short log write")
                    self.log_budget.consume(len(chunk), f"{label} {name}")
                    streams[name] = (destination, stream_total + len(chunk))

            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0 and process.poll() is None:
                raise BuildError(f"{label} exceeded {timeout_seconds} seconds")
            try:
                return process.wait(timeout=max(0.001, remaining_seconds))
            except subprocess.TimeoutExpired as error:
                raise BuildError(f"{label} exceeded {timeout_seconds} seconds") from error
        except BuildError:
            if process is not None:
                self._terminate_process_group(process)
            raise
        except (OSError, ValueError) as error:
            if process is not None:
                self._terminate_process_group(process)
            raise BuildError(f"cannot execute bounded command {label}: {error}") from error
        except BaseException:
            if process is not None:
                self._terminate_process_group(process)
            raise
        finally:
            selector.close()
            if process is not None:
                for source in (process.stdout, process.stderr):
                    if source is not None and not source.closed:
                        source.close()

    def run(
        self,
        label: str,
        argv: Sequence[str],
        *,
        cwd: Path,
        environment: Mapping[str, str] | None = None,
        timeout_seconds: int = 1_800,
    ) -> str:
        self.counter += 1
        prefix = f"{self.counter:02d}-{label}"
        stdout_path = self.logs / f"{prefix}.stdout.log"
        stderr_path = self.logs / f"{prefix}.stderr.log"
        temporary_root = self.run_root / "tmp"
        temporary_root.mkdir(exist_ok=True)
        command_environment = {
            "AR": "/usr/bin/ar",
            "CC": "/usr/bin/cc",
            "CFLAGS": "",
            "CMAKE_PREFIX_PATH": "",
            "CPATH": "",
            "CPPFLAGS": "",
            "CXX": "/usr/bin/c++",
            "CXXFLAGS": "",
            "CPLUS_INCLUDE_PATH": "",
            "C_INCLUDE_PATH": "",
            "LANG": "C",
            "LC_ALL": "C",
            "LDFLAGS": "",
            "LD_LIBRARY_PATH": "",
            "LIBRARY_PATH": "",
            "MAKEFLAGS": "",
            "NM": "/usr/bin/nm",
            "PATH": "/usr/bin",
            "PKG_CONFIG_DIR": "",
            "PKG_CONFIG_PATH": "",
            "PKG_CONFIG_SYSTEM_INCLUDE_PATH": "",
            "PKG_CONFIG_SYSTEM_LIBRARY_PATH": "",
            "RANLIB": "/usr/bin/ranlib",
            "TMPDIR": str(temporary_root),
        }
        if environment:
            command_environment.update(environment)
        sandbox, sandbox_argv, sandbox_cwd, sandbox_environment = self.sandbox_command(
            argv, cwd=cwd, environment=command_environment
        )
        host_environment = {"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin"}
        try:
            with stdout_path.open("xb", buffering=0) as stdout_handle, stderr_path.open(
                "xb", buffering=0
            ) as stderr_handle:
                try:
                    return_code = self._run_bounded_process(
                        label,
                        sandbox,
                        stdout_handle=stdout_handle,
                        stderr_handle=stderr_handle,
                        timeout_seconds=timeout_seconds,
                        host_environment=host_environment,
                    )
                finally:
                    os.fsync(stdout_handle.fileno())
                    os.fsync(stderr_handle.fileno())
            logs_descriptor = os.open(
                self.logs,
                os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0),
            )
            try:
                os.fsync(logs_descriptor)
            finally:
                os.close(logs_descriptor)
        except OSError as error:
            raise BuildError(
                f"cannot persist bounded command logs for {label}: {error}"
            ) from error
        record = {
            "label": label,
            "argv": [
                _normalize_text(argument, self.substitutions)
                for argument in sandbox_argv
            ],
            "cwd": _normalize_text(sandbox_cwd, self.substitutions),
            "environment": {
                key: _normalize_text(value, self.substitutions)
                for key, value in sorted(sandbox_environment.items())
            },
            "network_namespace": "bubblewrap-unshare-net",
            "ambient_environment_cleared": True,
            "virtual_build_root": "<SANDBOX_BUILD_ROOT>",
            "exit_code": return_code,
            "stdout": file_identity(stdout_path, relative_to=self.output_root),
            "stderr": file_identity(stderr_path, relative_to=self.output_root),
        }
        self.records.append(record)
        if return_code != 0:
            raise BuildError(f"{label} failed with exit code {return_code}")
        try:
            return stdout_path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as error:
            raise BuildError(f"cannot consume UTF-8 stdout for {label}: {error}") from error


def _copy_artifact(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise BuildError(f"artifact destination already exists: {destination}")
    shutil.copyfile(source, destination)


def _assert_identity(artifact_id: str, path: Path) -> dict[str, Any]:
    observed = file_identity(path)
    expected = EXPECTED_ARTIFACTS[artifact_id]
    if (
        observed["sha256"] != expected["sha256"]
        or observed["size_bytes"] != expected["size_bytes"]
    ):
        raise BuildError(
            f"{artifact_id} identity mismatch: expected {expected}, observed {observed}"
        )
    return {
        "artifact_id": artifact_id,
        "sha256": observed["sha256"],
        "size_bytes": observed["size_bytes"],
    }


def _defined_symbol_types(output: str) -> dict[str, set[str]]:
    symbols: dict[str, set[str]] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 3 or len(fields[-2]) != 1:
            continue
        symbol_type = fields[-2]
        if not symbol_type.isalpha() or symbol_type.upper() == "U":
            continue
        symbols.setdefault(fields[-1], set()).add(symbol_type)
    return symbols


def _require_symbols(
    label: str,
    symbols: Mapping[str, set[str]],
    *,
    required: Iterable[str],
    forbidden: Iterable[str],
) -> dict[str, Any]:
    required_set = set(required)
    forbidden_set = set(forbidden)
    missing = sorted(
        symbol for symbol in required_set if "T" not in symbols.get(symbol, set())
    )
    present_forbidden = sorted(symbol for symbol in forbidden_set if symbol in symbols)
    if missing or present_forbidden:
        raise BuildError(
            f"{label} symbol contract failed: missing={missing}, "
            f"forbidden={present_forbidden}"
        )
    return {
        "required_present": sorted(required_set),
        "forbidden_absent": sorted(forbidden_set),
    }


def _build_one_clean_run(
    output_root: Path,
    run_number: int,
    archives: Mapping[str, Path],
    log_budget: _CommandLogBudget | None = None,
) -> dict[str, Any]:
    run_root = output_root / f"clean-{run_number}"
    run_root.mkdir()
    runner = OfflineRunner(output_root, run_root, log_budget)
    libavif_source = extract_verified_archive(
        archives["libavif"], run_root / "src", ARCHIVE_SPECS["libavif"]
    )
    dav1d_source = extract_verified_archive(
        archives["dav1d"], run_root / "release-src", ARCHIVE_SPECS["dav1d"]
    )
    libaom_extracted = extract_verified_archive(
        archives["libaom"], run_root / "libaom-source", ARCHIVE_SPECS["libaom"]
    )
    aom_source = run_root / "aom-src-1"
    libaom_extracted.rename(aom_source)

    dav1d_build = run_root / "offline-build-dav1d"
    dav1d_stage = run_root / "offline-stage"
    runner.run(
        "dav1d-configure",
        (
            "/usr/bin/meson",
            "setup",
            str(dav1d_build),
            str(dav1d_source),
            f"--prefix={dav1d_stage}",
            *DAV1D_OPTIONS,
        ),
        cwd=run_root,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )
    runner.run(
        "dav1d-build",
        ("/usr/bin/meson", "compile", "-C", str(dav1d_build), "--jobs", "1"),
        cwd=run_root,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )
    runner.run(
        "dav1d-install",
        ("/usr/bin/meson", "install", "-C", str(dav1d_build)),
        cwd=run_root,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )

    aom_build = run_root / "build-aom-8bit"
    aom_build.mkdir()
    aom_stage = run_root / "stage-aom-8bit"
    runner.run(
        "libaom-configure",
        (
            "/usr/bin/cmake",
            "../aom-src-1",
            "-G",
            "Ninja",
            *AOM_OPTIONS,
            f"-DCMAKE_INSTALL_PREFIX={aom_stage}",
        ),
        cwd=aom_build,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )
    runner.run(
        "libaom-build",
        ("/usr/bin/cmake", "--build", ".", "--parallel", "1"),
        cwd=aom_build,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )
    runner.run(
        "libaom-install",
        ("/usr/bin/cmake", "--install", "."),
        cwd=aom_build,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )

    decoder_build = run_root / "offline-build-libavif"
    decoder_stage = dav1d_stage
    decoder_environment = {
        "PKG_CONFIG_LIBDIR": str(dav1d_stage / "lib" / "pkgconfig"),
        "PKG_CONFIG_SYSROOT_DIR": "",
    }
    runner.run(
        "libavif-decoder-configure",
        (
            "/usr/bin/cmake",
            "-S",
            str(libavif_source),
            "-B",
            str(decoder_build),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={decoder_stage}",
            "-DAVIF_CODEC_DAV1D=SYSTEM",
            "-DAVIF_CODEC_AOM=OFF",
            "-DAVIF_CODEC_AOM_DECODE=OFF",
            "-DAVIF_CODEC_AOM_ENCODE=OFF",
            *LIBAVIF_COMMON_OPTIONS,
        ),
        cwd=run_root,
        environment=decoder_environment,
    )
    runner.run(
        "libavif-decoder-build",
        ("/usr/bin/cmake", "--build", str(decoder_build), "--parallel", "1"),
        cwd=run_root,
        environment=decoder_environment,
    )
    runner.run(
        "libavif-decoder-install",
        ("/usr/bin/cmake", "--install", str(decoder_build)),
        cwd=run_root,
        environment=decoder_environment,
    )

    combined_build = run_root / "wrapper-build-pkg-off"
    nonexistent_pkg_config = run_root / "pkg-config-disabled"
    runner.run(
        "libavif-combined-configure",
        (
            "/usr/bin/cmake",
            "-S",
            str(WRAPPER_ROOT),
            "-B",
            str(combined_build),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DBG_LIBAVIF_SOURCE={libavif_source}",
            f"-DBG_AOM_LIBRARY={aom_stage / 'lib' / 'libaom.a'}",
            f"-DBG_AOM_INCLUDE_DIR={aom_stage / 'include'}",
            f"-DBG_DAV1D_LIBRARY={dav1d_stage / 'lib' / 'libdav1d.a'}",
            f"-DBG_DAV1D_INCLUDE_DIR={dav1d_stage / 'include'}",
            f"-DPKG_CONFIG_EXECUTABLE={nonexistent_pkg_config}",
        ),
        cwd=run_root,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )
    runner.run(
        "libavif-combined-build",
        ("/usr/bin/cmake", "--build", str(combined_build), "--parallel", "1"),
        cwd=run_root,
        environment={"PKG_CONFIG_LIBDIR": str(run_root / "pkgconfig-empty")},
    )

    static_artifact_paths = {
        "dav1d-static": dav1d_stage / "lib" / "libdav1d.a",
        "libaom-encode-static": aom_stage / "lib" / "libaom.a",
        "libavif-decoder-backend-only-diagnostic": decoder_stage
        / "lib"
        / "libavif.a",
        "libavif-combined-candidate-stack": combined_build
        / "libavif"
        / "libavif.a",
    }
    artifact_directory = run_root / "artifacts"
    inventory_artifacts: list[dict[str, Any]] = []
    inventoried_static_artifact_paths: dict[str, Path] = {}
    for artifact_id, source in static_artifact_paths.items():
        _assert_identity(artifact_id, source)
        destination = artifact_directory / artifact_id / source.name
        _copy_artifact(source, destination)
        identity = _assert_identity(artifact_id, destination)
        identity["path"] = destination.relative_to(output_root).as_posix()
        identity["scope"] = (
            "combined-candidate-native-stack"
            if artifact_id != "libavif-decoder-backend-only-diagnostic"
            else "decoder-backend-only-diagnostic-no-candidate-parity-bridge"
        )
        inventory_artifacts.append(identity)
        inventoried_static_artifact_paths[artifact_id] = destination

    probe_source = combined_build / "codec_probe"
    probe_destination = artifact_directory / RUNTIME_PROBE_ARTIFACT_ID / "codec_probe"
    _copy_artifact(probe_source, probe_destination)
    probe_destination.chmod(0o500)
    probe_identity = file_identity(probe_destination, relative_to=output_root)
    probe_identity.update(
        {
            "artifact_id": RUNTIME_PROBE_ARTIFACT_ID,
            "scope": "combined-candidate-runtime-probe",
        }
    )
    inventory_artifacts.append(probe_identity)

    symbol_contracts: dict[str, Any] = {}
    symbol_expectations = {
        "dav1d-static": ({"dav1d_open", "dav1d_send_data", "dav1d_get_picture"}, set()),
        "libaom-encode-static": ({"aom_codec_av1_cx"}, {"aom_codec_av1_dx"}),
        "libavif-decoder-backend-only-diagnostic": (
            {"avifDecoderCreate", "avifCodecCreateDav1d"},
            {"avifCodecCreateAOM"},
        ),
        "libavif-combined-candidate-stack": (
            {
                "avifDecoderCreate",
                "avifEncoderCreate",
                "avifCodecCreateDav1d",
                "avifCodecCreateAOM",
            },
            set(),
        ),
    }
    for artifact_id, source in inventoried_static_artifact_paths.items():
        output = runner.run(
            f"symbols-{artifact_id}",
            ("/usr/bin/nm", "-g", "--defined-only", str(source)),
            cwd=run_root,
        )
        required, forbidden = symbol_expectations[artifact_id]
        symbol_contracts[artifact_id] = _require_symbols(
            artifact_id,
            _defined_symbol_types(output),
            required=required,
            forbidden=forbidden,
        )
        _assert_identity(artifact_id, source)

    probe = probe_destination
    probe_output = runner.run("combined-runtime-probe", (str(probe),), cwd=run_root)
    expected_probe = (
        "versions=dav1d [dec]:1.5.3, aom [enc]:v3.14.1\n"
        "decoder=dav1d\n"
        "encoder=aom\n"
        "roundtrip=fixed-rgba8-2x2-aom-encode-dav1d-decode-ok\n"
    )
    if probe_output != expected_probe:
        raise BuildError(f"combined runtime probe mismatch: {probe_output!r}")
    dynamic_output = runner.run(
        "combined-dynamic-inventory",
        ("/usr/bin/readelf", "-d", str(probe)),
        cwd=run_root,
    )
    needed = sorted(
        line.split("[", 1)[1].split("]", 1)[0]
        for line in dynamic_output.splitlines()
        if "(NEEDED)" in line and "[" in line and "]" in line
    )
    if needed != ["libc.so.6", "libm.so.6"]:
        raise BuildError(f"unexpected dynamic dependency inventory: {needed}")
    if file_identity(probe, relative_to=output_root) != {
        key: probe_identity[key] for key in ("path", "sha256", "size_bytes")
    }:
        raise BuildError("combined runtime probe changed while it was inspected")

    return {
        "run_id": f"clean-{run_number}",
        "fresh_source_extractions": True,
        "artifacts": sorted(inventory_artifacts, key=lambda item: item["artifact_id"]),
        "symbol_contracts": symbol_contracts,
        "combined_runtime_probe": expected_probe.splitlines(),
        "combined_dynamic_dependencies": needed,
        "commands": runner.records,
    }


def _cross_run_identity(runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if len(runs) != 2:
        raise BuildError("exactly two clean runs are required")
    identities = []
    for run in runs:
        identities.append(
            {
                artifact["artifact_id"]: (
                    artifact["sha256"],
                    artifact["size_bytes"],
                    artifact["scope"],
                )
                for artifact in run["artifacts"]
            }
        )
    if identities[0] != identities[1]:
        raise BuildError(f"clean-build artifact identities differ: {identities}")
    return {
        "clean_build_count": 2,
        "all_recorded_artifact_identities_matched": True,
        "cross_run_artifacts_byte_identical": True,
        "all_recorded_static_identities_matched": True,
        "cross_run_static_artifacts_byte_identical": True,
        "path_normalized_at_fixed_virtual_root": True,
        "path_independent_reproducibility": False,
        "decoder_only_identity_is_candidate_runtime": False,
        "decoder_only_parity_bridge_present": False,
        "candidate_runtime_identity": identities[0]["libavif-combined-candidate-stack"],
        "runtime_probe_executable_bound": True,
        "runtime_probe_identity": identities[0][RUNTIME_PROBE_ARTIFACT_ID],
        "runtime_probe_roundtrip_contract": RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
        "runtime_probe_roundtrip_succeeded": True,
    }


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libavif-archive", required=True)
    parser.add_argument("--dav1d-archive", required=True)
    parser.add_argument("--libaom-archive", required=True)
    parser.add_argument("--output-root", required=True)
    return parser.parse_args(argv)


def _failure_payload(
    error: BuildError,
    *,
    candidate: dict[str, Any],
    sources: Sequence[dict[str, Any]],
    tools: Mapping[str, Any],
    output_root: Path,
) -> dict[str, Any]:
    partial_files = []
    for path in sorted(output_root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            partial_files.append(file_identity(path, relative_to=output_root))
    return {
        "schema_version": 1,
        "report_type": "qualification-native-build-failure",
        "qualification_only": True,
        "promotion_eligible": False,
        "candidate": candidate,
        "sources": list(sources),
        "toolchain": dict(tools),
        "error": str(error),
        "partial_files": partial_files,
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        producer = producer_identity()
        candidate = load_candidate_binding()
        tools = toolchain_identity(probe_tool_versions())
        original_archive_inputs: dict[str, Path] = {}
        for component_id, raw in (
            ("libavif", arguments.libavif_archive),
            ("dav1d", arguments.dav1d_archive),
            ("libaom", arguments.libaom_archive),
        ):
            path, _ = validate_archive_path(raw, ARCHIVE_SPECS[component_id])
            original_archive_inputs[component_id] = path
        output_root = prepare_output_root(arguments.output_root)
    except BuildError as error:
        print(f"AVIF qualification build rejected: {error}", file=sys.stderr)
        return 1

    source_identities: list[dict[str, Any]] = []
    try:
        archive_inputs: dict[str, Path] = {}
        for component_id in ("libavif", "dav1d", "libaom"):
            snapshot, identity = snapshot_verified_archive(
                original_archive_inputs[component_id],
                output_root,
                ARCHIVE_SPECS[component_id],
            )
            archive_inputs[component_id] = snapshot
            source_identities.append(identity)
        command_log_budget = _CommandLogBudget()
        runs = [
            _build_one_clean_run(
                output_root,
                run_number,
                archive_inputs,
                command_log_budget,
            )
            for run_number in (1, 2)
        ]
        reproducibility = _cross_run_identity(runs)
        inventory_payload = {
            "schema_version": NATIVE_INVENTORY_SCHEMA_VERSION,
            "inventory_id": NATIVE_INVENTORY_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "target": TARGET,
            "candidate": candidate,
            "scope": {
                "combined_candidate_native_stack": [
                    "dav1d-static",
                    "libaom-encode-static",
                    "libavif-combined-candidate-stack",
                ],
                "decoder_backend_only_diagnostic": [
                    "dav1d-static",
                    "libavif-decoder-backend-only-diagnostic",
                ],
                "combined_candidate_runtime_probe": [RUNTIME_PROBE_ARTIFACT_ID],
                "decoder_only_has_candidate_parity_bridge": False,
            },
            "runs": runs,
            "reproducibility": reproducibility,
            "path_normalization": PATH_NORMALIZATION_EVIDENCE,
        }
        inventory_binding = write_content_addressed(
            output_root / "evidence", "native-inventory", inventory_payload
        )
        report_payload = {
            "schema_version": SOURCE_BUILD_REPORT_SCHEMA_VERSION,
            "report_id": SOURCE_BUILD_REPORT_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "candidate": candidate,
            "sources": sorted(source_identities, key=lambda item: item["component_id"]),
            "producer": producer,
            "toolchain": tools,
            "network_policy": {
                "driver_fetches": False,
                "build_commands_in_new_network_namespace": True,
                "mechanism": "bubblewrap-0.11.2-unshare-net",
                "cmake_fetchcontent_fully_disconnected": True,
                "meson_wrap_mode": "nodownload",
                "host_pkg_config_disabled_or_isolated": True,
            },
            "source_snapshot_policy": {
                "originals_opened_no_follow": True,
                "source_fstat_checked_before_and_after_copy": True,
                "snapshots_fsynced_before_use": True,
                "extraction_uses_verified_in_memory_snapshot_bytes": True,
            },
            "path_normalization": PATH_NORMALIZATION_EVIDENCE,
            "native_inventory": inventory_binding,
            "reproducibility": reproducibility,
            "claims": {
                "linux_x64_same_host_path_normalized_two_clean_build_identity_matched": True,
                "path_independent_reproducibility": False,
                "decoder_only_artifact_is_exact_candidate_runtime": False,
                "combined_runtime_probe_executable_bound": True,
                "combined_runtime_probe_aom_encode_dav1d_decode_succeeded": True,
                "all_release_targets_reproduced": False,
                "candidate_promotion_claim": False,
            },
        }
        report_binding = write_content_addressed(
            output_root / "evidence", "source-build-report", report_payload
        )
    except BuildError as error:
        failure = _failure_payload(
            error,
            candidate=candidate,
            sources=source_identities,
            tools=tools,
            output_root=output_root,
        )
        binding = write_content_addressed(
            output_root / "evidence", "source-build-failure", failure
        )
        print(
            f"AVIF qualification build failed closed; evidence: "
            f"{output_root / binding['path']}: {error}",
            file=sys.stderr,
        )
        return 1

    print(
        "AVIF qualification build reproduced two clean Linux x64 static stacks; "
        f"report: {output_root / report_binding['path']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
