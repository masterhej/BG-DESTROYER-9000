#!/usr/bin/env python3
"""Execute one malformed payload through the gated AVIF case worker.

This qualification-only adapter turns the worker's typed rejections into exit code
zero so `run_avif_production_entry_fuzz_v1.py --execute` can consume it. It is not
the production decode entry point and cannot satisfy promotion gates by itself.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import avif_case_worker_client as worker_client  # noqa: E402


DEFAULT_TIMEOUT_SECONDS = 5.0


def run_case(worker: Path, payload_path: Path, *, timeout_seconds: float) -> tuple[int, str]:
    payload = payload_path.read_bytes()
    if len(payload) == 0:
        return 0, "qualification-empty-input-skipped"
    try:
        request = worker_client.build_decode_request(payload)
    except worker_client.CaseWorkerProtocolError as error:
        return 1, str(error)
    try:
        completed = subprocess.run(
            [str(worker)],
            input=request,
            capture_output=True,
            check=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return 124, "worker timed out"
    except OSError as error:
        return 127, f"worker spawn failed: {error}"
    stderr = completed.stderr.decode("utf-8", errors="replace")
    if completed.returncode == 70:
        return 1, stderr or "case-worker I/O failure"
    if completed.returncode != 0:
        return completed.returncode, stderr or "worker exited unexpectedly"
    try:
        status = worker_client.response_status(completed.stdout)
    except worker_client.CaseWorkerProtocolError as error:
        return 1, str(error)
    if status == worker_client.STATUS_REJECTED:
        return 0, stderr
    if status == worker_client.STATUS_WORKER_ERROR:
        return 1, stderr or "worker error response"
    if status == worker_client.STATUS_DECODED:
        return 2, stderr or "unexpected decode success"
    return 1, stderr or f"unsupported worker status {status}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, help="path to bg-avif-case-worker")
    parser.add_argument("payload", type=Path, nargs="?", help="malformed payload path")
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"worker timeout (default {DEFAULT_TIMEOUT_SECONDS})",
    )
    arguments = parser.parse_args(argv)
    worker = arguments.worker
    if worker is None:
        env_worker = os.environ.get("BG_DESTROYER_AVIF_CASE_WORKER_BIN")
        if not env_worker:
            print(
                "case-worker fuzz executor requires --worker or BG_DESTROYER_AVIF_CASE_WORKER_BIN",
                file=sys.stderr,
            )
            return 2
        worker = Path(env_worker)
    if arguments.payload is None:
        print("payload path is required", file=sys.stderr)
        return 2
    if not worker.is_file() or not os.access(worker, os.X_OK):
        print(f"worker is missing or not executable: {worker}", file=sys.stderr)
        return 2
    exit_code, message = run_case(worker, arguments.payload, timeout_seconds=arguments.timeout_seconds)
    if message:
        sys.stderr.write(message if message.endswith("\n") else f"{message}\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
