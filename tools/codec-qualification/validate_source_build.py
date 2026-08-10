#!/usr/bin/env python3
"""Fail-closed consumer for the qualification-only AVIF Linux source-build bundle.

This validator never builds, downloads, repairs, or promotes anything. It consumes
one content-addressed source-build report v4 and an explicit external bundle root,
then verifies the report, its native inventory, every bound source/log/artifact,
and the current repository identities on which the report claims to depend.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

import codec_v2
import validate_registry
import verified_files
from verified_files import VerifiedFileError, read_verified_bytes


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
REGISTRY_PATH = REPOSITORY_ROOT / "codecs" / "candidates.json"
CANDIDATE_ID = "avif-libavif-1.4.2-dav1d-1.5.3-libaom-3.14.1"
TARGET = "x86_64-unknown-linux-gnu"
REPORT_ID = "bgd-avif-source-build-linux-x64-v4"
INVENTORY_ID = "bgd-avif-native-linux-x64-v3"
VIRTUAL_BUILD_ROOT = "/tmp/bg-avif-source-id.k9Dxsy"

MAX_REPORT_BYTES = 1024 * 1024
MAX_INVENTORY_BYTES = 4 * 1024 * 1024
MAX_REGISTRY_BYTES = 8 * 1024 * 1024
MAX_REPOSITORY_FILE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_TOTAL_LOG_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REPORT_NAME = re.compile(r"^source-build-report\.([0-9a-f]{64})\.json$")
_INVENTORY_NAME = re.compile(r"^native-inventory\.([0-9a-f]{64})\.json$")

REQUIRED_OPTIONS_CONTRACT = "bgd-codec-component-required-build-options-v1"
EFFECTIVE_OPTIONS_CONTRACT = "bgd-codec-complete-effective-build-options-v1"

DAV1D_OPTIONS = [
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
]

AOM_OPTIONS = [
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
]

LIBAVIF_COMMON_OPTIONS = [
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
]

EFFECTIVE_OPTIONS = {
    "dav1d": DAV1D_OPTIONS,
    "libaom": [
        "-DBUILD_SHARED_LIBS=OFF",
        "-DCMAKE_BUILD_TYPE=Release",
        "-G=Ninja",
        *AOM_OPTIONS,
    ],
    "libavif": [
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

MINIMUM_REQUIRED_OPTIONS = {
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

SOURCE_IDENTITIES = {
    "dav1d": {
        "version": "1.5.3",
        "sha256": "732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011",
        "size_bytes": 1_022_836,
    },
    "libaom": {
        "version": "3.14.1",
        "sha256": "44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5",
        "size_bytes": 6_368_868,
    },
    "libavif": {
        "version": "1.4.2",
        "sha256": "5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf",
        "size_bytes": 14_677_263,
    },
}

ARTIFACTS = {
    "combined-runtime-probe": {
        "filename": "codec_probe",
        "scope": "combined-candidate-runtime-probe",
        "sha256": "c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114",
        "size_bytes": 7_904_344,
    },
    "dav1d-static": {
        "filename": "libdav1d.a",
        "scope": "combined-candidate-native-stack",
        "sha256": "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5",
        "size_bytes": 2_036_884,
        "required": ["dav1d_get_picture", "dav1d_open", "dav1d_send_data"],
        "forbidden": [],
    },
    "libaom-encode-static": {
        "filename": "libaom.a",
        "scope": "combined-candidate-native-stack",
        "sha256": "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4",
        "size_bytes": 7_372_012,
        "required": ["aom_codec_av1_cx"],
        "forbidden": ["aom_codec_av1_dx"],
    },
    "libavif-combined-candidate-stack": {
        "filename": "libavif.a",
        "scope": "combined-candidate-native-stack",
        "sha256": "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7",
        "size_bytes": 468_228,
        "required": [
            "avifCodecCreateAOM",
            "avifCodecCreateDav1d",
            "avifDecoderCreate",
            "avifEncoderCreate",
        ],
        "forbidden": [],
    },
    "libavif-decoder-backend-only-diagnostic": {
        "filename": "libavif.a",
        "scope": "decoder-backend-only-diagnostic-no-candidate-parity-bridge",
        "sha256": "72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0",
        "size_bytes": 447_034,
        "required": ["avifCodecCreateDav1d", "avifDecoderCreate"],
        "forbidden": ["avifCodecCreateAOM"],
    },
}

ARTIFACT_ORDER = tuple(sorted(ARTIFACTS))
STATIC_ARTIFACT_ORDER = tuple(
    artifact_id for artifact_id in ARTIFACT_ORDER if artifact_id != "combined-runtime-probe"
)
COMMAND_LABELS = (
    "dav1d-configure",
    "dav1d-build",
    "dav1d-install",
    "libaom-configure",
    "libaom-build",
    "libaom-install",
    "libavif-decoder-configure",
    "libavif-decoder-build",
    "libavif-decoder-install",
    "libavif-combined-configure",
    "libavif-combined-build",
    "symbols-dav1d-static",
    "symbols-libaom-encode-static",
    "symbols-libavif-decoder-backend-only-diagnostic",
    "symbols-libavif-combined-candidate-stack",
    "combined-runtime-probe",
    "combined-dynamic-inventory",
)

RUNTIME_PROBE_LINES = [
    "versions=dav1d [dec]:1.5.3, aom [enc]:v3.14.1",
    "decoder=dav1d",
    "encoder=aom",
    "roundtrip=fixed-rgba8-2x2-aom-encode-dav1d-decode-ok",
]
RUNTIME_PROBE_ROUNDTRIP_CONTRACT = (
    "fixed-in-memory-rgba8-2x2-aom-encode-dav1d-decode-v1"
)
DYNAMIC_DEPENDENCIES = ["libc.so.6", "libm.so.6"]

PRODUCER_PATHS = {
    "driver": "tools/codec-qualification/build_avif_linux.py",
    "registry_validator": "tools/codec-qualification/validate_registry.py",
    "verified_file_reader": "tools/codec-qualification/verified_files.py",
    "wrapper_cmake": "tools/codec-qualification/avif-native-linux/CMakeLists.txt",
    "wrapper_probe": "tools/codec-qualification/avif-native-linux/probe.c",
}

TOOL_VERSIONS = {
    "ar": "GNU ar (GNU Binutils) 2.47",
    "bubblewrap": "bubblewrap 0.11.2",
    "c++": "c++ (GCC) 16.1.1 20260728",
    "cc": "cc (GCC) 16.1.1 20260728",
    "cmake": "cmake version 4.4.2",
    "gcc-ar": "GNU ar (GNU Binutils) 2.47",
    "gcc-ranlib": "GNU ranlib (GNU Binutils) 2.47",
    "ld": "GNU ld (GNU Binutils) 2.47",
    "meson": "1.11.2",
    "nasm": "NASM version 3.02 compiled on Jun 30 2026",
    "ninja": "1.13.2",
    "nm": "GNU nm (GNU Binutils) 2.47",
    "perl": "v5.42.2",
    "pkg-config": "3.0.5",
    "python": "3.14.6",
    "ranlib": "GNU ranlib (GNU Binutils) 2.47",
    "readelf": "GNU readelf (GNU Binutils) 2.47",
}

TOOL_PATHS = {
    "ar": ("/usr/bin/ar", "/usr/bin/ar"),
    "bubblewrap": ("/usr/bin/bwrap", "/usr/bin/bwrap"),
    "c++": ("/usr/bin/c++", "/usr/bin/c++"),
    "cc": ("/usr/bin/cc", "/usr/bin/gcc"),
    "cmake": ("/usr/bin/cmake", "/usr/bin/cmake"),
    "gcc-ar": ("/usr/bin/gcc-ar", "/usr/bin/gcc-ar"),
    "gcc-ranlib": ("/usr/bin/gcc-ranlib", "/usr/bin/gcc-ranlib"),
    "ld": ("/usr/bin/ld", "/usr/bin/ld"),
    "meson": ("/usr/bin/meson", "/usr/bin/meson"),
    "nasm": ("/usr/bin/nasm", "/usr/bin/nasm"),
    "ninja": ("/usr/bin/ninja", "/usr/bin/ninja"),
    "nm": ("/usr/bin/nm", "/usr/bin/nm"),
    "perl": ("/usr/bin/perl", "/usr/bin/perl"),
    "pkg-config": ("/usr/bin/pkg-config", "/usr/bin/pkgconf"),
    "python": ("/usr/bin/python3", "/usr/bin/python3.14"),
    "ranlib": ("/usr/bin/ranlib", "/usr/bin/ranlib"),
    "readelf": ("/usr/bin/readelf", "/usr/bin/readelf"),
}

# Exact executable bytes bound by the reviewed Linux x64 v2 diagnostic recipe.
# These are intentionally independent of the machine running this consumer.
TOOL_IDENTITIES = {
    "ar": (
        "137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed",
        55_760,
    ),
    "bubblewrap": (
        "348f2744c7edbd28404aadc35a6c685d0e7204cbfd4e1a4cea63e31c908dcc7e",
        84_328,
    ),
    "c++": (
        "9c4f250aa4cfb1b1f34efe76a8a02e50f0c73b20cc6ae7b6b74672fc1a104d5b",
        1_750_384,
    ),
    "cc": (
        "968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e",
        1_746_288,
    ),
    "cmake": (
        "83d290931477e7bc5760ca4698e4534dab620ff4d88f385adee219eda33efc30",
        12_139_472,
    ),
    "gcc-ar": (
        "e78f0086ce4ff28016ed5c2f9b28aa0c1ba7fc1f67d08a068776d650ba7951bb",
        30_760,
    ),
    "gcc-ranlib": (
        "b2066f7cafc3da81b69b6d6fca1afb1ba715b636d7f8fb19c3d0d47f8bf6bd4b",
        30_768,
    ),
    "ld": (
        "8d27d8b74a4fb3739fe18cac71d7dd123123e3b9fb91444284746a9099c41d2e",
        1_599_496,
    ),
    "meson": (
        "0eff7cc91fa7e850587d4b2add9c9c1e3a1e249fdac229078d99ae399ffb104c",
        218,
    ),
    "nasm": (
        "0264372233eff4f205c994593b1e6af15628ecb6c930194742b2a336b0740ca0",
        1_874_352,
    ),
    "ninja": (
        "14e4f09d4c640643871bd5ec199b87a54c61f74eb3764c6398ac6a100f95402e",
        358_528,
    ),
    "nm": (
        "4d9af5c31a05c5e9a91680cc94c5c30c45c0ff25f659b19429a5cf7af63b39c5",
        48_504,
    ),
    "perl": (
        "ee5441ad1a2453eb9be44bdcd2c7a6601e6a01ef620db0641d9ea240f64ca7f3",
        14_280,
    ),
    "pkg-config": (
        "d5372f1b5895d36233d0ab0fbb4218e903c17cd886845187c108e989cf0ee088",
        51_320,
    ),
    "python": (
        "4fdd524a6274c8238a0a4953dab7947b6cdb920b7f790c63f007d9001c5d266a",
        14_352,
    ),
    "ranlib": (
        "b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e",
        31_192,
    ),
    "readelf": (
        "051489a5427c9e42f160ae6364abf45988328632aeacaa5092ff79d444be456a",
        961_600,
    ),
}

PATH_NORMALIZATION = {
    "claim": "same-host-path-normalized-two-clean-build-determinism",
    "path_independent_reproducibility": False,
    "reason": (
        "NASM records source paths in selected ELF objects. Every clean host tree "
        "is therefore mounted at the original diagnostic path inside Bubblewrap."
    ),
    "unmapped_path_failure": {
        "changed_members": {
            "cdef_avx512.obj": "+16 bytes",
            "looprestoration_avx2.obj": "+16 bytes",
        },
        "dav1d_observed_sha256": (
            "687a199ca1a4feae87ced33f99d1d09d8f160dc28ad4b908a9ae013da6833172"
        ),
        "dav1d_observed_size_bytes": 2_036_916,
        "dav1d_recorded_size_bytes": 2_036_884,
        "failure_report_repository_relative_path": None,
        "failure_report_sha256": (
            "a4899cfa6d5aac717c58e2f0c166865acc41e75bebf064cb42a5290e9b4a7310"
        ),
        "failure_report_size_bytes": 475_365,
        "libaom_post_failure_observation": {
            "cause": "eleven path-bearing NASM objects grew by 16 bytes each",
            "recorded_size_bytes": 7_372_012,
            "sha256": (
                "0ba748ff10c6c64abacf0c246d76b1b07f9f023b34a4b737a2350011f58b73b0"
            ),
            "size_bytes": 7_372_188,
        },
        "preserved_external_to_repository": True,
    },
    "virtual_build_root": VIRTUAL_BUILD_ROOT,
}

REPRODUCIBILITY = {
    "all_recorded_artifact_identities_matched": True,
    "all_recorded_static_identities_matched": True,
    "candidate_runtime_identity": [
        ARTIFACTS["libavif-combined-candidate-stack"]["sha256"],
        ARTIFACTS["libavif-combined-candidate-stack"]["size_bytes"],
        ARTIFACTS["libavif-combined-candidate-stack"]["scope"],
    ],
    "clean_build_count": 2,
    "cross_run_artifacts_byte_identical": True,
    "cross_run_static_artifacts_byte_identical": True,
    "decoder_only_identity_is_candidate_runtime": False,
    "decoder_only_parity_bridge_present": False,
    "path_independent_reproducibility": False,
    "path_normalized_at_fixed_virtual_root": True,
    "runtime_probe_executable_bound": True,
    "runtime_probe_identity": [
        ARTIFACTS["combined-runtime-probe"]["sha256"],
        ARTIFACTS["combined-runtime-probe"]["size_bytes"],
        ARTIFACTS["combined-runtime-probe"]["scope"],
    ],
    "runtime_probe_roundtrip_contract": RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
    "runtime_probe_roundtrip_succeeded": True,
}

VALIDATED_NEGATIVE_CLAIMS = (
    ("all_release_targets_reproduced", False),
    ("candidate_promotion_claim", False),
    ("decoder_only_artifact_is_exact_candidate_runtime", False),
    ("decoder_only_parity_bridge_present", False),
    ("path_independent_reproducibility", False),
    ("promotion_eligible", False),
    ("transitive_host_toolchain_fully_content_addressed", False),
)


@dataclass(frozen=True)
class ValidatedSourceBuildPayloadV1:
    """Path-free facts returned only after the complete raw v4 bundle is consumed."""

    registry_id: str
    registry_sha256: str
    registry_size_bytes: int
    candidate_id: str
    candidate_record_sha256: str
    target: str
    report_id: str
    report_schema_version: int
    report_sha256: str
    report_size_bytes: int
    inventory_id: str
    inventory_schema_version: int
    inventory_sha256: str
    inventory_size_bytes: int
    clean_runs: int
    commands: int
    artifacts: int
    source_snapshots: int
    runtime_probe_sha256: str
    runtime_probe_size_bytes: int
    runtime_probe_roundtrip_contract: str
    validated_negative_claims: tuple[tuple[str, bool], ...]

    def summary(self) -> dict[str, int]:
        return {
            "clean_runs": self.clean_runs,
            "commands": self.commands,
            "artifacts": self.artifacts,
            "source_snapshots": self.source_snapshots,
        }

    def contract_value(self) -> dict[str, Any]:
        """Return the canonical path-independent fact projection for bridge consumers."""

        return {
            "registry": {
                "registry_id": self.registry_id,
                "sha256": self.registry_sha256,
                "size_bytes": self.registry_size_bytes,
            },
            "candidate": {
                "candidate_id": self.candidate_id,
                "candidate_record_sha256": self.candidate_record_sha256,
            },
            "target": self.target,
            "report": {
                "report_id": self.report_id,
                "schema_version": self.report_schema_version,
                "sha256": self.report_sha256,
                "size_bytes": self.report_size_bytes,
            },
            "inventory": {
                "inventory_id": self.inventory_id,
                "schema_version": self.inventory_schema_version,
                "sha256": self.inventory_sha256,
                "size_bytes": self.inventory_size_bytes,
            },
            "counts": self.summary(),
            "runtime_probe": {
                "sha256": self.runtime_probe_sha256,
                "size_bytes": self.runtime_probe_size_bytes,
                "roundtrip_contract": self.runtime_probe_roundtrip_contract,
            },
            "validated_negative_claims": dict(self.validated_negative_claims),
        }


class SourceBuildValidationError(RuntimeError):
    """The source-build evidence bundle failed a closed contract."""


def _stable_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


class _BundleReader:
    """Read bundle files through one descriptor-anchored no-follow directory tree."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._root_descriptor: int | None = None

    def __enter__(self) -> _BundleReader:
        required_flags = ("O_CLOEXEC", "O_DIRECTORY", "O_NOFOLLOW")
        if os.open not in os.supports_dir_fd or not all(
            hasattr(os, name) for name in required_flags
        ):
            raise SourceBuildValidationError(
                "source-build bundle validation requires Linux openat/no-follow support"
            )
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
        descriptor = -1
        try:
            descriptor = os.open("/", flags)
            for part in PurePosixPath(str(self._root)).parts[1:]:
                next_descriptor = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
                if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
                    raise SourceBuildValidationError(
                        "bundle root contains a non-directory component"
                    )
        except (OSError, ValueError, SourceBuildValidationError) as error:
            if descriptor >= 0:
                os.close(descriptor)
            if isinstance(error, SourceBuildValidationError):
                raise
            raise SourceBuildValidationError(
                f"cannot anchor bundle root without following symlinks: {error}"
            ) from error
        self._root_descriptor = descriptor
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        if self._root_descriptor is not None:
            os.close(self._root_descriptor)
            self._root_descriptor = None

    def read(
        self,
        relative: Any,
        label: str,
        *,
        maximum: int,
        minimum: int = 0,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
        expected_mode: int | None = None,
    ) -> bytes:
        pure = _relative_path(relative, f"{label}.path")
        if self._root_descriptor is None:
            raise SourceBuildValidationError("bundle reader is not open")
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
        file_flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
        try:
            directory_descriptor = os.dup(self._root_descriptor)
        except OSError as error:
            raise SourceBuildValidationError(
                f"cannot duplicate anchored bundle root for {label}: {error}"
            ) from error
        file_descriptor = -1
        try:
            for part in pure.parts[:-1]:
                next_descriptor = os.open(
                    part,
                    directory_flags,
                    dir_fd=directory_descriptor,
                )
                os.close(directory_descriptor)
                directory_descriptor = next_descriptor
                if not stat.S_ISDIR(os.fstat(directory_descriptor).st_mode):
                    raise SourceBuildValidationError(
                        f"{label} has a non-directory parent"
                    )
            file_descriptor = os.open(
                pure.parts[-1],
                file_flags,
                dir_fd=directory_descriptor,
            )
        except OSError as error:
            raise SourceBuildValidationError(
                f"cannot open root-contained {label} without following symlinks: {error}"
            ) from error
        finally:
            os.close(directory_descriptor)

        handle = None
        try:
            opened = os.fstat(file_descriptor)
            if not stat.S_ISREG(opened.st_mode):
                raise SourceBuildValidationError(f"{label} must be a regular file")
            if not minimum <= opened.st_size <= maximum:
                raise SourceBuildValidationError(f"{label} has an invalid byte size")
            if expected_size is not None and opened.st_size != expected_size:
                raise SourceBuildValidationError(
                    f"{label} size mismatch: expected {expected_size}, got {opened.st_size}"
                )
            observed_mode = stat.S_IMODE(opened.st_mode)
            if expected_mode is not None and observed_mode != expected_mode:
                raise SourceBuildValidationError(
                    f"{label} mode mismatch: expected {expected_mode:#05o}, "
                    f"got {observed_mode:#05o}"
                )
            handle = os.fdopen(file_descriptor, "rb", closefd=True)
            file_descriptor = -1
            data = handle.read()
            consumed = os.fstat(handle.fileno())
            if _stable_identity(opened) != _stable_identity(consumed):
                raise SourceBuildValidationError(
                    f"{label} changed while its verified handle was consumed"
                )
            if len(data) != opened.st_size:
                raise SourceBuildValidationError(f"{label} produced a short read")
            actual_sha256 = hashlib.sha256(data).hexdigest()
            if expected_sha256 is not None and actual_sha256 != expected_sha256:
                raise SourceBuildValidationError(
                    f"{label} hash mismatch: expected {expected_sha256}, "
                    f"got {actual_sha256}"
                )
            return data
        finally:
            if handle is not None:
                handle.close()
            elif file_descriptor >= 0:
                os.close(file_descriptor)


class _LogBudget:
    def __init__(self, maximum: int = MAX_TOTAL_LOG_BYTES) -> None:
        self.maximum = maximum
        self.total = 0

    def account(self, identity: Mapping[str, Any], label: str) -> None:
        self.total += identity["size_bytes"]
        if self.total > self.maximum:
            raise SourceBuildValidationError(
                f"aggregate command logs exceed {self.maximum} bytes at {label}"
            )


def _reject_constant(value: str) -> None:
    raise SourceBuildValidationError(f"invalid JSON number {value}")


def _reject_float(value: str) -> None:
    raise SourceBuildValidationError(
        f"floating-point JSON number is forbidden: {value}"
    )


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SourceBuildValidationError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _canonical_json(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def decode_canonical_json(data: bytes, label: str) -> Any:
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
        )
    except UnicodeDecodeError as error:
        raise SourceBuildValidationError(f"{label} is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise SourceBuildValidationError(f"cannot parse {label}: {error}") from error
    except (MemoryError, RecursionError) as error:
        raise SourceBuildValidationError(
            f"{label} exceeds the bounded JSON structure contract"
        ) from error
    try:
        codec_v2.validate_json_value(value, label)
        canonical = _canonical_json(value)
    except codec_v2.CodecV2Error as error:
        raise SourceBuildValidationError(str(error)) from error
    except (MemoryError, RecursionError) as error:
        raise SourceBuildValidationError(
            f"{label} exceeds the bounded JSON structure contract"
        ) from error
    if canonical != data:
        raise SourceBuildValidationError(
            f"{label} must use canonical sorted compact JSON with one trailing newline"
        )
    return value


def _exact_keys(value: Any, expected: set[str] | frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SourceBuildValidationError(f"{label} must be an object")
    missing = sorted(set(expected) - set(value))
    extra = sorted(set(value) - set(expected))
    if missing or extra:
        raise SourceBuildValidationError(
            f"{label} has invalid fields: missing={missing}, unexpected={extra}"
        )
    return value


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value < minimum
        or value > maximum
    ):
        raise SourceBuildValidationError(
            f"{label} must be an integer in {minimum}..={maximum}"
        )
    return value


def _sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise SourceBuildValidationError(f"{label} must be a lowercase SHA-256")
    if value == "0" * 64:
        raise SourceBuildValidationError(f"{label} must not be an all-zero digest")
    return value


def _expect_json(value: Any, expected: Any, label: str) -> None:
    if _canonical_json(value) != _canonical_json(expected):
        raise SourceBuildValidationError(f"{label} does not match its exact contract")


def _relative_path(value: Any, label: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise SourceBuildValidationError(f"{label} must be a bounded relative path")
    if "\\" in value or "\x00" in value or ":" in value:
        raise SourceBuildValidationError(f"{label} contains an unsafe path character")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise SourceBuildValidationError(f"{label} contains an unsafe path component")
    if path.as_posix() != value:
        raise SourceBuildValidationError(f"{label} is not lexically canonical")
    return path


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _canonical_absolute(path: Path, label: str, *, directory: bool) -> Path:
    raw = str(path)
    if not raw or "\x00" in raw or not os.path.isabs(raw) or os.path.normpath(raw) != raw:
        raise SourceBuildValidationError(
            f"{label} must be an absolute, lexically canonical path"
        )
    try:
        metadata = path.lstat()
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise SourceBuildValidationError(f"cannot resolve {label}: {error}") from error
    if resolved != path or stat.S_ISLNK(metadata.st_mode):
        raise SourceBuildValidationError(
            f"{label} must not contain symlinked path components"
        )
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(metadata.st_mode):
        noun = "directory" if directory else "regular file"
        raise SourceBuildValidationError(f"{label} must be a {noun}")
    return path


def _contained_file(root: Path, relative: Any, label: str) -> Path:
    pure = _relative_path(relative, label)
    current = root
    for index, part in enumerate(pure.parts):
        current /= part
        try:
            metadata = current.lstat()
        except OSError as error:
            raise SourceBuildValidationError(f"cannot stat {label}: {error}") from error
        if stat.S_ISLNK(metadata.st_mode):
            raise SourceBuildValidationError(f"{label} must not use symlinked components")
        if index < len(pure.parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            raise SourceBuildValidationError(f"{label} has a non-directory parent")
    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError) as error:
        raise SourceBuildValidationError(f"{label} escapes its bound root: {error}") from error
    if resolved != current:
        raise SourceBuildValidationError(f"{label} must not use symlinked components")
    return current


def _read_verified(
    path: Path,
    label: str,
    *,
    maximum: int,
    minimum: int = 0,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> bytes:
    try:
        return read_verified_bytes(
            path,
            label,
            maximum=maximum,
            minimum=minimum,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        )
    except VerifiedFileError as error:
        raise SourceBuildValidationError(str(error)) from error


def _identity(
    value: Any,
    label: str,
    *,
    maximum: int,
    expected_path: str | None = None,
) -> dict[str, Any]:
    identity = _exact_keys(value, {"path", "sha256", "size_bytes"}, label)
    _relative_path(identity["path"], f"{label}.path")
    if expected_path is not None and identity["path"] != expected_path:
        raise SourceBuildValidationError(
            f"{label}.path must be {expected_path!r}, got {identity['path']!r}"
        )
    _sha256(identity["sha256"], f"{label}.sha256")
    _integer(identity["size_bytes"], f"{label}.size_bytes", 0, maximum)
    return identity


def _read_bundle_identity(
    reader: _BundleReader,
    identity: Mapping[str, Any],
    label: str,
    *,
    maximum: int,
    minimum: int = 0,
    expected_mode: int | None = None,
) -> bytes:
    return reader.read(
        identity["path"],
        label,
        maximum=maximum,
        minimum=minimum,
        expected_size=identity["size_bytes"],
        expected_sha256=identity["sha256"],
        expected_mode=expected_mode,
    )


def _options_digest(contract: str, options: list[str]) -> str:
    payload = json.dumps(
        {"contract": contract, "value": options},
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_current_candidate() -> tuple[dict[str, Any], dict[str, Any]]:
    expected_modules = {
        "validate_registry": REPOSITORY_ROOT
        / "tools"
        / "codec-qualification"
        / "validate_registry.py",
        "verified_files": REPOSITORY_ROOT
        / "tools"
        / "codec-qualification"
        / "verified_files.py",
    }
    loaded_modules = {
        "validate_registry": Path(validate_registry.__file__).resolve(strict=True),
        "verified_files": Path(verified_files.__file__).resolve(strict=True),
    }
    if loaded_modules != expected_modules:
        raise SourceBuildValidationError(
            "source-build validator loaded qualification modules outside the repository"
        )
    registry_bytes = _read_verified(
        REGISTRY_PATH,
        "current codec candidate registry",
        maximum=MAX_REGISTRY_BYTES,
        minimum=1,
    )
    try:
        registry = validate_registry.decode_registry(
            registry_bytes, evidence_root=REPOSITORY_ROOT
        )
    except validate_registry.CodecRegistryError as error:
        raise SourceBuildValidationError(f"current codec registry is invalid: {error}") from error
    matches = [
        candidate
        for candidate in registry["candidates"]
        if candidate["candidate_id"] == CANDIDATE_ID
    ]
    if len(matches) != 1:
        raise SourceBuildValidationError(
            f"current registry must contain exactly one {CANDIDATE_ID!r} record"
        )
    identity = {
        "parsed_and_hashed_from_identical_bytes": True,
        "path": "codecs/candidates.json",
        "sha256": hashlib.sha256(registry_bytes).hexdigest(),
        "size_bytes": len(registry_bytes),
    }
    return matches[0], identity


def _expected_candidate_binding(
    candidate: Mapping[str, Any], registry_identity: Mapping[str, Any]
) -> dict[str, Any]:
    components = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    if set(components) != {"dav1d", "libaom", "libavif"}:
        raise SourceBuildValidationError(
            "current AVIF candidate must contain the exact native component set"
        )
    for component_id, expected_source in SOURCE_IDENTITIES.items():
        component = components[component_id]
        observed_source = {
            "version": component["version"],
            "sha256": component["source_archive"]["sha256"],
            "size_bytes": component["source_archive"]["size_bytes"],
        }
        _expect_json(
            observed_source,
            expected_source,
            f"current {component_id} source identity",
        )
    required = {
        component_id: list(components[component_id]["required_build_options"])
        for component_id in sorted(components)
    }
    for component_id, minimum in MINIMUM_REQUIRED_OPTIONS.items():
        missing = sorted(minimum - set(required[component_id]))
        if missing:
            raise SourceBuildValidationError(
                f"current {component_id} candidate options omit recipe minimum {missing}"
            )
    effective = {key: list(value) for key, value in EFFECTIVE_OPTIONS.items()}
    effective_candidate = {
        component_id: effective[component_id]
        for component_id in ("dav1d", "libaom", "libavif")
    }
    uncovered = {
        component_id: sorted(
            set(required[component_id]) - set(effective_candidate[component_id])
        )
        for component_id in sorted(required)
    }
    uncovered = {key: value for key, value in uncovered.items() if value}
    if uncovered:
        raise SourceBuildValidationError(
            f"current candidate options are not covered by the Linux recipe: {uncovered}"
        )
    option_delta = {
        component_id: sorted(
            set(effective_candidate[component_id]) - set(required[component_id])
        )
        for component_id in sorted(required)
    }
    required_hashes = {
        component_id: _options_digest(REQUIRED_OPTIONS_CONTRACT, required[component_id])
        for component_id in sorted(required)
    }
    effective_hashes = {
        component_id: _options_digest(EFFECTIVE_OPTIONS_CONTRACT, effective[component_id])
        for component_id in sorted(effective)
    }
    decoder_covered = set(required["libavif"]).issubset(
        effective["libavif-decoder-backend-only-diagnostic"]
    )
    return {
        "build_option_promotion_blocker": (
            "The candidate carries only a cross-target required minimum. This report "
            "binds the complete Linux x64 effective option lists and deltas, but the "
            "registry promotion interlock remains closed until the source-build "
            "payload bridge validates this report and equivalent target-native "
            "evidence for the other release targets."
        ),
        "candidate_execution_contract_scope": "combined-libavif-dav1d-libaom-only",
        "candidate_id": CANDIDATE_ID,
        "candidate_record_sha256": candidate["record_sha256"],
        "candidate_required_build_options": required,
        "candidate_required_build_options_contract": REQUIRED_OPTIONS_CONTRACT,
        "candidate_required_build_options_sha256": required_hashes,
        "linux_x64_combined_candidate_required_build_options_covered": True,
        "linux_x64_complete_effective_build_options": effective,
        "linux_x64_complete_effective_build_options_contract": EFFECTIVE_OPTIONS_CONTRACT,
        "linux_x64_complete_effective_build_options_sha256": effective_hashes,
        "linux_x64_decoder_backend_only_candidate_required_build_options_covered": (
            decoder_covered
        ),
        "linux_x64_effective_option_delta_from_candidate_requirements": option_delta,
        "registry": dict(registry_identity),
    }


def _validate_producer(value: Any) -> None:
    producer = _exact_keys(value, set(PRODUCER_PATHS), "report.producer")
    for producer_id, relative in PRODUCER_PATHS.items():
        identity = _identity(
            producer[producer_id],
            f"report.producer.{producer_id}",
            maximum=MAX_REPOSITORY_FILE_BYTES,
            expected_path=relative,
        )
        path = _contained_file(
            REPOSITORY_ROOT,
            relative,
            f"report.producer.{producer_id}.path",
        )
        _read_verified(
            path,
            f"current producer {producer_id}",
            maximum=MAX_REPOSITORY_FILE_BYTES,
            minimum=1,
            expected_size=identity["size_bytes"],
            expected_sha256=identity["sha256"],
        )


def _validate_toolchain(value: Any) -> None:
    toolchain = _exact_keys(
        value,
        {
            "executables",
            "transitive_host_toolchain_fully_content_addressed",
            "transitive_identity_blocker",
            "versions",
        },
        "report.toolchain",
    )
    _expect_json(toolchain["versions"], TOOL_VERSIONS, "report.toolchain.versions")
    if toolchain["transitive_host_toolchain_fully_content_addressed"] is not False:
        raise SourceBuildValidationError(
            "report must not claim a fully content-addressed transitive host toolchain"
        )
    expected_blocker = (
        "Compiler subprograms, system headers/libraries, Python modules used by "
        "Meson, libc, and the kernel are not yet a closed source-build bundle."
    )
    if toolchain["transitive_identity_blocker"] != expected_blocker:
        raise SourceBuildValidationError("report.toolchain blocker drifted")
    executables = _exact_keys(
        toolchain["executables"], set(TOOL_VERSIONS), "report.toolchain.executables"
    )
    for name in sorted(TOOL_VERSIONS):
        executable = _exact_keys(
            executables[name],
            {"invoked_path", "path", "sha256", "size_bytes", "version"},
            f"report.toolchain.executables.{name}",
        )
        invoked_path, resolved_path = TOOL_PATHS[name]
        digest, size_bytes = TOOL_IDENTITIES[name]
        expected = {
            "invoked_path": invoked_path,
            "path": resolved_path,
            "sha256": digest,
            "size_bytes": size_bytes,
            "version": TOOL_VERSIONS[name],
        }
        _expect_json(
            executable,
            expected,
            f"report.toolchain.executables.{name}",
        )


BASE_ENVIRONMENT = {
    "AR": "/usr/bin/ar",
    "CC": "/usr/bin/cc",
    "CFLAGS": "",
    "CMAKE_PREFIX_PATH": "",
    "CPATH": "",
    "CPLUS_INCLUDE_PATH": "",
    "CPPFLAGS": "",
    "CXX": "/usr/bin/c++",
    "CXXFLAGS": "",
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
    "TMPDIR": "<SANDBOX_BUILD_ROOT>/tmp",
}


def _environment(*, pkg_config_libdir: str | None = None, sysroot: bool = False) -> dict[str, str]:
    environment = dict(BASE_ENVIRONMENT)
    if pkg_config_libdir is not None:
        environment["PKG_CONFIG_LIBDIR"] = pkg_config_libdir
    if sysroot:
        environment["PKG_CONFIG_SYSROOT_DIR"] = ""
    return environment


def _expected_commands() -> list[dict[str, Any]]:
    root = "<SANDBOX_BUILD_ROOT>"
    libavif_source = f"{root}/src/libavif-c5240fc79fe5c2407e10afd35f5505ef6333ea49"
    isolated_pkg = _environment(pkg_config_libdir=f"{root}/pkgconfig-empty")
    decoder_pkg = _environment(
        pkg_config_libdir=f"{root}/offline-stage/lib/pkgconfig", sysroot=True
    )
    plain = _environment()
    commands = [
        (
            "dav1d-configure",
            [
                "/usr/bin/meson",
                "setup",
                f"{root}/offline-build-dav1d",
                f"{root}/release-src/dav1d-1.5.3",
                f"--prefix={root}/offline-stage",
                *DAV1D_OPTIONS,
            ],
            root,
            isolated_pkg,
        ),
        (
            "dav1d-build",
            [
                "/usr/bin/meson",
                "compile",
                "-C",
                f"{root}/offline-build-dav1d",
                "--jobs",
                "1",
            ],
            root,
            isolated_pkg,
        ),
        (
            "dav1d-install",
            [
                "/usr/bin/meson",
                "install",
                "-C",
                f"{root}/offline-build-dav1d",
            ],
            root,
            isolated_pkg,
        ),
        (
            "libaom-configure",
            [
                "/usr/bin/cmake",
                "../aom-src-1",
                "-G",
                "Ninja",
                *AOM_OPTIONS,
                f"-DCMAKE_INSTALL_PREFIX={root}/stage-aom-8bit",
            ],
            f"{root}/build-aom-8bit",
            isolated_pkg,
        ),
        (
            "libaom-build",
            ["/usr/bin/cmake", "--build", ".", "--parallel", "1"],
            f"{root}/build-aom-8bit",
            isolated_pkg,
        ),
        (
            "libaom-install",
            ["/usr/bin/cmake", "--install", "."],
            f"{root}/build-aom-8bit",
            isolated_pkg,
        ),
        (
            "libavif-decoder-configure",
            [
                "/usr/bin/cmake",
                "-S",
                libavif_source,
                "-B",
                f"{root}/offline-build-libavif",
                "-G",
                "Ninja",
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DCMAKE_INSTALL_PREFIX={root}/offline-stage",
                "-DAVIF_CODEC_DAV1D=SYSTEM",
                "-DAVIF_CODEC_AOM=OFF",
                "-DAVIF_CODEC_AOM_DECODE=OFF",
                "-DAVIF_CODEC_AOM_ENCODE=OFF",
                *LIBAVIF_COMMON_OPTIONS,
            ],
            root,
            decoder_pkg,
        ),
        (
            "libavif-decoder-build",
            [
                "/usr/bin/cmake",
                "--build",
                f"{root}/offline-build-libavif",
                "--parallel",
                "1",
            ],
            root,
            decoder_pkg,
        ),
        (
            "libavif-decoder-install",
            ["/usr/bin/cmake", "--install", f"{root}/offline-build-libavif"],
            root,
            decoder_pkg,
        ),
        (
            "libavif-combined-configure",
            [
                "/usr/bin/cmake",
                "-S",
                "<REPOSITORY_ROOT>/tools/codec-qualification/avif-native-linux",
                "-B",
                f"{root}/wrapper-build-pkg-off",
                "-G",
                "Ninja",
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DBG_LIBAVIF_SOURCE={libavif_source}",
                f"-DBG_AOM_LIBRARY={root}/stage-aom-8bit/lib/libaom.a",
                f"-DBG_AOM_INCLUDE_DIR={root}/stage-aom-8bit/include",
                f"-DBG_DAV1D_LIBRARY={root}/offline-stage/lib/libdav1d.a",
                f"-DBG_DAV1D_INCLUDE_DIR={root}/offline-stage/include",
                f"-DPKG_CONFIG_EXECUTABLE={root}/pkg-config-disabled",
            ],
            root,
            isolated_pkg,
        ),
        (
            "libavif-combined-build",
            [
                "/usr/bin/cmake",
                "--build",
                f"{root}/wrapper-build-pkg-off",
                "--parallel",
                "1",
            ],
            root,
            isolated_pkg,
        ),
        (
            "symbols-dav1d-static",
            [
                "/usr/bin/nm",
                "-g",
                "--defined-only",
                f"{root}/artifacts/dav1d-static/libdav1d.a",
            ],
            root,
            plain,
        ),
        (
            "symbols-libaom-encode-static",
            [
                "/usr/bin/nm",
                "-g",
                "--defined-only",
                f"{root}/artifacts/libaom-encode-static/libaom.a",
            ],
            root,
            plain,
        ),
        (
            "symbols-libavif-decoder-backend-only-diagnostic",
            [
                "/usr/bin/nm",
                "-g",
                "--defined-only",
                f"{root}/artifacts/libavif-decoder-backend-only-diagnostic/libavif.a",
            ],
            root,
            plain,
        ),
        (
            "symbols-libavif-combined-candidate-stack",
            [
                "/usr/bin/nm",
                "-g",
                "--defined-only",
                f"{root}/artifacts/libavif-combined-candidate-stack/libavif.a",
            ],
            root,
            plain,
        ),
        (
            "combined-runtime-probe",
            [f"{root}/artifacts/combined-runtime-probe/codec_probe"],
            root,
            plain,
        ),
        (
            "combined-dynamic-inventory",
            [
                "/usr/bin/readelf",
                "-d",
                f"{root}/artifacts/combined-runtime-probe/codec_probe",
            ],
            root,
            plain,
        ),
    ]
    return [
        {"label": label, "argv": argv, "cwd": cwd, "environment": environment}
        for label, argv, cwd, environment in commands
    ]


EXPECTED_COMMANDS = _expected_commands()


def _validate_command_contract(
    value: Any, run_id: str, sequence: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    label = f"inventory.{run_id}.commands[{sequence - 1}]"
    command = _exact_keys(
        value,
        {
            "ambient_environment_cleared",
            "argv",
            "cwd",
            "environment",
            "exit_code",
            "label",
            "network_namespace",
            "stderr",
            "stdout",
            "virtual_build_root",
        },
        label,
    )
    expected = EXPECTED_COMMANDS[sequence - 1]
    envelope = {
        "ambient_environment_cleared": True,
        "argv": expected["argv"],
        "cwd": expected["cwd"],
        "environment": expected["environment"],
        "exit_code": 0,
        "label": expected["label"],
        "network_namespace": "bubblewrap-unshare-net",
        "virtual_build_root": "<SANDBOX_BUILD_ROOT>",
    }
    observed_envelope = {key: command[key] for key in envelope}
    _expect_json(observed_envelope, envelope, f"{label} execution envelope")
    stdout_path = f"{run_id}/logs/{sequence:02d}-{expected['label']}.stdout.log"
    stderr_path = f"{run_id}/logs/{sequence:02d}-{expected['label']}.stderr.log"
    stdout = _identity(
        command["stdout"],
        f"{label}.stdout",
        maximum=MAX_LOG_BYTES,
        expected_path=stdout_path,
    )
    stderr = _identity(
        command["stderr"],
        f"{label}.stderr",
        maximum=MAX_LOG_BYTES,
        expected_path=stderr_path,
    )
    return stdout, stderr


_NM_ADDRESS = re.compile(r"^[0-9A-Fa-f]+$")
_NM_MEMBER_HEADER = re.compile(r"^[^\s:]+\.(?:o|obj):$")
_NM_STRONG_DEFINED_TYPES = frozenset({"B", "D", "R", "T"})
_NM_REJECTED_TYPES = frozenset({"U", "V", "W", "v", "w"})


def _symbol_facts(data: bytes, label: str) -> tuple[set[str], set[str]]:
    try:
        output = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SourceBuildValidationError(f"{label} is not UTF-8: {error}") from error
    defined: set[str] = set()
    mentioned: set[str] = set()
    invalid: list[str] = []
    for line_number, raw_line in enumerate(output.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if _NM_MEMBER_HEADER.fullmatch(line) is not None:
            continue
        fields = line.split()
        if len(fields) == 3:
            address, symbol_type, name = fields
            if _NM_ADDRESS.fullmatch(address) is None:
                invalid.append(f"line {line_number}: invalid address")
                continue
        elif len(fields) == 2:
            symbol_type, name = fields
        else:
            invalid.append(f"line {line_number}: malformed nm record")
            continue
        if len(symbol_type) != 1 or not symbol_type.isascii():
            invalid.append(f"line {line_number}: invalid symbol type")
            continue
        mentioned.add(name)
        if symbol_type in _NM_STRONG_DEFINED_TYPES and len(fields) == 3:
            defined.add(name)
        elif symbol_type in _NM_REJECTED_TYPES:
            invalid.append(
                f"line {line_number}: undefined or weak symbol type {symbol_type!r}"
            )
        else:
            invalid.append(
                f"line {line_number}: unsupported symbol type {symbol_type!r}"
            )
    if invalid:
        raise SourceBuildValidationError(
            f"{label} contains invalid nm output: {invalid[:8]}"
        )
    return defined, mentioned


def _readelf_needed(data: bytes, label: str) -> list[str]:
    try:
        output = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SourceBuildValidationError(f"{label} is not UTF-8: {error}") from error
    return sorted(
        line.split("[", 1)[1].split("]", 1)[0]
        for line in output.splitlines()
        if "(NEEDED)" in line and "[" in line and "]" in line
    )


def _validate_observation_logs(logs: Mapping[str, bytes], label: str) -> None:
    """Cross-check the recorded symbol/runtime summaries against their raw logs."""

    for artifact_id in STATIC_ARTIFACT_ORDER:
        log_label = f"symbols-{artifact_id}"
        defined, mentioned = _symbol_facts(
            logs[f"{log_label}.stdout"], f"{label}.{log_label}"
        )
        contract = ARTIFACTS[artifact_id]
        missing = sorted(set(contract["required"]) - defined)
        forbidden = sorted(set(contract["forbidden"]) & mentioned)
        if missing or forbidden:
            raise SourceBuildValidationError(
                f"{label}.{log_label} violates symbol facts: "
                f"missing={missing}, forbidden_present={forbidden}"
            )
        if logs[f"{log_label}.stderr"]:
            raise SourceBuildValidationError(f"{label}.{log_label} wrote stderr")

    expected_probe = ("\n".join(RUNTIME_PROBE_LINES) + "\n").encode("utf-8")
    if logs["combined-runtime-probe.stdout"] != expected_probe:
        raise SourceBuildValidationError(f"{label} runtime-probe log drifted")
    if logs["combined-runtime-probe.stderr"]:
        raise SourceBuildValidationError(f"{label} runtime probe wrote stderr")
    if (
        _readelf_needed(
            logs["combined-dynamic-inventory.stdout"],
            f"{label}.combined-dynamic-inventory",
        )
        != DYNAMIC_DEPENDENCIES
    ):
        raise SourceBuildValidationError(f"{label} dynamic-dependency log drifted")
    if logs["combined-dynamic-inventory.stderr"]:
        raise SourceBuildValidationError(f"{label} dynamic inventory wrote stderr")


def _expected_symbol_contracts() -> dict[str, Any]:
    return {
        artifact_id: {
            "forbidden_absent": ARTIFACTS[artifact_id]["forbidden"],
            "required_present": ARTIFACTS[artifact_id]["required"],
        }
        for artifact_id in STATIC_ARTIFACT_ORDER
    }


def _validate_artifact(
    value: Any, reader: _BundleReader, run_id: str, artifact_id: str
) -> bytes:
    label = f"inventory.{run_id}.artifacts.{artifact_id}"
    artifact = _exact_keys(
        value, {"artifact_id", "path", "scope", "sha256", "size_bytes"}, label
    )
    contract = ARTIFACTS[artifact_id]
    expected_path = (
        f"{run_id}/artifacts/{artifact_id}/{contract['filename']}"
    )
    expected = {
        "artifact_id": artifact_id,
        "path": expected_path,
        "scope": contract["scope"],
        "sha256": contract["sha256"],
        "size_bytes": contract["size_bytes"],
    }
    _expect_json(artifact, expected, label)
    _identity(
        {key: artifact[key] for key in ("path", "sha256", "size_bytes")},
        label,
        maximum=MAX_ARTIFACT_BYTES,
        expected_path=expected_path,
    )
    expected_mode = 0o500 if artifact_id == "combined-runtime-probe" else None
    data = _read_bundle_identity(
        reader,
        artifact,
        label,
        maximum=MAX_ARTIFACT_BYTES,
        expected_mode=expected_mode,
    )
    if artifact_id == "combined-runtime-probe":
        if data[:7] != b"\x7fELF\x02\x01\x01" or data[18:20] != b">\x00":
            raise SourceBuildValidationError(
                f"{label} is not a Linux x86_64 ELF64 runtime probe"
            )
    elif not data.startswith(b"!<arch>\n"):
        raise SourceBuildValidationError(f"{label} is not a static archive")
    return data


def _validate_run(
    value: Any,
    reader: _BundleReader,
    run_number: int,
    log_budget: _LogBudget,
) -> dict[str, bytes]:
    run_id = f"clean-{run_number}"
    label = f"inventory.{run_id}"
    run = _exact_keys(
        value,
        {
            "artifacts",
            "combined_dynamic_dependencies",
            "combined_runtime_probe",
            "commands",
            "fresh_source_extractions",
            "run_id",
            "symbol_contracts",
        },
        label,
    )
    if run["run_id"] != run_id or run["fresh_source_extractions"] is not True:
        raise SourceBuildValidationError(f"{label} is not the required fresh clean run")
    _expect_json(
        run["combined_runtime_probe"], RUNTIME_PROBE_LINES, f"{label}.runtime_probe"
    )
    _expect_json(
        run["combined_dynamic_dependencies"],
        DYNAMIC_DEPENDENCIES,
        f"{label}.dynamic_dependencies",
    )
    _expect_json(
        run["symbol_contracts"],
        _expected_symbol_contracts(),
        f"{label}.symbol_contracts",
    )

    artifacts = run["artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) != len(ARTIFACT_ORDER):
        raise SourceBuildValidationError(f"{label}.artifacts must contain five records")
    artifact_bytes: dict[str, bytes] = {}
    for artifact_id, raw in zip(ARTIFACT_ORDER, artifacts, strict=True):
        artifact_bytes[artifact_id] = _validate_artifact(
            raw, reader, run_id, artifact_id
        )

    commands = run["commands"]
    if not isinstance(commands, list) or len(commands) != len(COMMAND_LABELS):
        raise SourceBuildValidationError(f"{label}.commands must contain exactly 17 records")
    logs: dict[str, bytes] = {}
    observation_labels = {
        *(f"symbols-{artifact_id}" for artifact_id in STATIC_ARTIFACT_ORDER),
        "combined-runtime-probe",
        "combined-dynamic-inventory",
    }
    for sequence, command in enumerate(commands, start=1):
        stdout, stderr = _validate_command_contract(command, run_id, sequence)
        log_budget.account(stdout, f"{label}.commands[{sequence - 1}].stdout")
        log_budget.account(stderr, f"{label}.commands[{sequence - 1}].stderr")
        stdout_bytes = _read_bundle_identity(
            reader, stdout, f"{label}.{stdout['path']}", maximum=MAX_LOG_BYTES
        )
        stderr_bytes = _read_bundle_identity(
            reader, stderr, f"{label}.{stderr['path']}", maximum=MAX_LOG_BYTES
        )
        command_label = COMMAND_LABELS[sequence - 1]
        if command_label in observation_labels:
            logs[f"{command_label}.stdout"] = stdout_bytes
            logs[f"{command_label}.stderr"] = stderr_bytes

    _validate_observation_logs(logs, label)
    return artifact_bytes


def _require_cross_run_artifacts(
    first: Mapping[str, bytes], second: Mapping[str, bytes]
) -> None:
    if set(first) != set(ARTIFACT_ORDER) or set(second) != set(ARTIFACT_ORDER):
        raise SourceBuildValidationError(
            "cross-run artifact comparison must cover the exact artifact set"
        )
    for artifact_id in ARTIFACT_ORDER:
        if first[artifact_id] != second[artifact_id]:
            raise SourceBuildValidationError(
                f"cross-run artifact bytes differ for {artifact_id}"
            )


def _validate_inventory(
    value: Any,
    reader: _BundleReader,
    expected_candidate: Mapping[str, Any],
) -> None:
    inventory = _exact_keys(
        value,
        {
            "candidate",
            "inventory_id",
            "path_normalization",
            "promotion_eligible",
            "qualification_only",
            "reproducibility",
            "runs",
            "schema_version",
            "scope",
            "target",
        },
        "native inventory",
    )
    if inventory["schema_version"] != 3 or inventory["inventory_id"] != INVENTORY_ID:
        raise SourceBuildValidationError("native inventory schema or identifier drifted")
    if inventory["qualification_only"] is not True or inventory["promotion_eligible"] is not False:
        raise SourceBuildValidationError("native inventory must remain qualification-only")
    if inventory["target"] != TARGET:
        raise SourceBuildValidationError("native inventory target drifted")
    _expect_json(inventory["candidate"], expected_candidate, "native inventory candidate")
    _expect_json(
        inventory["path_normalization"], PATH_NORMALIZATION, "inventory path normalization"
    )
    _expect_json(inventory["reproducibility"], REPRODUCIBILITY, "inventory reproducibility")
    _expect_json(
        inventory["scope"],
        {
            "combined_candidate_native_stack": [
                "dav1d-static",
                "libaom-encode-static",
                "libavif-combined-candidate-stack",
            ],
            "decoder_backend_only_diagnostic": [
                "dav1d-static",
                "libavif-decoder-backend-only-diagnostic",
            ],
            "combined_candidate_runtime_probe": ["combined-runtime-probe"],
            "decoder_only_has_candidate_parity_bridge": False,
        },
        "inventory scope",
    )
    runs = inventory["runs"]
    if not isinstance(runs, list) or len(runs) != 2:
        raise SourceBuildValidationError("native inventory must contain exactly two runs")
    log_budget = _LogBudget()
    first_artifacts = _validate_run(runs[0], reader, 1, log_budget)
    second_artifacts = _validate_run(runs[1], reader, 2, log_budget)
    _require_cross_run_artifacts(first_artifacts, second_artifacts)


def _validate_sources(
    value: Any, reader: _BundleReader, candidate: Mapping[str, Any]
) -> None:
    if not isinstance(value, list) or len(value) != 3:
        raise SourceBuildValidationError("report.sources must contain exactly three snapshots")
    components = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    expected_ids = ["dav1d", "libaom", "libavif"]
    for component_id, source in zip(expected_ids, value, strict=True):
        label = f"report.sources.{component_id}"
        source = _exact_keys(
            source,
            {
                "component_id",
                "fsynced_no_follow_snapshot",
                "path",
                "sha256",
                "size_bytes",
                "snapshot_used_for_every_extraction",
                "source_path_recorded",
                "version",
            },
            label,
        )
        component = components[component_id]
        archive = component["source_archive"]
        expected = {
            "component_id": component_id,
            "fsynced_no_follow_snapshot": True,
            "path": f"inputs/{component_id}.{archive['sha256']}.source-archive",
            "sha256": archive["sha256"],
            "size_bytes": archive["size_bytes"],
            "snapshot_used_for_every_extraction": True,
            "source_path_recorded": False,
            "version": component["version"],
        }
        _expect_json(source, expected, label)
        _identity(
            {key: source[key] for key in ("path", "sha256", "size_bytes")},
            label,
            maximum=MAX_SOURCE_BYTES,
            expected_path=expected["path"],
        )
        _read_bundle_identity(
            reader, source, label, maximum=MAX_SOURCE_BYTES, minimum=1
        )


def _validate_report_contract(
    report: Any,
    reader: _BundleReader,
    candidate: Mapping[str, Any],
    expected_candidate: Mapping[str, Any],
) -> dict[str, Any]:
    report = _exact_keys(
        report,
        {
            "candidate",
            "claims",
            "native_inventory",
            "network_policy",
            "path_normalization",
            "producer",
            "promotion_eligible",
            "qualification_only",
            "report_id",
            "reproducibility",
            "schema_version",
            "source_snapshot_policy",
            "sources",
            "toolchain",
        },
        "source-build report",
    )
    if report["schema_version"] != 4 or report["report_id"] != REPORT_ID:
        raise SourceBuildValidationError("source-build report schema or identifier drifted")
    if report["qualification_only"] is not True or report["promotion_eligible"] is not False:
        raise SourceBuildValidationError("source-build report must remain qualification-only")
    _expect_json(report["candidate"], expected_candidate, "report candidate binding")
    _expect_json(
        report["claims"],
        {
            "all_release_targets_reproduced": False,
            "candidate_promotion_claim": False,
            "combined_runtime_probe_aom_encode_dav1d_decode_succeeded": True,
            "combined_runtime_probe_executable_bound": True,
            "decoder_only_artifact_is_exact_candidate_runtime": False,
            "linux_x64_same_host_path_normalized_two_clean_build_identity_matched": True,
            "path_independent_reproducibility": False,
        },
        "report non-promotion claims",
    )
    _expect_json(report["reproducibility"], REPRODUCIBILITY, "report reproducibility")
    _expect_json(
        report["path_normalization"], PATH_NORMALIZATION, "report path normalization"
    )
    _expect_json(
        report["network_policy"],
        {
            "build_commands_in_new_network_namespace": True,
            "cmake_fetchcontent_fully_disconnected": True,
            "driver_fetches": False,
            "host_pkg_config_disabled_or_isolated": True,
            "mechanism": "bubblewrap-0.11.2-unshare-net",
            "meson_wrap_mode": "nodownload",
        },
        "report network policy",
    )
    _expect_json(
        report["source_snapshot_policy"],
        {
            "extraction_uses_verified_in_memory_snapshot_bytes": True,
            "originals_opened_no_follow": True,
            "snapshots_fsynced_before_use": True,
            "source_fstat_checked_before_and_after_copy": True,
        },
        "report source snapshot policy",
    )
    _validate_producer(report["producer"])
    _validate_toolchain(report["toolchain"])
    _validate_sources(report["sources"], reader, candidate)
    inventory_identity = _identity(
        report["native_inventory"],
        "report.native_inventory",
        maximum=MAX_INVENTORY_BYTES,
    )
    match = _INVENTORY_NAME.fullmatch(PurePosixPath(inventory_identity["path"]).name)
    if match is None or match.group(1) != inventory_identity["sha256"]:
        raise SourceBuildValidationError(
            "native inventory filename must contain its exact recorded SHA-256"
        )
    if PurePosixPath(inventory_identity["path"]).parent.as_posix() != "evidence":
        raise SourceBuildValidationError("native inventory must be directly under evidence/")
    inventory_bytes = _read_bundle_identity(
        reader,
        inventory_identity,
        "report-bound native inventory",
        maximum=MAX_INVENTORY_BYTES,
        minimum=1,
    )
    inventory = decode_canonical_json(inventory_bytes, "native inventory")
    _validate_inventory(inventory, reader, expected_candidate)
    return inventory


def validate_source_build_payload_v1(
    report_path: Path, bundle_root: Path
) -> ValidatedSourceBuildPayloadV1:
    """Validate raw v4 bytes and return the first path-free subordinate payload."""

    root = _canonical_absolute(bundle_root, "bundle root", directory=True)
    repository = REPOSITORY_ROOT.resolve(strict=True)
    if _inside(root, repository) or _inside(repository, root):
        raise SourceBuildValidationError(
            "bundle root must be external to and must not contain the repository"
        )
    report_raw = str(report_path)
    if (
        not report_raw
        or "\x00" in report_raw
        or not os.path.isabs(report_raw)
        or os.path.normpath(report_raw) != report_raw
    ):
        raise SourceBuildValidationError(
            "source-build report must be an absolute, lexically canonical path"
        )
    if report_path.parent != root / "evidence":
        raise SourceBuildValidationError(
            "source-build report must be directly under the explicit bundle evidence directory"
        )
    report_name = _REPORT_NAME.fullmatch(report_path.name)
    if report_name is None:
        raise SourceBuildValidationError(
            "source-build report filename must be source-build-report.<sha256>.json"
        )
    report_digest = report_name.group(1)
    report_relative = f"evidence/{report_path.name}"
    with _BundleReader(root) as reader:
        report_bytes = reader.read(
            report_relative,
            "source-build report",
            maximum=MAX_REPORT_BYTES,
            minimum=1,
            expected_sha256=report_digest,
        )
        report = decode_canonical_json(report_bytes, "source-build report")
        candidate, registry_identity = _load_current_candidate()
        expected_candidate = _expected_candidate_binding(candidate, registry_identity)
        inventory = _validate_report_contract(
            report, reader, candidate, expected_candidate
        )
    inventory_identity = report["native_inventory"]
    return ValidatedSourceBuildPayloadV1(
        registry_id=validate_registry.REGISTRY_ID,
        registry_sha256=registry_identity["sha256"],
        registry_size_bytes=registry_identity["size_bytes"],
        candidate_id=candidate["candidate_id"],
        candidate_record_sha256=candidate["record_sha256"],
        target=TARGET,
        report_id=report["report_id"],
        report_schema_version=report["schema_version"],
        report_sha256=report_digest,
        report_size_bytes=len(report_bytes),
        inventory_id=inventory["inventory_id"],
        inventory_schema_version=inventory["schema_version"],
        inventory_sha256=inventory_identity["sha256"],
        inventory_size_bytes=inventory_identity["size_bytes"],
        clean_runs=2,
        commands=34,
        artifacts=10,
        source_snapshots=3,
        runtime_probe_sha256=ARTIFACTS["combined-runtime-probe"]["sha256"],
        runtime_probe_size_bytes=ARTIFACTS["combined-runtime-probe"]["size_bytes"],
        runtime_probe_roundtrip_contract=RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
        validated_negative_claims=VALIDATED_NEGATIVE_CLAIMS,
    )


def validate_source_build(report_path: Path, bundle_root: Path) -> dict[str, int]:
    """Compatibility API retained for the existing standalone CLI and tests."""

    return validate_source_build_payload_v1(report_path, bundle_root).summary()


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument(
        "--bundle-root",
        required=True,
        type=Path,
        help="explicit repository-external root that contains evidence/, inputs/, and clean-*",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        summary = validate_source_build(arguments.report, arguments.bundle_root)
    except SourceBuildValidationError as error:
        print(f"AVIF source-build evidence validation failed: {error}", file=sys.stderr)
        return 1
    print(
        "valid qualification-only AVIF Linux x64 source-build bundle: "
        f"{summary['clean_runs']} clean runs, {summary['commands']} isolated commands, "
        f"{summary['artifacts']} bound artifacts, "
        f"{summary['source_snapshots']} source snapshots; promotion_eligible=false; "
        "registry promotion bridge remains pending"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
