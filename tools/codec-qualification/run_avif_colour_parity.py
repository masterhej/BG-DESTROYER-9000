#!/usr/bin/env python3
"""Run and content-address the diagnostic exhaustive AVIF colour-parity harness."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import selectors
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import build_avif_colour_parity_runner_linux as runner_build


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
REPORT_ID = "bgd-avif-colour-parity-run-v1"
RUNNER_BUILD_REPORT_ID = "bgd-avif-colour-parity-runner-build-linux-x64-v1"
RUNNER_BUILD_REPORT_PREFIX = "avif-colour-parity-runner-build-report"
HARNESS_CONTRACT = "bgd-avif-colour-parity-exhaustive-v1"
INDEPENDENT_SHA256 = "0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de"
MAX_OUTPUT_BYTES = 16 * 1024
MAX_INVENTORY_OUTPUT_BYTES = 64 * 1024
MAX_SYMBOL_INVENTORY_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_HARNESS_BYTES = 64 * 1024 * 1024
MAX_RUNNER_BUILD_REPORT_BYTES = 512 * 1024
TIMEOUT_SECONDS = 120
ADDRESS_SPACE_BYTES = 1024 * 1024 * 1024
INVENTORY_TIMEOUT_SECONDS = 10
READELF = Path("/usr/bin/readelf")
NM = Path("/usr/bin/nm")
SOURCE_PATHS = (
    "tools/codec-qualification/run_avif_colour_parity.py",
    "docs/codec-qualification/avif-colour-parity-contract.md",
    "tools/codec-qualification/build_avif_colour_parity_runner_linux.py",
    "tools/codec-qualification/build_libgav1_independent_runner_linux.py",
    "docs/codec-qualification/avif-colour-parity-runner-build-contract.md",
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


class ParityError(RuntimeError):
    pass


def _canonical_json(value: Any) -> bytes:
    return (json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode()


def _canonical_path(raw: str, label: str, *, exists: bool) -> Path:
    if not raw or "\x00" in raw or not os.path.isabs(raw) or os.path.normpath(raw) != raw:
        raise ParityError(f"{label} must be an absolute lexically canonical path")
    path = Path(raw)
    probe = path if exists or path.exists() else path.parent
    try:
        if probe.resolve(strict=True) != probe:
            raise ParityError(f"{label} must not contain symlinked path components")
    except OSError as error:
        raise ParityError(f"cannot resolve {label}: {error}") from error
    return path


def _file_identity(path: Path, *, relative_to: Path | None = None) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise ParityError(f"cannot stat {path}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
        raise ParityError(f"expected a regular non-symlink file: {path}")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as error:
        raise ParityError(f"cannot hash {path}: {error}") from error
    return {"path": path.relative_to(relative_to).as_posix() if relative_to else str(path), "sha256": digest.hexdigest(), "size_bytes": metadata.st_size}


def _executable_identity(path: Path) -> dict[str, Any]:
    identity = _file_identity(path)
    metadata = path.stat()
    if identity["size_bytes"] > MAX_HARNESS_BYTES:
        raise ParityError(
            f"harness exceeds the {MAX_HARNESS_BYTES}-byte diagnostic limit"
        )
    if metadata.st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise ParityError("harness must not have set-user-ID or set-group-ID bits")
    if not metadata.st_mode & 0o111:
        raise ParityError("harness must be executable")
    return identity


def _prepare_output(raw: str, *, external_inputs: Sequence[Path]) -> Path:
    output = _canonical_path(raw, "output root", exists=False)
    if output == Path(output.anchor) or output == Path.home() or output.is_relative_to(REPOSITORY_ROOT) or REPOSITORY_ROOT.is_relative_to(output):
        raise ParityError("output root is too broad or overlaps the repository")
    if any(output.is_relative_to(path) or path.is_relative_to(output) for path in external_inputs):
        raise ParityError("output root must not overlap an external input")
    if output.exists():
        try:
            if not output.is_dir() or output.is_symlink() or next(output.iterdir(), None) is not None:
                raise ParityError("output root must be a new or empty non-symlink directory")
        except OSError as error:
            raise ParityError(f"cannot inspect output root: {error}") from error
    else:
        output.mkdir(mode=0o700)
    return output


def _source_identities() -> list[dict[str, Any]]:
    return [_file_identity(REPOSITORY_ROOT / path, relative_to=REPOSITORY_ROOT) for path in SOURCE_PATHS]


def _same_identities(before: Sequence[dict[str, Any]], after: Sequence[dict[str, Any]], label: str) -> None:
    if list(before) != list(after):
        raise ParityError(f"{label} changed while the diagnostic was running")


def _require_exact_keys(value: Any, expected: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != expected:
        raise ParityError(f"{label} has an unsupported shape")
    return value


def _require_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ParityError(f"{label} is not a SHA-256")
    return value


def _read_canonical_report(path: Path, *, relative_to: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    before = _file_identity(path, relative_to=relative_to)
    if before["size_bytes"] > MAX_RUNNER_BUILD_REPORT_BYTES:
        raise ParityError(
            f"runner-build report exceeds the {MAX_RUNNER_BUILD_REPORT_BYTES}-byte limit"
        )
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ParityError(f"cannot parse canonical runner-build report: {error}") from error
    if raw != _canonical_json(value):
        raise ParityError("runner-build report is not exactly canonical JSON")
    after = _file_identity(path, relative_to=relative_to)
    _same_identities((before,), (after,), "runner-build report")
    if not isinstance(value, dict):
        raise ParityError("runner-build report must be an object")
    return value, before


def _external_directory(raw: str, label: str) -> Path:
    root = _canonical_path(raw, label, exists=True)
    try:
        metadata = root.lstat()
    except OSError as error:
        raise ParityError(f"cannot stat {label}: {error}") from error
    if not stat.S_ISDIR(metadata.st_mode) or root.is_symlink():
        raise ParityError(f"{label} must be a non-symlink directory")
    if root.is_relative_to(REPOSITORY_ROOT) or REPOSITORY_ROOT.is_relative_to(root):
        raise ParityError(f"{label} must be external to the repository")
    return root


def _file_under(root: Path, relative: str, label: str) -> Path:
    path = root / relative
    try:
        if path.resolve(strict=True) != path or not path.is_relative_to(root):
            raise ParityError(f"{label} must not contain symlinked path components")
    except OSError as error:
        raise ParityError(f"cannot resolve {label}: {error}") from error
    return path


def _validate_recorded_harness(
    root: Path, value: Any, *, run_id: str
) -> dict[str, Any]:
    expected_path = f"{run_id}/artifacts/{runner_build.HARNESS_BINARY}"
    harness = _require_exact_keys(
        value, {"path", "sha256", "size_bytes", "mode"}, f"{run_id} harness"
    )
    if harness["path"] != expected_path or harness["mode"] != "0500":
        raise ParityError(f"{run_id} harness path or mode drifted")
    _require_sha256(harness["sha256"], f"{run_id} harness")
    if not isinstance(harness["size_bytes"], int) or not 0 < harness["size_bytes"] <= MAX_HARNESS_BYTES:
        raise ParityError(f"{run_id} harness size is outside the diagnostic limit")
    path = _file_under(root, expected_path, f"{run_id} harness")
    identity = _executable_identity(path)
    try:
        mode = stat.S_IMODE(path.lstat().st_mode)
    except OSError as error:
        raise ParityError(f"cannot stat {run_id} harness mode: {error}") from error
    if mode != 0o500:
        raise ParityError(f"{run_id} harness is not mode 0500")
    observed = {
        "path": expected_path,
        "sha256": identity["sha256"],
        "size_bytes": identity["size_bytes"],
        "mode": "0500",
    }
    if observed != harness:
        raise ParityError(f"{run_id} harness identity drifted")
    return {"path": path, "recorded": observed}


def _validate_recorded_dynamic_inventory(value: Any, *, run_id: str) -> None:
    inventory = _require_exact_keys(
        value,
        {"rpath_or_runpath", "needed", "forbidden_dynamic_codec_tokens"},
        f"{run_id} dynamic inventory",
    )
    if inventory["rpath_or_runpath"] is not False:
        raise ParityError(f"{run_id} runner-build record allows RPATH/RUNPATH")
    needed = inventory["needed"]
    if (
        not isinstance(needed, list)
        or not needed
        or any(not isinstance(item, str) or not item for item in needed)
        or needed != sorted(set(needed))
    ):
        raise ParityError(f"{run_id} dynamic dependency inventory is malformed")
    if inventory["forbidden_dynamic_codec_tokens"] != []:
        raise ParityError(f"{run_id} runner-build record permits dynamic codec dependencies")


def _validate_recorded_symbols(value: Any, *, run_id: str) -> None:
    inventory = _require_exact_keys(
        value,
        {"required_defined_symbols", "forbidden_dynamic_codec_tokens"},
        f"{run_id} symbol inventory",
    )
    if inventory["required_defined_symbols"] != {
        symbol: True for symbol in runner_build.REQUIRED_DEFINED_SYMBOLS
    }:
        raise ParityError(f"{run_id} required static-symbol inventory drifted")
    if inventory["forbidden_dynamic_codec_tokens"] != []:
        raise ParityError(f"{run_id} symbol inventory permits dynamic codec symbols")


def _validate_runner_build_root(raw: str) -> dict[str, Any]:
    root = _external_directory(raw, "runner-build root")
    evidence = _file_under(root, "evidence", "runner-build evidence directory")
    try:
        if not evidence.is_dir() or evidence.is_symlink():
            raise ParityError("runner-build evidence directory must be a non-symlink directory")
        entries = sorted(evidence.iterdir())
    except OSError as error:
        raise ParityError(f"cannot inspect runner-build evidence directory: {error}") from error
    if len(entries) != 1:
        raise ParityError("runner-build evidence directory must contain exactly one success record")
    report_path = entries[0]
    report, report_identity = _read_canonical_report(report_path, relative_to=root)
    expected_name = f"{RUNNER_BUILD_REPORT_PREFIX}.{report_identity['sha256']}.json"
    if report_path.name != expected_name:
        raise ParityError("runner-build report filename does not bind its content hash")
    report = _require_exact_keys(
        report,
        {
            "schema_version",
            "report_id",
            "qualification_only",
            "promotion_eligible",
            "target",
            "profile",
            "producer",
            "runner_source_files",
            "candidate_source_build",
            "libgav1_source_build",
            "vendoring",
            "toolchain",
            "sandbox",
            "recipe",
            "runs",
            "command_log_budget_bytes",
            "command_log_bytes",
            "reproducibility",
            "claims",
        },
        "runner-build report",
    )
    if (
        report["schema_version"] != 1
        or report["report_id"] != RUNNER_BUILD_REPORT_ID
        or report["qualification_only"] is not True
        or report["promotion_eligible"] is not False
        or report["target"] != runner_build.TARGET
        or report["profile"] != "release"
    ):
        raise ParityError("runner-build report identity or scope drifted")
    if report["producer"] != runner_build.producer_identity():
        raise ParityError("runner-build producer source identity drifted")
    if report["runner_source_files"] != runner_build._source_identities():
        raise ParityError("runner-build harness source identity drifted")
    if (
        not isinstance(report["candidate_source_build"], dict)
        or set(report["candidate_source_build"]) != {"report", "artifacts", "headers"}
        or not isinstance(report["libgav1_source_build"], dict)
        or set(report["libgav1_source_build"])
        != {"root_recorded", "report", "static_archive", "public_headers"}
    ):
        raise ParityError("runner-build sealed-native input bindings are malformed")
    vendoring = _require_exact_keys(report["vendoring"], {"command", "packages"}, "vendoring")
    if not isinstance(vendoring["command"], dict) or not isinstance(vendoring["packages"], list):
        raise ParityError("runner-build vendoring evidence is malformed")
    if not isinstance(report["toolchain"], dict) or set(report["toolchain"]) != {
        "cargo", "rustc", "gcc", "cxx", "ar", "ranlib", "readelf", "ldd", "bubblewrap", "setpriv"
    }:
        raise ParityError("runner-build toolchain inventory is malformed")
    sandbox = _require_exact_keys(
        report["sandbox"],
        {
            "network_access",
            "no_new_privs",
            "ambient_environment_cleared",
            "host_root_read_only_visible",
            "virtual_output_root",
            "virtual_run_root",
            "virtual_candidate_root",
            "virtual_libgav1_root",
            "virtual_vendor_root",
            "virtual_toolchain_root",
        },
        "runner-build sandbox",
    )
    if (
        sandbox["network_access"] != "forbidden-by-bubblewrap-unshare-net"
        or sandbox["no_new_privs"] is not True
        or sandbox["ambient_environment_cleared"] is not True
        or sandbox["host_root_read_only_visible"] is not True
    ):
        raise ParityError("runner-build sandbox policy drifted")
    if not isinstance(report["recipe"], dict) or report["recipe"].get("source_date_epoch") != 0:
        raise ParityError("runner-build recipe is malformed")
    if report["command_log_budget_bytes"] != runner_build.common.MAX_TOTAL_LOG_BYTES:
        raise ParityError("runner-build command-log budget drifted")
    if (
        not isinstance(report["command_log_bytes"], int)
        or not 0 <= report["command_log_bytes"] <= report["command_log_budget_bytes"]
    ):
        raise ParityError("runner-build command-log accounting is malformed")
    expected_reproducibility = {
        "two_clean_runs": True,
        "harness_byte_identical": True,
        "dynamic_inventory_identical": True,
        "symbol_inventory_identical": True,
        "path_independent_reproducibility": False,
    }
    if not isinstance(report["reproducibility"], dict) or any(
        report["reproducibility"].get(key) != value
        for key, value in expected_reproducibility.items()
    ):
        raise ParityError("runner-build reproducibility claims drifted")
    expected_claims = {
        "same_host_linux_x64_diagnostic_only": True,
        "locked_vendored_rust_sources_rehashed": True,
        "sealed_candidate_and_libgav1_inputs_rechecked": True,
        "transitive_toolchain_closed": False,
        "isolated_host_filesystem_proven": False,
        "fixture_or_receipt_exists": False,
        "release_or_promotion_claim": False,
    }
    if report["claims"] != expected_claims:
        raise ParityError("runner-build non-promotion claims drifted")
    if not isinstance(report["runs"], list) or len(report["runs"]) != 2:
        raise ParityError("runner-build report must retain exactly two clean runs")
    validated_runs: list[dict[str, Any]] = []
    for index, run_id in enumerate(("clean-1", "clean-2")):
        run = _require_exact_keys(
            report["runs"][index],
            {
                "run_id",
                "fresh_source_copy",
                "commands",
                "harness",
                "dynamic_inventory",
                "symbol_inventory",
                "candidate_input_before",
                "candidate_input_after",
                "libgav1_input_before",
                "libgav1_input_after",
            },
            f"{run_id} runner-build run",
        )
        if run["run_id"] != run_id or run["fresh_source_copy"] is not True:
            raise ParityError(f"{run_id} freshness binding drifted")
        if not isinstance(run["commands"], list) or len(run["commands"]) != 6:
            raise ParityError(f"{run_id} bounded command inventory drifted")
        if (
            not isinstance(run["candidate_input_before"], dict)
            or run["candidate_input_before"] != run["candidate_input_after"]
            or not isinstance(run["libgav1_input_before"], dict)
            or run["libgav1_input_before"] != run["libgav1_input_after"]
        ):
            raise ParityError(f"{run_id} sealed native-input recheck drifted")
        _validate_recorded_dynamic_inventory(run["dynamic_inventory"], run_id=run_id)
        _validate_recorded_symbols(run["symbol_inventory"], run_id=run_id)
        harness = _validate_recorded_harness(root, run["harness"], run_id=run_id)
        validated_runs.append(
            {
                "run_id": run_id,
                **harness,
                "dynamic_inventory": run["dynamic_inventory"],
                "symbol_inventory": run["symbol_inventory"],
            }
        )
    first, second = validated_runs
    if {
        key: first["recorded"][key] for key in ("sha256", "size_bytes", "mode")
    } != {
        key: second["recorded"][key] for key in ("sha256", "size_bytes", "mode")
    }:
        raise ParityError("runner-build clean harness artifacts differ")
    if first["dynamic_inventory"] != second["dynamic_inventory"]:
        raise ParityError("runner-build clean dynamic inventories differ")
    if first["symbol_inventory"] != second["symbol_inventory"]:
        raise ParityError("runner-build clean symbol inventories differ")
    return {
        "root": root,
        "report": report_identity,
        "producer": report["producer"],
        "selected_run": first["run_id"],
        "harness": first["recorded"],
        "harness_path": first["path"],
        "dynamic_inventory": first["dynamic_inventory"],
        "symbol_inventory": first["symbol_inventory"],
    }


def _validate_result(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_OUTPUT_BYTES:
        raise ParityError("harness output exceeds its bounded result size")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ParityError(f"harness did not produce JSON: {error}") from error
    if raw != _canonical_json(value):
        raise ParityError("harness result is not exactly canonical JSON")
    required = {"contract", "dimensions", "tuples", "candidate_rgb_sha256", "independent_rgb_sha256", "maximum_channel_delta", "first_maximum", "tie_behavior"}
    if not isinstance(value, dict) or set(value) != required:
        raise ParityError("harness result has an unsupported shape")
    if value["contract"] != HARNESS_CONTRACT or value["dimensions"] != [4096, 4096] or value["tuples"] != 16_777_216:
        raise ParityError("harness result contract/dimension coverage mismatch")
    for key in ("candidate_rgb_sha256", "independent_rgb_sha256"):
        if not isinstance(value[key], str) or not re.fullmatch(r"[0-9a-f]{64}", value[key]):
            raise ParityError(f"harness {key} is not a SHA-256")
    if value["independent_rgb_sha256"] != INDEPENDENT_SHA256:
        raise ParityError("independent exhaustive mapping identity drifted")
    if not isinstance(value["maximum_channel_delta"], int) or not 0 <= value["maximum_channel_delta"] <= 1:
        raise ParityError("harness maximum channel delta is outside the reviewed bound")
    if not isinstance(value["first_maximum"], list) or len(value["first_maximum"]) != 6 or any(not isinstance(item, int) for item in value["first_maximum"]):
        raise ParityError("harness first maximum is malformed")
    y, u, v, channel, candidate, independent = value["first_maximum"]
    if not all(0 <= item <= 255 for item in (y, u, v, candidate, independent)) or not 0 <= channel < 3:
        raise ParityError("harness first maximum is outside the sample/channel bounds")
    ties = value["tie_behavior"]
    if not isinstance(ties, list) or len(ties) != 3:
        raise ParityError("harness tie behavior must have exactly three channel records")
    for tie in ties:
        if not isinstance(tie, list) or len(tie) != 4 or any(not isinstance(item, int) or item < 0 for item in tie):
            raise ParityError("harness tie behavior is malformed")
        total, minus_one, exact, plus_one = tie
        if total != minus_one + exact + plus_one:
            raise ParityError("harness tie behavior counts do not balance")
    return value


def _run_harness(harness: Path) -> tuple[bytes, bytes]:
    command = [
        "/usr/bin/bwrap", "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/", "--tmpfs", "/tmp", "--tmpfs", "/opt",
        "--ro-bind", str(harness), "/opt/bg-avif-colour-parity", "--dev", "/dev", "--proc", "/proc", "--clearenv",
        "--setenv", "HOME", "/nonexistent", "--setenv", "LANG", "C", "--setenv", "LC_ALL", "C", "--setenv", "PATH", "/usr/bin:/bin",
        "--chdir", "/", "--", "/usr/bin/setpriv", "--no-new-privs", "--", "/usr/bin/prlimit", f"--as={ADDRESS_SPACE_BYTES}", "--", "/opt/bg-avif-colour-parity",
    ]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    if process.stdout is None or process.stderr is None:
        process.kill()
        process.wait()
        raise ParityError("cannot open bounded harness output streams")
    selector = selectors.DefaultSelector()
    streams = {"stdout": (process.stdout, bytearray()), "stderr": (process.stderr, bytearray())}
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ParityError("colour-parity harness timed out")
            for key, _ in selector.select(min(remaining, 0.25)):
                name = key.data
                stream, output = streams[name]
                chunk = os.read(key.fileobj.fileno(), min(4096, MAX_OUTPUT_BYTES - len(output) + 1))
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                output.extend(chunk)
                if len(output) > MAX_OUTPUT_BYTES:
                    raise ParityError(f"colour-parity harness {name} exceeded its output bound")
        code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
    except (OSError, subprocess.TimeoutExpired, ParityError) as error:
        try:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if isinstance(error, ParityError):
            raise
        raise ParityError(f"cannot run colour-parity harness: {error}") from error
    finally:
        selector.close()
    stdout = bytes(streams["stdout"][1])
    stderr = bytes(streams["stderr"][1])
    if code != 0 or stderr:
        raise ParityError(f"colour-parity harness failed: exit={code}, stderr={stderr.decode('utf-8', errors='replace')!r}")
    return stdout, stderr


def _bounded_command(
    command: Sequence[str], label: str, *, max_output_bytes: int = MAX_INVENTORY_OUTPUT_BYTES
) -> bytes:
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        raise ParityError(f"cannot start {label}: {error}") from error
    if process.stdout is None or process.stderr is None:
        process.kill()
        process.wait()
        raise ParityError(f"cannot open {label} output streams")
    selector = selectors.DefaultSelector()
    streams = {"stdout": (process.stdout, bytearray()), "stderr": (process.stderr, bytearray())}
    deadline = time.monotonic() + INVENTORY_TIMEOUT_SECONDS
    try:
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ParityError(f"{label} timed out")
            for key, _ in selector.select(min(remaining, 0.25)):
                name = key.data
                stream, output = streams[name]
                chunk = os.read(
                    key.fileobj.fileno(),
                    min(4096, max_output_bytes - len(output) + 1),
                )
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                output.extend(chunk)
                if len(output) > max_output_bytes:
                    raise ParityError(
                        f"{label} {name} exceeds its {max_output_bytes}-byte output bound"
                    )
        code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
    except (OSError, subprocess.TimeoutExpired, ParityError) as error:
        try:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if isinstance(error, ParityError):
            raise
        raise ParityError(f"cannot run {label}: {error}") from error
    finally:
        selector.close()
    stdout = bytes(streams["stdout"][1])
    stderr = bytes(streams["stderr"][1])
    if code != 0 or stderr:
        raise ParityError(
            f"{label} failed: exit={code}, stderr={stderr.decode('utf-8', errors='replace')!r}"
        )
    return stdout


def _dynamic_inventory(harness: Path) -> dict[str, Any]:
    readelf_identity = _executable_identity(READELF)
    output = _bounded_command(
        (str(READELF), "--dynamic", "--wide", str(harness)),
        "readelf dynamic inventory",
    )
    text = output.decode("utf-8", errors="strict")
    needed = re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", text)
    if not needed:
        raise ParityError("harness dynamic inventory has no NEEDED library records")
    if "(RPATH)" in text or "(RUNPATH)" in text:
        raise ParityError("harness dynamic inventory contains RPATH or RUNPATH")
    forbidden = ("avif", "aom", "dav1d", "gav1", "heif")
    observed_forbidden = sorted(
        library for library in needed if any(token in library.lower() for token in forbidden)
    )
    if observed_forbidden:
        raise ParityError(
            f"harness dynamically depends on a forbidden codec library: {observed_forbidden}"
        )
    return {
        "tool": readelf_identity,
        "dynamic_section_sha256": hashlib.sha256(output).hexdigest(),
        "dynamic_section_size_bytes": len(output),
        "needed": needed,
        "rpath_or_runpath": False,
        "forbidden_codec_dynamic_dependencies": observed_forbidden,
    }


def _symbol_inventory(harness: Path) -> dict[str, Any]:
    tool = _executable_identity(NM)
    defined = _bounded_command(
        (str(NM), "--defined-only", str(harness)),
        "nm defined-symbol inventory",
        max_output_bytes=MAX_SYMBOL_INVENTORY_OUTPUT_BYTES,
    ).decode("utf-8", errors="strict")
    undefined_dynamic = _bounded_command(
        (str(NM), "-D", "--undefined-only", str(harness)),
        "nm dynamic-undefined-symbol inventory",
    ).decode("utf-8", errors="strict")
    required: dict[str, bool] = {}
    for symbol in runner_build.REQUIRED_DEFINED_SYMBOLS:
        if re.search(rf"\s[BTt]\s+{re.escape(symbol)}$", defined, re.MULTILINE) is None:
            raise ParityError(f"harness does not define required native symbol {symbol}")
        required[symbol] = True
    forbidden = ("avif", "aom", "dav1d", "gav1", "heif")
    exposed = sorted(token for token in forbidden if token in undefined_dynamic.lower())
    if exposed:
        raise ParityError(f"harness dynamically leaves codec symbols unresolved: {exposed}")
    return {
        "tool": tool,
        "required_defined_symbols": required,
        "forbidden_dynamic_codec_tokens": [],
    }


def _write_report(output: Path, payload: dict[str, Any]) -> dict[str, Any]:
    data = _canonical_json(payload)
    digest = hashlib.sha256(data).hexdigest()
    directory = output / "evidence"
    try:
        directory.mkdir(mode=0o700)
    except OSError as error:
        raise ParityError(f"cannot create evidence directory: {error}") from error
    destination = directory / f"avif-colour-parity-run.{digest}.json"
    temporary = directory / f".avif-colour-parity-run.{secrets.token_hex(16)}.tmp"
    try:
        with temporary.open("xb", buffering=0) as handle:
            if handle.write(data) != len(data):
                raise ParityError("short report write")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, destination)
        except FileExistsError as error:
            raise ParityError("refusing to replace an existing content-addressed report") from error
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise ParityError(f"cannot persist content-addressed report: {error}") from error
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise ParityError(f"cannot remove temporary report: {error}") from error
    return _file_identity(destination, relative_to=output)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner-build-root", required=True)
    parser.add_argument("--output-root", required=True)
    args = parser.parse_args(argv)
    try:
        runner_build_before = _validate_runner_build_root(args.runner_build_root)
        harness = runner_build_before["harness_path"]
        output = _prepare_output(
            args.output_root, external_inputs=(runner_build_before["root"],)
        )
        sources_before = _source_identities()
        inventory = _dynamic_inventory(harness)
        if sorted(set(inventory["needed"])) != runner_build_before[
            "dynamic_inventory"
        ]["needed"]:
            raise ParityError("fresh dynamic dependency inventory differs from runner-build record")
        symbols = _symbol_inventory(harness)
        if symbols["required_defined_symbols"] != runner_build_before[
            "symbol_inventory"
        ]["required_defined_symbols"]:
            raise ParityError("fresh static-symbol inventory differs from runner-build record")
        stdout, _ = _run_harness(harness)
        result = _validate_result(stdout)
        _same_identities(sources_before, _source_identities(), "qualification sources")
        runner_build_after = _validate_runner_build_root(args.runner_build_root)
        if runner_build_after != runner_build_before:
            raise ParityError("runner-build inputs changed while the diagnostic was running")
        report = {
            "schema_version": 1,
            "report_id": REPORT_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "runner_build": {
                "report": runner_build_before["report"],
                "producer": runner_build_before["producer"],
                "selected_run": runner_build_before["selected_run"],
                "harness": runner_build_before["harness"],
            },
            "harness": runner_build_before["harness"],
            "sources": sources_before,
            "dynamic_inventory": inventory,
            "symbol_inventory": symbols,
            "sandbox": {"network_access": "forbidden-by-bubblewrap-unshare-net", "no_new_privs": True, "address_space_bytes": ADDRESS_SPACE_BYTES, "environment": {"HOME": "/nonexistent", "LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin:/bin"}},
            "result": result,
            "claims": {"candidate_independent_colour_diagnostic": True, "fixture_or_receipt_exists": False, "release_or_promotion_claim": False, "transitive_toolchain_closed": False},
        }
        binding = _write_report(output, report)
    except (OSError, ValueError, ParityError) as error:
        print(f"AVIF colour parity rejected: {error}", file=sys.stderr)
        return 1
    print(f"AVIF exhaustive colour parity succeeded; report: {output / binding['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
