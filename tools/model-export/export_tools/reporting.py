from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from typing import Any


BASE_IMAGE = (
    "python:3.11.11-slim-bookworm@"
    "sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5"
)
DEFORM_EXPORTER_REVISION = "ed84d9114b4ab17c5e0a5dc8a412c0d57743a402"


def package_versions() -> dict[str, str]:
    packages = [
        "einops",
        "huggingface-hub",
        "kornia",
        "numpy",
        "onnx",
        "onnxruntime",
        "pillow",
        "safetensors",
        "timm",
        "torch",
        "torchvision",
        "transformers",
    ]
    return {name: metadata.version(name) for name in packages}


def environment_report() -> dict[str, Any]:
    return {
        "execution": "container" if Path("/.dockerenv").exists() else "host",
        "container_base": BASE_IMAGE,
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "packages": package_versions(),
        "environment": {
            "HF_HUB_OFFLINE": os.environ.get("HF_HUB_OFFLINE"),
            "TRANSFORMERS_OFFLINE": os.environ.get("TRANSFORMERS_OFFLINE"),
            "PYTHONHASHSEED": os.environ.get("PYTHONHASHSEED"),
        },
        "deform_conv2d_exporter_revision": DEFORM_EXPORTER_REVISION,
    }


def write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise


def invoked_command() -> list[str]:
    return [sys.executable, *sys.argv]
