#!/usr/bin/env python3
"""Run one descriptor-bound AVIF encode and its independent decode handoff.

This narrow Linux diagnostic joins the existing candidate supervisor to the
separately bound independent decoder. It writes no artifacts, receipt, or result
attestation. Its only stdout payload is the independently validated raw-RGBA
handoff frame; persistence and receipt generation remain deliberately absent.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO, Sequence

import codec_v2 as common
import run_avif_case_supervisor_v2 as supervisor
import validate_run_v2 as run_validator


EXIT_FAILURE = 70
SUPERVISOR_GRACE_MILLISECONDS = 5_000
MAX_INDEPENDENT_STDERR_BYTES = 64 * 1024
MAX_INDEPENDENT_RESULT_BYTES = 384 + 256_000_000
INDEPENDENT_HEADER_BYTES = 384
INDEPENDENT_MAGIC = b"BGDLGJ01"
INDEPENDENT_VERSION = 1
MAX_DIMENSION = 16_384
MAX_PIXELS = 64_000_000
_BWRAP = Path("/usr/bin/bwrap")
_PRLIMIT = Path("/usr/bin/prlimit")
_SETPRIV = Path("/usr/bin/setpriv")


def _read_stderr(handle: BinaryIO) -> str:
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    if size > MAX_INDEPENDENT_STDERR_BYTES:
        return "independent decoder stderr exceeded the 65536-byte bound"
    handle.seek(0)
    return handle.read().decode("utf-8", "replace").strip()


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "big", signed=False)


def _i32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "big", signed=True)


def _u64(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 8], "big", signed=False)


def _validate_join_output(handle: BinaryIO, *, candidate_response_sha256: bytes) -> None:
    """Validate the independent binary's one output frame before forwarding it."""

    header = handle.read(INDEPENDENT_HEADER_BYTES)
    if len(header) != INDEPENDENT_HEADER_BYTES:
        raise common.CodecV2Error("independent decoder returned a truncated result header")
    if header[0:8] != INDEPENDENT_MAGIC:
        raise common.CodecV2Error("independent decoder result magic is unsupported")
    if int.from_bytes(header[8:10], "big", signed=False) != INDEPENDENT_VERSION:
        raise common.CodecV2Error("independent decoder result version is unsupported")
    if header[10:12] != b"\0\0" or header[368:384] != b"\0" * 16:
        raise common.CodecV2Error("independent decoder result padding is noncanonical")
    width = _u32(header, 12)
    height = _u32(header, 16)
    quality = _i32(header, 20)
    rgba_size = _u64(header, 24)
    pixels = width * height
    if (
        width == 0
        or height == 0
        or width > MAX_DIMENSION
        or height > MAX_DIMENSION
        or pixels > MAX_PIXELS
        or not 1 <= quality <= 100
        or rgba_size != pixels * 4
    ):
        raise common.CodecV2Error("independent decoder result geometry is invalid")
    if header[32:64] != candidate_response_sha256:
        raise common.CodecV2Error("independent decoder result is not bound to this candidate response")
    plane_hashes = [header[offset : offset + 32] for offset in range(64, 352, 32)]
    if len({bytes(digest) for digest in plane_hashes}) != len(plane_hashes):
        raise common.CodecV2Error("independent decoder result plane identities are not distinct")
    for offset in range(64, 352, 32):
        if header[offset : offset + 32] == b"\0" * 32:
            raise common.CodecV2Error("independent decoder result contains an empty identity")
    for offset, maximum in (
        (352, 268_435_456),
        (356, 268_435_456),
        (360, 268_435_456),
        (364, 100_663_296),
    ):
        stride = _u32(header, offset)
        minimum_stride = width if offset != 364 else 1
        if stride < minimum_stride or stride > maximum:
            raise common.CodecV2Error("independent decoder result stride is invalid")
    rgba_hasher = hashlib.sha256()
    alpha_hasher = hashlib.sha256()
    remaining = rgba_size
    while remaining:
        chunk = handle.read(min(64 * 1024, remaining))
        if not chunk:
            raise common.CodecV2Error("independent decoder result RGBA payload is truncated")
        if len(chunk) % 4:
            raise common.CodecV2Error("independent decoder result RGBA payload is unaligned")
        rgba_hasher.update(chunk)
        alpha_hasher.update(chunk[3::4])
        remaining -= len(chunk)
    if handle.read(1):
        raise common.CodecV2Error("independent decoder result has trailing data")
    if rgba_hasher.digest() != header[160:192] or alpha_hasher.digest() != header[192:224]:
        raise common.CodecV2Error("independent decoder result output hash mismatch")


def _independent_command(executable_fd: int, address_space_limit_bytes: int) -> list[str]:
    if not _BWRAP.is_file() or not _PRLIMIT.is_file() or not _SETPRIV.is_file():
        raise common.CodecV2Error("Linux independent decoder sandbox helpers are unavailable")
    return [
        str(_BWRAP),
        "--die-with-parent",
        "--unshare-net",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--clearenv",
        "--chdir",
        "/",
        str(_SETPRIV),
        "--no-new-privs",
        "--",
        str(_PRLIMIT),
        f"--as={address_space_limit_bytes}",
        "--",
        f"/proc/self/fd/{executable_fd}",
    ]


def run_join(
    *, descriptor: Path, input_root: Path, case_id: str, output: BinaryIO
) -> None:
    """Execute only an accepted, descriptor-bound AVIF encode/join case."""

    context = run_validator.load_descriptor(descriptor, input_root=input_root)
    normalized_case_id = common.identifier(case_id, "case id")
    if normalized_case_id not in context.cases:
        raise common.CodecV2Error("case id is not bound by this run descriptor")
    case = context.cases[normalized_case_id]
    invocation = context.invocations[normalized_case_id]
    if case["gate"] != "avif-encode" or case["disposition"] != "accepted":
        raise common.CodecV2Error("independent join is permitted only for an accepted AVIF encode case")
    independent = invocation["independent_decode"]
    if not isinstance(independent, dict):
        raise common.CodecV2Error("accepted AVIF encode lacks a bound independent decoder")
    generator = context.fixture.generators[independent["generator_id"]]
    executable = generator["executable"]
    executable_path = context.fixture.artifact_root.file(executable["path"])
    process = independent["process"]["options"]
    timeout_seconds = (process["timeout_milliseconds"] + SUPERVISOR_GRACE_MILLISECONDS) / 1000

    with tempfile.TemporaryFile() as candidate_response, tempfile.TemporaryFile() as independent_result:
        supervisor.run_case_context(
            context=context,
            case_id=normalized_case_id,
            output=candidate_response,
        )
        candidate_response.seek(0)
        candidate_digest = hashlib.sha256()
        while True:
            chunk = candidate_response.read(64 * 1024)
            if not chunk:
                break
            candidate_digest.update(chunk)
        candidate_response_sha256 = candidate_digest.digest()
        candidate_response.seek(0)
        with executable_path.open_reader(
            "descriptor-bound independent decoder",
            maximum=common.MAX_FILE_BYTES,
            expected_size=executable["size_bytes"],
            expected_sha256=executable["sha256"],
        ) as executable_handle, tempfile.TemporaryFile() as stderr_handle:
            executable_fd = executable_handle.fileno()
            process_handle = subprocess.Popen(
                _independent_command(executable_fd, process["address_space_limit_bytes"]),
                stdin=candidate_response,
                stdout=independent_result,
                stderr=stderr_handle,
                pass_fds=(executable_fd,),
                close_fds=True,
                cwd="/",
                env={},
            )
            try:
                exit_code = process_handle.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                process_handle.kill()
                process_handle.wait()
                raise common.CodecV2Error(
                    "independent decoder exceeded its timeout plus fixed cleanup grace"
                ) from None
            stderr = _read_stderr(stderr_handle)
            if exit_code != 0:
                detail = stderr if stderr else f"exit code {exit_code}"
                raise common.CodecV2Error(f"descriptor-bound independent decoder failed: {detail}")
        independent_result.seek(0, os.SEEK_END)
        if independent_result.tell() > MAX_INDEPENDENT_RESULT_BYTES:
            raise common.CodecV2Error("independent decoder result exceeds the fixed bound")
        independent_result.seek(0)
        _validate_join_output(
            independent_result, candidate_response_sha256=candidate_response_sha256
        )
        independent_result.seek(0)
        shutil.copyfileobj(independent_result, output, length=64 * 1024)
        output.flush()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor", required=True, type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--case-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        run_join(
            descriptor=arguments.descriptor,
            input_root=arguments.input_root,
            case_id=arguments.case_id,
            output=sys.stdout.buffer,
        )
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF independent join v2 launch failed: {error}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
