#!/usr/bin/env python3
"""Fail if an unqualified AVIF or HEIF codec reaches the desktop build.

The audit is deliberately rooted at ``bg-destroyer-desktop``. Qualification
tools may eventually carry candidate codec dependencies, but those packages
must not become normal or build dependencies of the shipped application until
their release gate is complete.

Package names, Cargo ``links`` identities, and feature names are compared
exactly. This avoids false positives from prose, checksums, or unrelated names
that merely contain strings such as ``avif`` or ``heif``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DESKTOP_MANIFEST = REPOSITORY_ROOT / "apps" / "desktop" / "src-tauri" / "Cargo.toml"
DESKTOP_PACKAGE = "bg-destroyer-desktop"

RELEASE_TARGETS = (
    "x86_64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
)

# Exact package identities for the candidate implementations and their codec
# runtimes. Keep this list explicit: substring matching would flag unrelated
# packages and still would not establish that a dependency is production-bound.
FORBIDDEN_PACKAGES = frozenset(
    {
        "aom-sys",
        "avif-decode",
        "avif-parse",
        "avif-serialize",
        "crabby-avif",
        "dav1d",
        "dav1d-sys",
        "heic",
        "heif",
        "heif-sys",
        "kvazaar",
        "kvazaar-sys",
        "libaom-sys",
        "libavif",
        "libavif-rs",
        "libavif-sys",
        "libde265",
        "libde265-sys",
        "libheif-rs",
        "libheif-sys",
        "mp4parse",
        "rav1e",
        "ravif",
        "x265",
        "x265-sys",
        "zenavif",
    }
)

# Cargo's native-link identity is independent of the wrapper package name. This
# catches a renamed/new FFI wrapper around the native candidates as long as it
# correctly declares its Cargo `links` key.
FORBIDDEN_NATIVE_LINKS = frozenset(
    {
        "aom",
        "avif",
        "dav1d",
        "de265",
        "heic",
        "heif",
        "kvazaar",
        "libaom",
        "libavif",
        "libdav1d",
        "libde265",
        "libheif",
        "libkvazaar",
        "libx265",
        "x265",
    }
)

# These exact feature switches are sufficient to activate the pinned image
# crate's AVIF paths or an operating-system codec API. The latter would violate
# the independent-decoder contract even without adding a conspicuous codec
# package.
FORBIDDEN_FEATURES = {
    "image": frozenset({"avif", "avif-native"}),
    "windows": frozenset({"Win32_Graphics_Imaging"}),
    "windows-sys": frozenset({"Win32_Graphics_Imaging"}),
}


class AuditError(RuntimeError):
    """Raised when Cargo cannot provide a trustworthy production graph."""


def run_cargo(arguments: list[str]) -> str:
    command = ["cargo", *arguments]
    try:
        completed = subprocess.run(
            command,
            cwd=REPOSITORY_ROOT,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError as error:
        raise AuditError("cargo is required to audit the production graph") from error
    except subprocess.CalledProcessError as error:
        details = error.stderr.strip() or error.stdout.strip() or "no Cargo output"
        raise AuditError(f"{' '.join(command)} failed: {details}") from error
    return completed.stdout


def load_metadata(target: str) -> dict[str, Any]:
    output = run_cargo(
        [
            "metadata",
            "--locked",
            "--format-version",
            "1",
            "--filter-platform",
            target,
            "--manifest-path",
            str(DESKTOP_MANIFEST),
        ]
    )
    try:
        metadata = json.loads(output)
    except json.JSONDecodeError as error:
        raise AuditError(f"Cargo returned invalid metadata for {target}: {error}") from error
    if not isinstance(metadata, dict):
        raise AuditError(f"Cargo returned a non-object metadata document for {target}")
    return metadata


def production_package_ids(metadata: dict[str, Any], target: str) -> set[str]:
    packages = metadata.get("packages")
    resolve = metadata.get("resolve")
    if not isinstance(packages, list) or not isinstance(resolve, dict):
        raise AuditError(f"Cargo metadata for {target} has no package resolution")

    expected_manifest = DESKTOP_MANIFEST.resolve()
    roots = [
        package["id"]
        for package in packages
        if package.get("name") == DESKTOP_PACKAGE
        and Path(package.get("manifest_path", "")).resolve() == expected_manifest
    ]
    if len(roots) != 1:
        raise AuditError(
            f"expected exactly one {DESKTOP_PACKAGE} root for {target}, found {len(roots)}"
        )

    nodes = {
        node["id"]: node
        for node in resolve.get("nodes", [])
        if isinstance(node, dict) and isinstance(node.get("id"), str)
    }
    if roots[0] not in nodes:
        raise AuditError(f"production root is absent from Cargo's resolved graph for {target}")

    reachable: set[str] = set()
    pending = [roots[0]]
    while pending:
        package_id = pending.pop()
        if package_id in reachable:
            continue
        reachable.add(package_id)
        node = nodes.get(package_id)
        if node is None:
            raise AuditError(f"resolved package {package_id!r} has no node for {target}")
        for dependency in node.get("deps", []):
            dependency_id = dependency.get("pkg")
            dependency_kinds = dependency.get("dep_kinds", [])
            is_production_edge = any(
                kind.get("kind") in (None, "build")
                for kind in dependency_kinds
                if isinstance(kind, dict)
            )
            if is_production_edge and isinstance(dependency_id, str):
                pending.append(dependency_id)
    return reachable


def resolved_features(target: str) -> dict[str, set[str]]:
    output = run_cargo(
        [
            "tree",
            "--locked",
            "--package",
            DESKTOP_PACKAGE,
            "--target",
            target,
            "--edges",
            "normal,build",
            "--prefix",
            "none",
            "--format",
            "{p}\t{f}",
            "--manifest-path",
            str(DESKTOP_MANIFEST),
        ]
    )
    features_by_package: dict[str, set[str]] = {}
    for line in output.splitlines():
        package, separator, features = line.partition("\t")
        if not separator:
            raise AuditError(f"could not parse Cargo tree line for {target}: {line!r}")
        package_name = package.split(maxsplit=1)[0]
        enabled = {feature for feature in features.removesuffix(" (*)").split(",") if feature}
        features_by_package.setdefault(package_name, set()).update(enabled)
    return features_by_package


def audit_target(target: str) -> tuple[list[str], int]:
    metadata = load_metadata(target)
    reachable = production_package_ids(metadata, target)
    packages = {
        package["id"]: package
        for package in metadata["packages"]
        if isinstance(package, dict) and isinstance(package.get("id"), str)
    }
    failures: list[str] = []

    for package_id in sorted(reachable):
        package = packages.get(package_id)
        if package is None:
            raise AuditError(f"resolved package {package_id!r} has no metadata for {target}")
        name = package.get("name")
        version = package.get("version")
        links = package.get("links")
        if name in FORBIDDEN_PACKAGES:
            failures.append(f"{target}: forbidden production package {name} {version}")
        if links in FORBIDDEN_NATIVE_LINKS:
            failures.append(
                f"{target}: {name} {version} declares forbidden native link {links!r}"
            )

    features_by_package = resolved_features(target)
    for package_name, forbidden in FORBIDDEN_FEATURES.items():
        enabled_forbidden = forbidden.intersection(features_by_package.get(package_name, set()))
        if enabled_forbidden:
            failures.append(
                f"{target}: {package_name} enables forbidden feature(s) "
                f"{', '.join(sorted(enabled_forbidden))}"
            )

    return failures, len(reachable)


def main() -> int:
    all_failures: list[str] = []
    try:
        for target in RELEASE_TARGETS:
            failures, package_count = audit_target(target)
            all_failures.extend(failures)
            status = "FAIL" if failures else "PASS"
            print(f"{status} {target}: audited {package_count} production packages")
    except AuditError as error:
        print(f"codec dependency audit error: {error}", file=sys.stderr)
        return 2

    if all_failures:
        print("\nUnqualified AVIF/HEIF dependencies reached the desktop graph:", file=sys.stderr)
        for failure in all_failures:
            print(f"- {failure}", file=sys.stderr)
        print(
            "Keep candidate codecs in qualification-only tooling until every release gate passes.",
            file=sys.stderr,
        )
        return 1

    print("Production codec guard passed for every release target.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
