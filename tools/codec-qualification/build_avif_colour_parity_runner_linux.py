#!/usr/bin/env python3
"""Build the exhaustive AVIF colour-parity harness twice under sealed inputs.

This producer is qualification-only.  It has no production codec dependency and
cannot create a fixture, receipt, or promotion result.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import build_libgav1_independent_runner_linux as common


BuildError = common.BuildError
SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
SHARED_HELPER_PATH = (
    REPOSITORY_ROOT
    / "tools/codec-qualification/build_libgav1_independent_runner_linux.py"
)
TARGET = "x86_64-unknown-linux-gnu"
REPORT_ID = "bgd-avif-colour-parity-runner-build-linux-x64-v1"
REPORT_SCHEMA_VERSION = 1
HARNESS_BINARY = "bg-avif-colour-parity"
CANDIDATE_REPORT_NAME = (
    "source-build-report."
    "8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95.json"
)
CANDIDATE_REPORT_SHA256 = "8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95"
CANDIDATE_REPORT_SIZE_BYTES = 15_940
LIBGAV1_REPORT_NAME = common.SOURCE_REPORT_NAME
VIRTUAL_OUTPUT_ROOT = Path("/tmp/bg-avif-colour-parity-runner-output")
VIRTUAL_RUN_ROOT = Path("/tmp/bg-avif-colour-parity-runner")
VIRTUAL_CANDIDATE_ROOT = Path("/opt/bgd-avif-candidate-source-build")
VIRTUAL_LIBGAV1_ROOT = Path("/opt/bgd-libgav1-source-build")
VIRTUAL_VENDOR_ROOT = Path("/opt/bgd-cargo-vendor")
VIRTUAL_TOOLCHAIN_ROOT = Path("/opt/bgd-rust-toolchain")
VIRTUAL_REGISTRY_ROOT = Path("/opt/bgd-cargo-home/registry")
HARNESS_MANIFEST = Path("tools/codec-probes/avif-colour-parity/Cargo.toml")
SOURCE_FILES = (
    "tools/codec-probes/avif-colour-parity/Cargo.toml",
    "tools/codec-probes/avif-colour-parity/Cargo.lock",
    "tools/codec-probes/avif-colour-parity/src/main.rs",
    "tools/codec-probes/avif-libavif-aom/Cargo.toml",
    "tools/codec-probes/avif-libavif-aom/Cargo.lock",
    "tools/codec-probes/avif-libavif-aom/build.rs",
    "tools/codec-probes/avif-libavif-aom/native/avif_encode_shim.c",
    "tools/codec-probes/avif-libavif-aom/native/avif_encode_shim.h",
    "tools/codec-probes/avif-libavif-aom/src/lib.rs",
    "tools/codec-probes/avif-libgav1/Cargo.toml",
    "tools/codec-probes/avif-libgav1/Cargo.lock",
    "tools/codec-probes/avif-libgav1/build.rs",
    "tools/codec-probes/avif-libgav1/native/libgav1_shim.c",
    "tools/codec-probes/avif-libgav1/native/libgav1_shim.h",
    "tools/codec-probes/avif-libgav1/src/lib.rs",
)
CANDIDATE_ARTIFACTS = {
    "aom_static": (
        "clean-1/artifacts/libaom-encode-static/libaom.a",
        "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4",
        7_372_012,
    ),
    "libavif_static": (
        "clean-1/artifacts/libavif-combined-candidate-stack/libavif.a",
        "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7",
        468_228,
    ),
    "dav1d_static": (
        "clean-1/artifacts/dav1d-static/libdav1d.a",
        "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5",
        2_036_884,
    ),
}
CANDIDATE_HEADERS = {
    "libavif_header": (
        "clean-1/offline-stage/include/avif/avif.h",
        "43ec2563fcc739a4d5ca18e22f74bc15e76a11f8c9a82bd7e1ee572bff7afc04",
        91_559,
    ),
    "aom_codec_header": (
        "clean-1/stage-aom-8bit/include/aom/aom_codec.h",
        "2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82",
        21_326,
    ),
    "aom_image_header": (
        "clean-1/stage-aom-8bit/include/aom/aom_image.h",
        "3780cbb28a68b78d78643ea15b217f86f2c87647d78c644ebeedc105d8c77cf5",
        22_987,
    ),
    "aom_integer_header": (
        "clean-1/stage-aom-8bit/include/aom/aom_integer.h",
        "9af5a90e9cfd1290e2b763647efc7abdb1ad3113382986fcfa300f23176bb106",
        2_166,
    ),
}
REQUIRED_DEFINED_SYMBOLS = ("avifImageYUVToRGB", "aom_codec_encode", "dav1d_open")


def _canonical_json(payload: Any) -> bytes:
    return common._canonical_json(payload)


def _inside(path: Path, root: Path) -> bool:
    return common._inside(path, root)


def _canonical_file_under(root: Path, relative: str, label: str) -> Path:
    path = root / relative
    try:
        if path.resolve(strict=True) != path:
            raise BuildError(f"{label} must not contain symlinked path components")
    except OSError as error:
        raise BuildError(f"cannot resolve {label}: {error}") from error
    return path


def _expected_identity(root: Path, name: str, contract: tuple[str, str, int]) -> dict[str, Any]:
    relative, expected_sha256, expected_size = contract
    identity = common.file_identity(_canonical_file_under(root, relative, name), relative_to=root)
    if identity["sha256"] != expected_sha256 or identity["size_bytes"] != expected_size:
        raise BuildError(f"{name} identity mismatch")
    return identity


def _require_directory_under(root: Path, relative: str, label: str) -> Path:
    path = root / relative
    try:
        if path.resolve(strict=True) != path:
            raise BuildError(f"{label} must not contain symlinked path components")
    except OSError as error:
        raise BuildError(f"cannot resolve {label}: {error}") from error
    common._require_directory(path, label)
    return path


def validate_candidate_source_build_root(
    raw: str, *, output_root: Path | None = None
) -> dict[str, Any]:
    root = common._external_directory(raw, "candidate source-build root", output_root=output_root)
    report = _canonical_file_under(root, f"evidence/{CANDIDATE_REPORT_NAME}", "candidate source-build report")
    report_identity = common.file_identity(report, relative_to=root)
    if (
        report_identity["sha256"] != CANDIDATE_REPORT_SHA256
        or report_identity["size_bytes"] != CANDIDATE_REPORT_SIZE_BYTES
    ):
        raise BuildError("sealed candidate source-build report identity mismatch")
    try:
        report_value = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise BuildError(f"cannot parse sealed candidate source-build report: {error}") from error
    claims = report_value.get("claims") if isinstance(report_value, dict) else None
    if (
        not isinstance(report_value, dict)
        or report_value.get("report_id") != "bgd-avif-source-build-linux-x64-v4"
        or report_value.get("qualification_only") is not True
        or report_value.get("promotion_eligible") is not False
        or not isinstance(claims, dict)
        or claims.get("linux_x64_same_host_path_normalized_two_clean_build_identity_matched")
        is not True
        or claims.get("candidate_promotion_claim") is not False
    ):
        raise BuildError("sealed candidate source-build report contract mismatch")
    artifacts = {
        name: _expected_identity(root, name, contract)
        for name, contract in CANDIDATE_ARTIFACTS.items()
    }
    headers = {
        name: _expected_identity(root, name, contract)
        for name, contract in CANDIDATE_HEADERS.items()
    }
    _require_directory_under(root, "clean-1/offline-stage/include", "candidate libavif include root")
    _require_directory_under(root, "clean-1/stage-aom-8bit/include", "candidate AOM include root")
    return {"report": report_identity, "artifacts": artifacts, "headers": headers}


def _source_identities() -> list[dict[str, Any]]:
    return [
        common.file_identity(REPOSITORY_ROOT / relative, relative_to=REPOSITORY_ROOT)
        for relative in SOURCE_FILES
    ]


def snapshot_sources(output_root: Path) -> list[dict[str, Any]]:
    destination_root = output_root / "sources"
    bindings: list[dict[str, Any]] = []
    for relative in SOURCE_FILES:
        identity = common._copy_regular_checked(
            REPOSITORY_ROOT / relative, destination_root / relative
        )
        bindings.append(
            {
                "path": relative,
                "sha256": identity["sha256"],
                "size_bytes": identity["size_bytes"],
            }
        )
    common._fsync_directory(destination_root)
    return bindings


def _copy_sources(snapshot_root: Path, destination_root: Path) -> None:
    for relative in SOURCE_FILES:
        common._copy_regular_checked(snapshot_root / relative, destination_root / relative)
    common._fsync_directory(destination_root)


class ParitySandboxRunner(common.SandboxRunner):
    """The existing bounded command runner with both native roots mounted."""

    def __init__(
        self,
        *,
        output_root: Path,
        actual_run_root: Path,
        candidate_root: Path,
        libgav1_root: Path,
        vendor_root: Path,
        toolchain: common.Toolchain,
        budget: common.LogBudget,
    ) -> None:
        super().__init__(
            output_root=output_root,
            actual_run_root=actual_run_root,
            source_build_root=candidate_root,
            vendor_root=vendor_root,
            toolchain=toolchain,
            budget=budget,
        )
        self.candidate_root = candidate_root
        self.libgav1_root = libgav1_root

    def _command(
        self, argv: Sequence[str], *, cwd: Path, environment: Mapping[str, str]
    ) -> tuple[list[str], list[str], str]:
        sandbox_cwd = str(VIRTUAL_RUN_ROOT / cwd.relative_to(self.actual_run_root))
        command = [
            "/usr/bin/bwrap",
            "--die-with-parent",
            "--unshare-net",
            "--ro-bind",
            "/",
            "/",
            "--tmpfs",
            "/tmp",
            "--tmpfs",
            "/opt",
            "--bind",
            str(self.actual_run_root),
            str(VIRTUAL_RUN_ROOT),
            "--ro-bind",
            str(self.candidate_root),
            str(VIRTUAL_CANDIDATE_ROOT),
            "--ro-bind",
            str(self.libgav1_root),
            str(VIRTUAL_LIBGAV1_ROOT),
            "--ro-bind",
            str(self.vendor_root),
            str(VIRTUAL_VENDOR_ROOT),
            "--ro-bind",
            str(self.toolchain.root),
            str(VIRTUAL_TOOLCHAIN_ROOT),
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--clearenv",
            "--chdir",
            sandbox_cwd,
        ]
        for key, value in sorted(environment.items()):
            command.extend(("--setenv", key, value))
        sandbox_argv = list(argv)
        command.extend(("--", "/usr/bin/setpriv", "--no-new-privs", "--", *sandbox_argv))
        return command, sandbox_argv, sandbox_cwd


def _vendor_source(
    output_root: Path,
    registry: Path,
    toolchain: common.Toolchain,
    budget: common.LogBudget,
) -> dict[str, Any]:
    source_root = output_root / "sources" / "tools/codec-probes/avif-colour-parity"
    vendor_root = output_root / "vendor"
    logs = output_root / "vendor-logs"
    logs.mkdir(mode=0o700)
    stdout_path = logs / "01-cargo-vendor.stdout.log"
    stderr_path = logs / "01-cargo-vendor.stderr.log"
    environment = {
        **common.BASE_ENVIRONMENT,
        "PATH": f"{VIRTUAL_TOOLCHAIN_ROOT}/bin:/usr/bin:/bin",
        "CARGO_HOME": "/opt/bgd-cargo-home",
        "CARGO_NET_OFFLINE": "true",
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
        "--tmpfs",
        "/opt",
        "--bind",
        str(output_root),
        str(VIRTUAL_OUTPUT_ROOT),
        "--dir",
        "/opt/bgd-cargo-home",
        "--ro-bind",
        str(registry),
        str(VIRTUAL_REGISTRY_ROOT),
        "--ro-bind",
        str(toolchain.root),
        str(VIRTUAL_TOOLCHAIN_ROOT),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--clearenv",
        "--chdir",
        str(VIRTUAL_OUTPUT_ROOT / "sources/tools/codec-probes/avif-colour-parity"),
    ]
    for key, value in sorted(environment.items()):
        command.extend(("--setenv", key, value))
    argv = [
        str(VIRTUAL_TOOLCHAIN_ROOT / "bin/cargo"),
        "vendor",
        "--locked",
        "--offline",
        "--versioned-dirs",
        "--manifest-path",
        str(VIRTUAL_OUTPUT_ROOT / "sources" / HARNESS_MANIFEST),
        str(VIRTUAL_OUTPUT_ROOT / "vendor"),
    ]
    command.extend(("--", "/usr/bin/setpriv", "--no-new-privs", "--", *argv))
    helper = common.SandboxRunner(
        output_root=output_root,
        actual_run_root=output_root,
        source_build_root=output_root,
        vendor_root=output_root,
        toolchain=toolchain,
        budget=budget,
    )
    try:
        with stdout_path.open("xb", buffering=0) as stdout, stderr_path.open(
            "xb", buffering=0
        ) as stderr:
            exit_code = helper._execute("cargo-vendor", command, stdout, stderr)
            os.fsync(stdout.fileno())
            os.fsync(stderr.fileno())
    except OSError as error:
        raise BuildError(f"cannot persist cargo-vendor logs: {error}") from error
    record = {
        "label": "cargo-vendor",
        "argv": argv,
        "cwd": str(VIRTUAL_OUTPUT_ROOT / "sources/tools/codec-probes/avif-colour-parity"),
        "environment": dict(sorted(environment.items())),
        "network_namespace": "bubblewrap-unshare-net",
        "no_new_privs": True,
        "ambient_environment_cleared": True,
        "exit_code": exit_code,
        "stdout": common.file_identity(stdout_path, relative_to=output_root),
        "stderr": common.file_identity(stderr_path, relative_to=output_root),
    }
    if exit_code != 0:
        raise BuildError(f"cargo-vendor failed with exit code {exit_code}")
    packages = common.validate_vendor_tree(vendor_root, source_root / "Cargo.lock")
    common.make_read_only(vendor_root)
    return {"command": record, "packages": packages}


def _native_environment() -> dict[str, str]:
    return {
        **common.BASE_ENVIRONMENT,
        "PATH": f"{VIRTUAL_TOOLCHAIN_ROOT}/bin:/usr/bin:/bin",
        "CARGO_HOME": str(VIRTUAL_RUN_ROOT / "cargo-home"),
        "CARGO_TARGET_DIR": str(VIRTUAL_RUN_ROOT / "target"),
        "CARGO_NET_OFFLINE": "true",
        "BG_DESTROYER_AVIF_AOM_NATIVE": "qualification-only",
        "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR": str(
            VIRTUAL_CANDIDATE_ROOT / "clean-1/stage-aom-8bit/include"
        ),
        "BG_DESTROYER_AVIF_AOM_STATIC": str(
            VIRTUAL_CANDIDATE_ROOT / "clean-1/artifacts/libaom-encode-static/libaom.a"
        ),
        "BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR": str(
            VIRTUAL_CANDIDATE_ROOT / "clean-1/offline-stage/include"
        ),
        "BG_DESTROYER_AVIF_LIBAVIF_STATIC": str(
            VIRTUAL_CANDIDATE_ROOT
            / "clean-1/artifacts/libavif-combined-candidate-stack/libavif.a"
        ),
        "BG_DESTROYER_AVIF_DAV1D_STATIC": str(
            VIRTUAL_CANDIDATE_ROOT / "clean-1/artifacts/dav1d-static/libdav1d.a"
        ),
        "BG_DESTROYER_AVIF_AOM_CC": "/usr/bin/gcc",
        "BG_DESTROYER_AVIF_AOM_AR": "/usr/bin/ar",
        "BG_DESTROYER_AVIF_AOM_RANLIB": "/usr/bin/ranlib",
        "BG_DESTROYER_AVIF_LIBGAV1_NATIVE": "qualification-only",
        "BG_DESTROYER_AVIF_LIBGAV1_REPORT": str(
            VIRTUAL_LIBGAV1_ROOT / "evidence" / LIBGAV1_REPORT_NAME
        ),
        "BG_DESTROYER_AVIF_LIBGAV1_STATIC": str(
            VIRTUAL_LIBGAV1_ROOT / "clean-1/artifacts/libgav1-static/libgav1.a"
        ),
        "BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR": str(
            VIRTUAL_LIBGAV1_ROOT / "clean-1/artifacts/libgav1-public-headers"
        ),
        "BG_DESTROYER_AVIF_LIBGAV1_CC": "/usr/bin/gcc",
        "BG_DESTROYER_AVIF_LIBGAV1_AR": "/usr/bin/ar",
        "BG_DESTROYER_AVIF_LIBGAV1_RANLIB": "/usr/bin/ranlib",
    }


def _symbol_inventory(defined: str, undefined_dynamic: str) -> dict[str, Any]:
    defined_symbols: dict[str, bool] = {}
    for symbol in REQUIRED_DEFINED_SYMBOLS:
        found = re.search(rf"\s[BTt]\s+{re.escape(symbol)}$", defined, re.MULTILINE)
        if found is None:
            raise BuildError(f"harness does not define required native symbol {symbol}")
        defined_symbols[symbol] = True
    forbidden = ("avif", "aom", "dav1d", "gav1", "heif")
    exposed = sorted(
        token for token in forbidden if token in undefined_dynamic.lower()
    )
    if exposed:
        raise BuildError(
            f"harness dynamically leaves codec symbols unresolved: {exposed}"
        )
    return {
        "required_defined_symbols": defined_symbols,
        "forbidden_dynamic_codec_tokens": [],
    }


def _copy_artifact(
    source: Path, destination: Path, *, relative_to: Path
) -> dict[str, Any]:
    identity = common._copy_regular_checked(source, destination)
    try:
        destination.chmod(0o500)
    except OSError as error:
        raise BuildError(f"cannot mark copied harness executable: {error}") from error
    if common.file_identity(destination) != identity:
        raise BuildError("copied harness identity changed while setting executable mode")
    try:
        mode = stat.S_IMODE(destination.lstat().st_mode)
    except OSError as error:
        raise BuildError(f"cannot stat copied harness executable: {error}") from error
    if mode != 0o500:
        raise BuildError("copied harness executable mode is not 0500")
    return {
        "path": destination.relative_to(relative_to).as_posix(),
        "sha256": identity["sha256"],
        "size_bytes": identity["size_bytes"],
        "mode": "0500",
    }


def _build_clean_run(
    output_root: Path,
    number: int,
    candidate_root: Path,
    libgav1_root: Path,
    vendor_root: Path,
    toolchain: common.Toolchain,
    budget: common.LogBudget,
) -> dict[str, Any]:
    run_root = output_root / f"clean-{number}"
    run_root.mkdir(mode=0o700)
    _copy_sources(output_root / "sources", run_root / "source")
    common._write_vendor_config(run_root / "cargo-home")
    (run_root / "target").mkdir(mode=0o700)
    candidate_before = validate_candidate_source_build_root(
        str(candidate_root), output_root=output_root
    )
    libgav1_before = common.validate_source_build_root(
        str(libgav1_root), output_root=output_root
    )
    runner = ParitySandboxRunner(
        output_root=output_root,
        actual_run_root=run_root,
        candidate_root=candidate_root,
        libgav1_root=libgav1_root,
        vendor_root=vendor_root,
        toolchain=toolchain,
        budget=budget,
    )
    environment = _native_environment()
    cargo = str(VIRTUAL_TOOLCHAIN_ROOT / "bin/cargo")
    manifest = str(VIRTUAL_RUN_ROOT / "source" / HARNESS_MANIFEST)
    runner.run(
        "cargo-test-release",
        (cargo, "test", "--locked", "--offline", "--release", "--manifest-path", manifest),
        cwd=run_root,
        environment=environment,
    )
    runner.run(
        "cargo-build-release",
        (cargo, "build", "--locked", "--offline", "--release", "--manifest-path", manifest),
        cwd=run_root,
        environment=environment,
    )
    built = run_root / "target/release" / HARNESS_BINARY
    artifact = run_root / "artifacts" / HARNESS_BINARY
    artifact_identity = _copy_artifact(built, artifact, relative_to=output_root)
    artifact_virtual = str(VIRTUAL_RUN_ROOT / "artifacts" / HARNESS_BINARY)
    readelf = runner.run(
        "readelf-dynamic", ("/usr/bin/readelf", "-d", artifact_virtual), cwd=run_root, environment=environment
    )
    ldd = runner.run(
        "ldd", ("/usr/bin/ldd", artifact_virtual), cwd=run_root, environment=environment
    )
    defined = runner.run(
        "nm-defined", ("/usr/bin/nm", "--defined-only", artifact_virtual), cwd=run_root, environment=environment
    )
    undefined_dynamic = runner.run(
        "nm-dynamic-undefined", ("/usr/bin/nm", "-D", "--undefined-only", artifact_virtual), cwd=run_root, environment=environment
    )
    dynamic_inventory = common._dynamic_inventory(readelf, ldd)
    symbols = _symbol_inventory(defined, undefined_dynamic)
    current_artifact = common.file_identity(artifact)
    if (
        current_artifact["sha256"] != artifact_identity["sha256"]
        or current_artifact["size_bytes"] != artifact_identity["size_bytes"]
    ):
        raise BuildError("copied harness changed while being inventoried")
    candidate_after = validate_candidate_source_build_root(
        str(candidate_root), output_root=output_root
    )
    libgav1_after = common.validate_source_build_root(
        str(libgav1_root), output_root=output_root
    )
    if candidate_after != candidate_before:
        raise BuildError("sealed candidate native inputs changed during harness build")
    if libgav1_after != libgav1_before:
        raise BuildError("sealed libgav1 native inputs changed during harness build")
    return {
        "run_id": f"clean-{number}",
        "fresh_source_copy": True,
        "commands": runner.records,
        "harness": artifact_identity,
        "dynamic_inventory": dynamic_inventory,
        "symbol_inventory": symbols,
        "candidate_input_before": candidate_before,
        "candidate_input_after": candidate_after,
        "libgav1_input_before": libgav1_before,
        "libgav1_input_after": libgav1_after,
    }


def _cross_run_identity(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if len(runs) != 2:
        raise BuildError("colour-parity harness build requires exactly two clean runs")
    first, second = runs[0]["harness"], runs[1]["harness"]
    keys = ("sha256", "size_bytes", "mode")
    if {key: first[key] for key in keys} != {key: second[key] for key in keys}:
        raise BuildError("two clean colour-parity harness binaries did not reproduce")
    if runs[0]["dynamic_inventory"] != runs[1]["dynamic_inventory"]:
        raise BuildError("two clean colour-parity dynamic inventories differ")
    if runs[0]["symbol_inventory"] != runs[1]["symbol_inventory"]:
        raise BuildError("two clean colour-parity symbol inventories differ")
    return {
        "two_clean_runs": True,
        "harness_byte_identical": True,
        "dynamic_inventory_identical": True,
        "symbol_inventory_identical": True,
        "path_independent_reproducibility": False,
        "path_normalization": {
            "virtual_run_root": str(VIRTUAL_RUN_ROOT),
            "claim": "same-host-path-normalized-two-clean-build-determinism",
        },
    }


def _write_content_addressed(
    directory: Path, stem: str, payload: Any, *, relative_to: Path
) -> dict[str, Any]:
    """Persist canonical evidence without replacing a pre-existing identity path."""

    data = _canonical_json(payload)
    digest = hashlib.sha256(data).hexdigest()
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        common._require_directory(directory, "content-addressed evidence directory")
    except OSError as error:
        raise BuildError(f"cannot create evidence directory: {error}") from error
    final = directory / f"{stem}.{digest}.json"
    temporary = directory / f".{stem}.{digest}.{secrets.token_hex(16)}.tmp"
    try:
        with temporary.open("xb", buffering=0) as handle:
            if handle.write(data) != len(data):
                raise BuildError("short content-addressed report write")
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, final, follow_symlinks=False)
        common._fsync_directory(directory)
    except FileExistsError as error:
        raise BuildError("content-addressed report path already exists") from error
    except OSError as error:
        raise BuildError(f"cannot persist content-addressed report: {error}") from error
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as error:
            raise BuildError(f"cannot remove private report temporary: {error}") from error
    return common.file_identity(final, relative_to=relative_to)


def producer_identity() -> dict[str, Any]:
    return {
        "driver": common.file_identity(SCRIPT_PATH, relative_to=REPOSITORY_ROOT),
        "shared_bounded_command_helper": common.file_identity(
            SHARED_HELPER_PATH, relative_to=REPOSITORY_ROOT
        ),
        "contract": common.file_identity(
            REPOSITORY_ROOT
            / "docs/codec-qualification/avif-colour-parity-runner-build-contract.md",
            relative_to=REPOSITORY_ROOT,
        ),
    }


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-source-build-root", required=True)
    parser.add_argument("--libgav1-source-build-root", required=True)
    parser.add_argument("--cargo-registry", required=True)
    parser.add_argument("--rust-toolchain", required=True)
    parser.add_argument("--output-root", required=True)
    return parser.parse_args(argv)


def _reject_output_overlap(output_root: Path, inputs: Sequence[Path]) -> None:
    if any(
        _inside(output_root, input_root) or _inside(input_root, output_root)
        for input_root in inputs
    ):
        raise BuildError("output root must not overlap an external input")


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    output_root: Path | None = None
    try:
        # These checks open only supplied root directories.  The source snapshot is
        # complete before opening a registry, compiler, archive, header, or report.
        candidate_root = common._external_directory(
            arguments.candidate_source_build_root, "candidate source-build root"
        )
        libgav1_root = common._external_directory(
            arguments.libgav1_source_build_root, "libgav1 source-build root"
        )
        registry_root = common._external_directory(arguments.cargo_registry, "Cargo registry")
        toolchain_root = common._external_directory(
            arguments.rust_toolchain, "Rust toolchain"
        )
        output_root = common.prepare_output_root(arguments.output_root)
        _reject_output_overlap(
            output_root, (candidate_root, libgav1_root, registry_root, toolchain_root)
        )

        sources_before = _source_identities()
        sources = snapshot_sources(output_root)
        if sources != sources_before:
            raise BuildError("source snapshot differs from its just-read identities")

        candidate_input = validate_candidate_source_build_root(
            str(candidate_root), output_root=output_root
        )
        libgav1_input = common.validate_source_build_root(
            str(libgav1_root), output_root=output_root
        )
        registry = common.validate_registry(str(registry_root), output_root=output_root)
        toolchain = common.validate_toolchain(str(toolchain_root), output_root=output_root)
        tools = common.probe_tools(toolchain)
        producer_before = producer_identity()

        budget = common.LogBudget()
        vendoring = _vendor_source(output_root, registry, toolchain, budget)
        runs = [
            _build_clean_run(
                output_root,
                number,
                candidate_root,
                libgav1_root,
                output_root / "vendor",
                toolchain,
                budget,
            )
            for number in (1, 2)
        ]
        if _source_identities() != sources_before:
            raise BuildError("repository harness sources changed during the build")
        if producer_identity() != producer_before:
            raise BuildError("producer sources changed during the build")

        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "report_id": REPORT_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "target": TARGET,
            "profile": "release",
            "producer": producer_before,
            "runner_source_files": sources,
            "candidate_source_build": candidate_input,
            "libgav1_source_build": libgav1_input,
            "vendoring": vendoring,
            "toolchain": tools,
            "sandbox": {
                "network_access": "forbidden-by-bubblewrap-unshare-net",
                "no_new_privs": True,
                "ambient_environment_cleared": True,
                "host_root_read_only_visible": True,
                "virtual_output_root": str(VIRTUAL_OUTPUT_ROOT),
                "virtual_run_root": str(VIRTUAL_RUN_ROOT),
                "virtual_candidate_root": str(VIRTUAL_CANDIDATE_ROOT),
                "virtual_libgav1_root": str(VIRTUAL_LIBGAV1_ROOT),
                "virtual_vendor_root": str(VIRTUAL_VENDOR_ROOT),
                "virtual_toolchain_root": str(VIRTUAL_TOOLCHAIN_ROOT),
            },
            "recipe": {
                "cargo_vendor": [
                    "cargo",
                    "vendor",
                    "--locked",
                    "--offline",
                    "--versioned-dirs",
                ],
                "cargo_test": [
                    "cargo",
                    "test",
                    "--locked",
                    "--offline",
                    "--release",
                ],
                "cargo_build": [
                    "cargo",
                    "build",
                    "--locked",
                    "--offline",
                    "--release",
                ],
                "source_date_epoch": 0,
            },
            "runs": runs,
            "command_log_budget_bytes": common.MAX_TOTAL_LOG_BYTES,
            "command_log_bytes": budget.total,
            "reproducibility": _cross_run_identity(runs),
            "claims": {
                "same_host_linux_x64_diagnostic_only": True,
                "locked_vendored_rust_sources_rehashed": True,
                "sealed_candidate_and_libgav1_inputs_rechecked": True,
                "transitive_toolchain_closed": False,
                "isolated_host_filesystem_proven": False,
                "fixture_or_receipt_exists": False,
                "release_or_promotion_claim": False,
            },
        }
        binding = _write_content_addressed(
            output_root / "evidence",
            "avif-colour-parity-runner-build-report",
            report,
            relative_to=output_root,
        )
    except BuildError as error:
        if output_root is not None:
            failure = {
                "schema_version": 1,
                "report_type": "qualification-avif-colour-parity-runner-build-failure",
                "qualification_only": True,
                "promotion_eligible": False,
                "error": str(error),
            }
            try:
                binding = _write_content_addressed(
                    output_root / "evidence",
                    "avif-colour-parity-runner-build-failure",
                    failure,
                    relative_to=output_root,
                )
                print(
                    f"colour-parity runner build failed closed; evidence: "
                    f"{output_root / binding['path']}: {error}",
                    file=sys.stderr,
                )
            except BuildError:
                print(f"colour-parity runner build rejected: {error}", file=sys.stderr)
        else:
            print(f"colour-parity runner build rejected: {error}", file=sys.stderr)
        return 1
    print(
        "colour-parity harness two-clean diagnostic build succeeded; report: "
        f"{output_root / binding['path']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
