from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ProvenanceError(RuntimeError):
    """Raised when an immutable source does not match its recorded identity."""


@dataclass(frozen=True)
class VerifiedFile:
    filename: str
    sha256: str
    size_bytes: int
    role: str

    def as_dict(self) -> dict[str, str | int]:
        return {
            "filename": self.filename,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "role": self.role,
        }


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def load_source_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProvenanceError(f"cannot read source manifest {path}: {error}") from error

    if manifest.get("schema_version") != 1:
        raise ProvenanceError("source manifest schema_version must be 1")
    model = manifest.get("model")
    if not isinstance(model, dict) or not re.fullmatch(
        r"[0-9a-f]{40}", str(model.get("revision", ""))
    ):
        raise ProvenanceError("model revision must be a full 40-character Git commit")

    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ProvenanceError("source manifest must contain at least one file")

    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise ProvenanceError("every source entry must be an object")
        filename = item.get("filename")
        if not isinstance(filename, str) or not filename:
            raise ProvenanceError("every source entry needs a filename")
        if Path(filename).name != filename or filename in {".", ".."}:
            raise ProvenanceError(f"unsafe source filename: {filename!r}")
        if filename in seen:
            raise ProvenanceError(f"duplicate source filename: {filename}")
        seen.add(filename)
        if not SHA256_PATTERN.fullmatch(str(item.get("sha256", ""))):
            raise ProvenanceError(f"invalid SHA-256 for {filename}")
        size = item.get("size_bytes")
        if not isinstance(size, int) or size <= 0:
            raise ProvenanceError(f"invalid byte size for {filename}")
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ProvenanceError(f"source URL must use HTTPS for {filename}")
        if not isinstance(item.get("role"), str) or not item["role"]:
            raise ProvenanceError(f"missing source role for {filename}")
    return manifest


def verify_source_dir(manifest_path: Path, source_dir: Path) -> list[VerifiedFile]:
    manifest = load_source_manifest(manifest_path)
    verified: list[VerifiedFile] = []
    for item in manifest["files"]:
        path = source_dir / item["filename"]
        if not path.is_file():
            raise ProvenanceError(f"missing required source: {path}")
        actual_hash, actual_size = sha256_file(path)
        if actual_size != item["size_bytes"]:
            raise ProvenanceError(
                f"size mismatch for {path}: expected {item['size_bytes']}, got {actual_size}"
            )
        if actual_hash != item["sha256"]:
            raise ProvenanceError(
                f"SHA-256 mismatch for {path}: expected {item['sha256']}, got {actual_hash}"
            )
        verified.append(
            VerifiedFile(
                filename=item["filename"],
                sha256=actual_hash,
                size_bytes=actual_size,
                role=item["role"],
            )
        )
    return verified


def fetch_sources(manifest_path: Path, source_dir: Path) -> list[VerifiedFile]:
    manifest = load_source_manifest(manifest_path)
    source_dir.mkdir(parents=True, exist_ok=True)

    for item in manifest["files"]:
        destination = source_dir / item["filename"]
        if destination.is_file():
            actual_hash, actual_size = sha256_file(destination)
            if actual_hash == item["sha256"] and actual_size == item["size_bytes"]:
                continue

        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{item['filename']}.", suffix=".part", dir=source_dir
        )
        temporary = Path(temporary_name)
        try:
            digest = hashlib.sha256()
            size = 0
            request = urllib.request.Request(
                item["url"],
                headers={"User-Agent": "BG-Destroyer-9000-model-export/0.1"},
            )
            with os.fdopen(file_descriptor, "wb") as output:
                with urllib.request.urlopen(request, timeout=120) as response:
                    final_url = response.geturl()
                    if not final_url.startswith("https://"):
                        raise ProvenanceError(
                            f"download redirected to a non-HTTPS URL for {item['filename']}"
                        )
                    while chunk := response.read(1024 * 1024):
                        output.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    output.flush()
                    os.fsync(output.fileno())
            actual_hash = digest.hexdigest()
            if size != item["size_bytes"] or actual_hash != item["sha256"]:
                raise ProvenanceError(
                    f"download identity mismatch for {item['filename']}: "
                    f"expected {item['size_bytes']} bytes/{item['sha256']}, "
                    f"got {size} bytes/{actual_hash}"
                )
            os.replace(temporary, destination)
        except Exception:
            try:
                os.close(file_descriptor)
            except OSError:
                pass
            temporary.unlink(missing_ok=True)
            raise

    return verify_source_dir(manifest_path, source_dir)
