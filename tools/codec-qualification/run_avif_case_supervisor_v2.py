#!/usr/bin/env python3
"""Launch one descriptor-bound AVIF candidate case through the native supervisor.

This is a narrow Linux v2 launcher, not a result-attestation producer. It first
uses the authoritative anchored run-descriptor consumer, then opens the bound
runner and fixture artifact through the returned handles. The runner is invoked by
its inherited verified descriptor rather than a caller-selected executable path.
Its sole stdout payload is the already validated case-worker response frame.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, BinaryIO, Sequence

import codec_v2 as common
import validate_run_v2 as run_validator


EXIT_FAILURE = 70
SUPERVISOR_GRACE_MILLISECONDS = 5_000
MAX_SUPERVISOR_STDERR_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = (
    80
    + 128
    + 4096
    + max(
        256_000_000,
        64 * 1024 * 1024,
    )
)


def _integer_text(value: Any, label: str) -> str:
    if not isinstance(value, int) or isinstance(value, bool):
        raise common.CodecV2Error(f"{label} must be an integer")
    return str(value)


def _invocation_arguments(
    case: dict[str, Any], invocation: dict[str, Any], input_size: int
) -> list[str]:
    request = case["execution_request"]
    process = invocation["candidate_process"]["options"]
    prefix = [
        "--input-length",
        _integer_text(input_size, "fixture input size"),
        "--timeout-ms",
        _integer_text(process["timeout_milliseconds"], "candidate timeout"),
        "--address-space-limit",
        _integer_text(
            process["address_space_limit_bytes"], "candidate address-space limit"
        ),
    ]
    if request["entrypoint"] == "candidate-decode":
        return ["--decode", *prefix]

    encode = request["encode"]
    if not isinstance(encode, dict):
        raise common.CodecV2Error("validated encode request is missing")
    return [
        "--encode",
        *prefix,
        "--width",
        _integer_text(encode["width"], "encode width"),
        "--height",
        _integer_text(encode["height"], "encode height"),
        "--color-quality",
        _integer_text(encode["color_quality"], "encode color quality"),
        "--alpha-quality",
        _integer_text(encode["alpha_quality"], "encode alpha quality"),
        "--bit-depth",
        _integer_text(encode["bit_depth"], "encode bit depth"),
        "--chroma",
        encode["chroma"],
        "--range",
        encode["range"],
        "--alpha-mode",
        encode["alpha_mode"],
        "--speed",
        _integer_text(encode["speed"], "encode speed"),
        "--worker-limit",
        _integer_text(encode["worker_limit"], "encode worker limit"),
        "--metadata-policy",
        encode["metadata_policy"],
    ]


def _read_stderr(handle: BinaryIO) -> str:
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    if size > MAX_SUPERVISOR_STDERR_BYTES:
        return "supervisor stderr exceeded the 65536-byte bound"
    handle.seek(0)
    return handle.read().decode("utf-8", "replace").strip()


def run_case(
    *, descriptor: Path, input_root: Path, case_id: str, output: BinaryIO
) -> None:
    """Validate and launch exactly one case without retaining execution evidence."""

    context = run_validator.load_descriptor(descriptor, input_root=input_root)
    run_case_context(context=context, case_id=case_id, output=output)


def run_case_context(
    *, context: run_validator.DescriptorContext, case_id: str, output: BinaryIO
) -> None:
    """Launch exactly one already-validated descriptor case without artifacts.

    The independent join launcher uses this after resolving the same authoritative
    descriptor context. Keeping this execution portion here prevents a second
    candidate CLI/frame implementation in the later stage.
    """

    try:
        normalized_case_id = common.identifier(case_id, "case id")
    except common.CodecV2Error:
        raise
    if normalized_case_id not in context.cases:
        raise common.CodecV2Error("case id is not bound by this run descriptor")
    case = context.cases[normalized_case_id]
    invocation = context.invocations[normalized_case_id]
    request = case["execution_request"]
    input_id = request["input_artifact_id"]
    if input_id != case["input_artifact_id"] or input_id not in context.fixture.artifacts:
        raise common.CodecV2Error("case input artifact binding drift")
    artifact = context.fixture.artifacts[input_id]
    artifact_path = context.fixture.artifact_paths[input_id]
    runner = context.build.runner_binding
    runner_path = context.input_root.file(runner["path"])
    arguments = _invocation_arguments(case, invocation, artifact["size_bytes"])
    timeout_seconds = (
        invocation["candidate_process"]["options"]["timeout_milliseconds"]
        + SUPERVISOR_GRACE_MILLISECONDS
    ) / 1000

    with runner_path.open_reader(
        "descriptor-bound case supervisor",
        maximum=common.MAX_FILE_BYTES,
        expected_size=runner["size_bytes"],
        expected_sha256=runner["sha256"],
    ) as runner_handle, artifact_path.open_reader(
        f"descriptor-bound fixture input {normalized_case_id}",
        maximum=common.MAX_FILE_BYTES,
        expected_size=artifact["size_bytes"],
        expected_sha256=artifact["sha256"],
    ) as input_handle, tempfile.TemporaryFile() as response_handle, tempfile.TemporaryFile() as stderr_handle:
        runner_descriptor = runner_handle.fileno()
        process = subprocess.Popen(
            [f"/proc/self/fd/{runner_descriptor}", *arguments],
            stdin=input_handle,
            stdout=response_handle,
            stderr=stderr_handle,
            pass_fds=(runner_descriptor,),
            close_fds=True,
            cwd="/",
            env={},
        )
        try:
            exit_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise common.CodecV2Error(
                "supervisor exceeded candidate timeout plus fixed cleanup grace"
            ) from None
        stderr = _read_stderr(stderr_handle)
        if exit_code != 0:
            detail = stderr if stderr else f"exit code {exit_code}"
            raise common.CodecV2Error(f"descriptor-bound supervisor failed: {detail}")
        response_handle.seek(0, os.SEEK_END)
        if response_handle.tell() > MAX_RESPONSE_BYTES:
            raise common.CodecV2Error("supervisor response exceeds the case-worker bound")
        response_handle.seek(0)
        shutil.copyfileobj(response_handle, output, length=64 * 1024)
        output.flush()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor", required=True, type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--case-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        run_case(
            descriptor=arguments.descriptor,
            input_root=arguments.input_root,
            case_id=arguments.case_id,
            output=sys.stdout.buffer,
        )
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF case supervisor v2 launch failed: {error}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
