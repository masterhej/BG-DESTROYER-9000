#!/usr/bin/env python3
"""Validate a content-addressed codec qualification runner-build manifest.

No runner exists in this repository yet.  This validator defines the immutable
binary/build identity a future diagnostic producer must bind.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common
from verified_files import VerifiedFileError, read_verified_bytes


MANIFEST_ID = "bgd-codec-runner-build-manifest-v1"
RUNTIME_CONTRACT = "bgd-codec-runner-runtime-identity-v1"
CONTRACT_SET_ID = "bgd-codec-runner-contract-set-v1"
CONTRACT_SOURCES = (
    ("codec-v2-shared-validator", "tools/codec-qualification/codec_v2.py"),
    (
        "candidate-contract-v1-shared",
        "tools/codec-qualification/codec_candidate_contract_v1.py",
    ),
    (
        "candidate-registry-v1-validator",
        "tools/codec-qualification/validate_registry.py",
    ),
    ("verified-files-v1-reader", "tools/codec-qualification/verified_files.py"),
    ("fixture-v2-schema", "codecs/fixtures/v2/manifest.schema.json"),
    (
        "fixture-v2-validator",
        "tools/codec-qualification/validate_fixture_manifest_v2.py",
    ),
    (
        "receipt-v1-schema",
        "codecs/qualification/v2/independent-decode-receipt.schema.json",
    ),
    (
        "receipt-v1-validator",
        "tools/codec-qualification/validate_independent_decode_receipt_v2.py",
    ),
    (
        "result-v2-schema",
        "codecs/qualification/v2/result-attestation.schema.json",
    ),
    ("run-v2-schema", "codecs/qualification/v2/run-descriptor.schema.json"),
    ("run-v2-validator", "tools/codec-qualification/validate_run_v2.py"),
    (
        "runner-build-v1-schema",
        "codecs/qualification/v2/runner-build-manifest.schema.json",
    ),
    (
        "runner-build-v1-validator",
        "tools/codec-qualification/validate_runner_build_manifest_v2.py",
    ),
    (
        "avif-case-supervisor-v2-launcher",
        "tools/codec-qualification/run_avif_case_supervisor_v2.py",
    ),
    (
        "avif-independent-join-v2-launcher",
        "tools/codec-qualification/run_avif_independent_join_v2.py",
    ),
)
CONTRACT_SOURCE_ROLES = tuple(role for role, _ in CONTRACT_SOURCES)
TARGETS = {
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
    "x86_64-pc-windows-msvc",
    "x86_64-unknown-linux-gnu",
}
MAX_BUILD_BOUND_FILES = 80
MAX_BUILD_BOUND_BYTES = 8 * 1024 * 1024 * 1024

MANIFEST_FIELDS = {
    "schema_version",
    "manifest_id",
    "self_hash_contract",
    "manifest_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "application_revision",
    "target",
    "profile",
    "source_tree",
    "build_network",
    "runner",
    "contract_set_id",
    "contract_set_sha256",
    "contract_sources",
    "toolchain",
    "runtime",
    "runtime_sha256",
}
CONTRACT_SOURCE_FIELDS = {"role", *common.FILE_BINDING_FIELDS}
TOOLCHAIN_FIELDS = {
    "rustc_version",
    "cargo_version",
    "compiler_id",
    "compiler_version",
    "linker_id",
    "linker_version",
    "build_command",
    "environment",
    "offline",
}
RUNTIME_FIELDS = {
    "contract_id",
    "candidate_id",
    "candidate_record_sha256",
    "candidate_contract_sha256",
    "capabilities",
    "linked_components",
}
COMPONENT_FIELDS = {
    "component_id",
    "source_revision",
    "source_archive_sha256",
    "artifact",
}


def manifest_sha256(manifest: dict[str, Any]) -> str:
    return common.self_digest(MANIFEST_ID, manifest, "manifest_sha256")


def contract_set_sha256(sources: list[dict[str, Any]]) -> str:
    return common.canonical_digest(CONTRACT_SET_ID, sources)


def _repository_source_identity(relative: str, label: str) -> dict[str, Any]:
    """Read the executing checkout's canonical source without following a final symlink."""

    path = common.REPOSITORY_ROOT / relative
    try:
        data = read_verified_bytes(path, label, maximum=common.MAX_JSON_BYTES)
    except VerifiedFileError as error:
        raise common.CodecV2Error(f"cannot verify {label}: {error}") from error
    return {
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


class RunnerBuildContext:
    def __init__(
        self,
        *,
        manifest: dict[str, Any],
        runner_binding: dict[str, Any],
        components: dict[str, dict[str, Any]],
    ) -> None:
        self.manifest = manifest
        self.runner_binding = runner_binding
        self.components = components


def decode_manifest(
    data: bytes,
    *,
    input_root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]] | None = None,
) -> RunnerBuildContext:
    manifest = common.exact_object(
        common.decode_json(data, "runner build manifest"),
        MANIFEST_FIELDS,
        "runner_build",
    )
    if manifest["schema_version"] != 1 or manifest["manifest_id"] != MANIFEST_ID:
        raise common.CodecV2Error("runner build manifest identity/version is unsupported")
    if manifest["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("runner build manifest hash contract is unsupported")
    if manifest["qualification_only"] is not True or manifest["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("runner build manifest must remain diagnostic-only")
    common.revision(manifest["application_revision"], "runner_build.application_revision")
    if manifest["target"] not in TARGETS:
        raise common.CodecV2Error("runner build target is outside the release matrix")
    if manifest["profile"] not in {"debug", "release"}:
        raise common.CodecV2Error("runner build profile is unsupported")
    if manifest["source_tree"] not in {"clean", "dirty", "unknown"}:
        raise common.CodecV2Error("runner build source_tree is unsupported")
    if manifest["build_network"] not in {"offline", "observed", "unknown"}:
        raise common.CodecV2Error("runner build build_network is unsupported")
    sources = manifest["contract_sources"]
    if not isinstance(sources, list) or len(sources) != len(CONTRACT_SOURCES):
        raise common.CodecV2Error(
            "runner_build.contract_sources must contain the exact required contract set"
        )
    raw_runtime = common.exact_object(
        manifest["runtime"], RUNTIME_FIELDS, "runner_build.runtime"
    )
    raw_components = raw_runtime["linked_components"]
    if not isinstance(raw_components, list) or not 1 <= len(raw_components) <= 64:
        raise common.CodecV2Error("runner linked components must be a bounded nonempty array")
    preflight_bindings: list[tuple[Any, str, int]] = [
        (manifest["runner"], "runner_build.runner", common.MAX_FILE_BYTES)
    ]
    for index, source in enumerate(sources):
        source = common.exact_object(
            source,
            CONTRACT_SOURCE_FIELDS,
            f"runner_build.contract_sources[{index}]",
        )
        preflight_bindings.append(
            (
                {key: source[key] for key in common.FILE_BINDING_FIELDS},
                f"runner_build.contract_sources[{index}]",
                common.MAX_JSON_BYTES,
            )
        )
    for index, raw_component in enumerate(raw_components):
        component = common.exact_object(
            raw_component,
            COMPONENT_FIELDS,
            f"runner_build.runtime.linked_components[{index}]",
        )
        preflight_bindings.append(
            (
                component["artifact"],
                f"runner_build.runtime.linked_components[{index}].artifact",
                common.MAX_FILE_BYTES,
            )
        )
    common.preflight_binding_budget(
        preflight_bindings,
        label="runner build artifact set",
        maximum_unique_files=MAX_BUILD_BOUND_FILES,
        maximum_total_bytes=MAX_BUILD_BOUND_BYTES,
    )
    bound_paths = {} if paths is None else paths
    runner_binding, _ = common.validate_file_binding(
        manifest["runner"], "runner_build.runner", input_root, bound_paths
    )
    if manifest["contract_set_id"] != CONTRACT_SET_ID:
        raise common.CodecV2Error("runner build contract-set identity is unsupported")
    normalized_sources: list[dict[str, Any]] = []
    for index, source in enumerate(sources):
        source = common.exact_object(
            source,
            CONTRACT_SOURCE_FIELDS,
            f"runner_build.contract_sources[{index}]",
        )
        role = common.identifier(
            source["role"], f"runner_build.contract_sources[{index}].role"
        )
        binding, _ = common.validate_file_binding(
            {key: source[key] for key in common.FILE_BINDING_FIELDS},
            f"runner_build.contract_sources[{index}]",
            input_root,
            bound_paths,
            maximum=common.MAX_JSON_BYTES,
        )
        expected_role, expected_path = CONTRACT_SOURCES[index]
        if role != expected_role or binding["path"] != expected_path:
            raise common.CodecV2Error(
                "runner_build.contract_sources must use the exact canonical "
                "role/path mapping"
            )
        repository_binding = _repository_source_identity(
            expected_path, f"repository contract source {expected_role}"
        )
        if binding != repository_binding:
            raise common.CodecV2Error(
                f"runner_build contract source {expected_role!r} differs from "
                "the executing checkout; validate historical evidence with its "
                "exact application revision"
            )
        normalized_sources.append({"role": role, **binding})
    if tuple(source["role"] for source in normalized_sources) != CONTRACT_SOURCE_ROLES:
        raise common.CodecV2Error(
            "runner_build.contract_sources roles must be the exact canonical contract set"
        )
    if len({source["path"] for source in normalized_sources}) != len(normalized_sources):
        raise common.CodecV2Error("runner_build.contract_sources paths must be unique")
    if manifest["contract_set_sha256"] != contract_set_sha256(normalized_sources):
        raise common.CodecV2Error("runner build contract-set hash mismatch")

    toolchain = common.exact_object(
        manifest["toolchain"], TOOLCHAIN_FIELDS, "runner_build.toolchain"
    )
    for key in (
        "rustc_version",
        "cargo_version",
        "compiler_id",
        "compiler_version",
        "linker_id",
        "linker_version",
    ):
        common.text(toolchain[key], f"runner_build.toolchain.{key}", maximum=512)
    command = toolchain["build_command"]
    if not isinstance(command, list) or not 1 <= len(command) <= 256:
        raise common.CodecV2Error("runner build command must be a bounded nonempty array")
    for index, argument in enumerate(command):
        common.text(argument, f"runner_build.toolchain.build_command[{index}]")
    if toolchain["environment"] != []:
        raise common.CodecV2Error("runner build environment must be empty and explicit")
    common.boolean(toolchain["offline"], "runner_build.toolchain.offline")

    runtime = raw_runtime
    if runtime["contract_id"] != RUNTIME_CONTRACT:
        raise common.CodecV2Error("runner runtime identity contract is unsupported")
    common.identifier(runtime["candidate_id"], "runner_build.runtime.candidate_id")
    common.digest(runtime["candidate_record_sha256"], "runner_build.runtime.candidate_record_sha256")
    common.digest(runtime["candidate_contract_sha256"], "runner_build.runtime.candidate_contract_sha256")
    capabilities = common.sorted_ids(
        runtime["capabilities"], "runner_build.runtime.capabilities", minimum=1, maximum=2
    )
    if not set(capabilities).issubset({"decode", "encode"}):
        raise common.CodecV2Error("runner runtime capabilities are unsupported")
    components: dict[str, dict[str, Any]] = {}
    for index, raw_component in enumerate(raw_components):
        label = f"runner_build.runtime.linked_components[{index}]"
        component = common.exact_object(raw_component, COMPONENT_FIELDS, label)
        component_id = common.identifier(component["component_id"], f"{label}.component_id")
        common.revision(component["source_revision"], f"{label}.source_revision")
        common.digest(component["source_archive_sha256"], f"{label}.source_archive_sha256")
        common.validate_file_binding(component["artifact"], f"{label}.artifact", input_root, bound_paths)
        if component_id in components:
            raise common.CodecV2Error(f"duplicate linked component {component_id!r}")
        components[component_id] = component
    if list(components) != sorted(components):
        raise common.CodecV2Error("runner linked components must be sorted by component_id")
    expected_runtime_hash = common.canonical_digest(RUNTIME_CONTRACT, runtime)
    if manifest["runtime_sha256"] != expected_runtime_hash:
        raise common.CodecV2Error("runner runtime identity hash mismatch")
    if manifest["manifest_sha256"] != manifest_sha256(manifest):
        raise common.CodecV2Error("runner build manifest self-hash mismatch")
    return RunnerBuildContext(
        manifest=manifest,
        runner_binding=runner_binding,
        components=components,
    )


def load_manifest(path: Path, *, input_root: Path) -> RunnerBuildContext:
    root = common.AnchoredRoot(input_root, "runner build input root")
    try:
        relative = path.relative_to(root.path).as_posix()
    except ValueError as error:
        raise common.CodecV2Error("runner build manifest must be inside its input root") from error
    data = root.file(common.relative_path(relative, "runner build manifest path")).read_verified(
        "runner build manifest", maximum=common.MAX_JSON_BYTES
    )
    return decode_manifest(data, input_root=root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    arguments = parser.parse_args(argv)
    try:
        context = load_manifest(arguments.manifest, input_root=arguments.input_root)
        print(
            f"valid {MANIFEST_ID}: target={context.manifest['target']}, "
            "qualification_only=true, promotion_evidence_eligible=false"
        )
    except common.CodecV2Error as error:
        print(f"runner build manifest validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
