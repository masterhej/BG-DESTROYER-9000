from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from export_tools.corpus import load_manifest

from build_qualification_run import (
    BoundManifestFile,
    DEFAULT_MANIFEST,
    REPOSITORY_ROOT,
    QualificationDescriptorError,
    _prepare_output,
    _bound_manifest_files,
    _write_bound_manifest_file,
    _write_new_atomic,
    _workspace_version,
    build_bundle,
    build_descriptor,
    main,
)


U2NETP_CONTRACT = REPOSITORY_ROOT / "models" / "qualification" / "u2netp.json"
RUN_DESCRIPTOR_SCHEMA = (
    REPOSITORY_ROOT
    / "crates"
    / "bg-qualification"
    / "run-descriptor.schema.json"
)


class QualificationDescriptorTests(unittest.TestCase):
    @staticmethod
    def _runner_files(root: Path, *, revision: str = "1" * 40) -> tuple[Path, Path]:
        runner = root / "bg-qualification"
        runner.write_bytes(b"fixture qualification runner")
        runner_bytes = runner.read_bytes()
        manifest = {
            "schema_version": 1,
            "application": "bg-destroyer-9000",
            "runner": {
                "crate_name": "bg-qualification",
                "version": "0.1.0",
                "revision": revision,
                "revision_binding": (
                    "unbound-development"
                    if revision == "0" * 40
                    else "embedded-build-revision"
                ),
                "target_triple": "x86_64-unknown-linux-gnu",
                "build_profile": "release",
                "rustc_version": "rustc 1.97.1 (fixture)",
                "artifact_sha256": hashlib.sha256(runner_bytes).hexdigest(),
                "artifact_size_bytes": len(runner_bytes),
            },
            "runtime": {
                "engine": "onnxruntime",
                "version": "1.28.0",
                "device": "cpu",
                "queried_build_info": "ORT Build Info: git-branch=rel-1.28.0, git-commit-id=da9b5e3, build type=Release",
                "rust_binding": "ort",
                "rust_binding_version": "2.0.0-rc.13",
                "api_version": 27,
                "linkage": "static",
                "execution_provider": "CPUExecutionProvider",
                "device_selection": "explicit-ort-cpu-ep-device",
                "provider_options": {"cpu_arena": True},
                "session_options": {
                    "graph_optimization_level": "level3",
                    "intra_threads_policy": "logical-cpus-minus-one-clamped-1-8",
                    "intra_threads": 4,
                },
                "source": {
                    "binding": "embedded-build-metadata",
                    "kind": "pyke-prebuilt-archive",
                    "locator": "https://cdn.pyke.io/fixture.tar.lzma2",
                    "revision": "da9b5e364c465de65c49d91e696cd6485270757f",
                    "sha256": "a" * 64,
                    "build_flags": "feature-set=none; static",
                },
            },
        }
        manifest_path = root / "runner-build-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return runner, manifest_path

    def test_schema_is_closed_json_and_workspace_version_is_shared(self) -> None:
        schema = json.loads(RUN_DESCRIPTOR_SCHEMA.read_text(encoding="utf-8"))
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["schema_version"]["const"], 2)
        self.assertEqual(schema["properties"]["removal_strength"]["const"], 50)
        self.assertEqual(_workspace_version(), "0.1.0")

    def test_builder_derives_oriented_dimensions_and_exact_identities(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"fixture graph bytes")
            artifact_bytes = artifact.read_bytes()
            contract = json.loads(U2NETP_CONTRACT.read_text(encoding="utf-8"))
            contract["sha256"] = hashlib.sha256(artifact_bytes).hexdigest()
            contract["size_bytes"] = len(artifact_bytes)
            contract_path = root / "model-contract.json"
            contract_bytes = (json.dumps(contract, indent=2) + "\n").encode("utf-8")
            contract_path.write_bytes(contract_bytes)
            runner, runner_manifest = self._runner_files(root)

            descriptor, manifest_bytes, _ = build_descriptor(
                manifest_path=DEFAULT_MANIFEST,
                model_contract_path=contract_path,
                model_artifact_path=artifact,
                runner_build_manifest_path=runner_manifest,
                runner_binary_path=runner,
                selected_case_ids={"orientation-6"},
            )

        self.assertEqual(descriptor["producer_version"], "0.1.0")
        self.assertEqual(descriptor["removal_strength"], 50)
        self.assertEqual(
            descriptor["model"]["artifact_size_bytes"], len(artifact_bytes)
        )
        self.assertEqual(
            descriptor["model"]["contract_sha256"],
            hashlib.sha256(contract_bytes).hexdigest(),
        )
        self.assertEqual(descriptor["cases"][0]["id"], "orientation-6")
        self.assertEqual(descriptor["cases"][0]["output_width"], 320)
        self.assertEqual(descriptor["cases"][0]["output_height"], 480)
        self.assertEqual(
            descriptor["corpus"]["manifest_sha256"],
            hashlib.sha256(manifest_bytes).hexdigest(),
        )

    def test_builder_rejects_runner_bytes_that_differ_from_build_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"fixture graph bytes")
            contract = json.loads(U2NETP_CONTRACT.read_text(encoding="utf-8"))
            contract["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
            contract["size_bytes"] = artifact.stat().st_size
            contract_path = root / "model-contract.json"
            contract_path.write_text(json.dumps(contract), encoding="utf-8")
            runner, runner_manifest = self._runner_files(root)
            runner.write_bytes(b"tampered qualification runner")

            with self.assertRaisesRegex(
                QualificationDescriptorError,
                "runner binary identity differs from its build manifest",
            ):
                build_descriptor(
                    manifest_path=DEFAULT_MANIFEST,
                    model_contract_path=contract_path,
                    model_artifact_path=artifact,
                    runner_build_manifest_path=runner_manifest,
                    runner_binary_path=runner,
                    selected_case_ids={"orientation-1"},
                )

    def test_builder_rejects_inconsistent_unbound_runtime_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"fixture graph bytes")
            contract = json.loads(U2NETP_CONTRACT.read_text(encoding="utf-8"))
            contract["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
            contract["size_bytes"] = artifact.stat().st_size
            contract_path = root / "model-contract.json"
            contract_path.write_text(json.dumps(contract), encoding="utf-8")
            runner, runner_manifest = self._runner_files(root)
            manifest = json.loads(runner_manifest.read_text(encoding="utf-8"))
            manifest["runtime"]["linkage"] = "unrecorded-development"
            manifest["runtime"]["source"]["binding"] = "unbound-development"
            runner_manifest.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(
                QualificationDescriptorError,
                "unbound runtime source metadata is inconsistent",
            ):
                build_descriptor(
                    manifest_path=DEFAULT_MANIFEST,
                    model_contract_path=contract_path,
                    model_artifact_path=artifact,
                    runner_build_manifest_path=runner_manifest,
                    runner_binary_path=runner,
                    selected_case_ids={"orientation-1"},
                )

    def test_bundle_copies_every_root_bound_file_with_exact_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"fixture graph bytes")
            contract = json.loads(U2NETP_CONTRACT.read_text(encoding="utf-8"))
            contract["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
            contract["size_bytes"] = artifact.stat().st_size
            contract_path = root / "model-contract.json"
            contract_path.write_text(json.dumps(contract), encoding="utf-8")
            runner, runner_manifest = self._runner_files(root)
            runner_manifest_bytes = runner_manifest.read_bytes()

            _, _, bound_files = build_bundle(
                manifest_path=DEFAULT_MANIFEST,
                model_contract_path=contract_path,
                model_artifact_path=artifact,
                runner_build_manifest_path=runner_manifest,
                runner_binary_path=runner,
                selected_case_ids={"orientation-1"},
            )

        by_path = {item.path: item for item in bound_files}
        self.assertEqual(
            set(by_path),
            {
                "metric-contract.json",
                "exact-alpha-attestations.json",
                "commons-catalog.json",
                "runner-build-manifest.json",
            },
        )
        for relative_path, item in by_path.items():
            source = (
                None
                if relative_path == "runner-build-manifest.json"
                else DEFAULT_MANIFEST.parent / relative_path
            )
            self.assertEqual(
                item.data,
                runner_manifest_bytes if source is None else source.read_bytes(),
            )
            self.assertEqual(item.sha256, hashlib.sha256(item.data).hexdigest())
            self.assertEqual(item.size_bytes, len(item.data))

    def test_bound_files_preserve_nested_paths_and_verify_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / "metadata" / "catalogs"
            nested.mkdir(parents=True)
            metric = root / "contracts" / "metric.json"
            metric.parent.mkdir()
            registry = root / "registry.json"
            catalog = nested / "natural.json"
            metric.write_bytes(b"metric")
            registry.write_bytes(b"registry")
            catalog.write_bytes(b"catalog")

            def binding(path: str, data: bytes) -> dict[str, object]:
                return {
                    "path": path,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size_bytes": len(data),
                }

            root_bytes = json.dumps(
                {
                    "metric_contract": binding("contracts/metric.json", b"metric"),
                    "exact_alpha_attestation_registry": binding(
                        "registry.json", b"registry"
                    ),
                    "catalogs": [
                        {
                            "path": "metadata/catalogs/natural.json",
                            "sha256": hashlib.sha256(b"catalog").hexdigest(),
                        }
                    ],
                }
            ).encode("utf-8")
            files = _bound_manifest_files(root / "manifest.json", root_bytes)
            output = root / "output"
            output.mkdir()
            for item in files:
                _write_bound_manifest_file(output, item)

            self.assertEqual(
                (output / "metadata" / "catalogs" / "natural.json").read_bytes(),
                b"catalog",
            )
            self.assertEqual(
                (output / "contracts" / "metric.json").read_bytes(), b"metric"
            )

    def test_bound_file_hash_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("metric.json", "registry.json", "catalog.json"):
                (root / name).write_bytes(name.encode("ascii"))
            root_bytes = json.dumps(
                {
                    "metric_contract": {
                        "path": "metric.json",
                        "sha256": "0" * 64,
                        "size_bytes": len(b"metric.json"),
                    },
                    "exact_alpha_attestation_registry": {
                        "path": "registry.json",
                        "sha256": hashlib.sha256(b"registry.json").hexdigest(),
                        "size_bytes": len(b"registry.json"),
                    },
                    "catalogs": [
                        {
                            "path": "catalog.json",
                            "sha256": hashlib.sha256(b"catalog.json").hexdigest(),
                        }
                    ],
                }
            ).encode("utf-8")
            with self.assertRaisesRegex(
                QualificationDescriptorError, "hash mismatch.*metric.json"
            ):
                _bound_manifest_files(root / "manifest.json", root_bytes)

    def test_bound_paths_reject_traversal_and_casefolded_duplicates(self) -> None:
        valid_sha = hashlib.sha256(b"x").hexdigest()
        for catalogs, pattern in (
            ([{"path": "../escape.json", "sha256": valid_sha}], "unsafe"),
            (
                [
                    {"path": "same.json", "sha256": valid_sha},
                    {"path": "SAME.json", "sha256": valid_sha},
                ],
                "duplicate case-folded",
            ),
        ):
            with (
                self.subTest(catalogs=catalogs),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                root_bytes = json.dumps(
                    {
                        "metric_contract": {
                            "path": "metric.json",
                            "sha256": valid_sha,
                            "size_bytes": 1,
                        },
                        "exact_alpha_attestation_registry": {
                            "path": "registry.json",
                            "sha256": valid_sha,
                            "size_bytes": 1,
                        },
                        "catalogs": catalogs,
                    }
                ).encode("utf-8")
                with self.assertRaisesRegex(QualificationDescriptorError, pattern):
                    _bound_manifest_files(root / "manifest.json", root_bytes)

    def test_bound_dependency_count_is_capped_before_files_are_opened(self) -> None:
        digest = hashlib.sha256(b"x").hexdigest()
        root_bytes = json.dumps(
            {
                "metric_contract": {
                    "path": "metric.json",
                    "sha256": digest,
                    "size_bytes": 1,
                },
                "exact_alpha_attestation_registry": {
                    "path": "registry.json",
                    "sha256": digest,
                    "size_bytes": 1,
                },
                "catalogs": [
                    {"path": f"catalog-{index}.json", "sha256": digest}
                    for index in range(63)
                ],
            }
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(QualificationDescriptorError, "dependency limit"):
                _bound_manifest_files(Path(temporary) / "manifest.json", root_bytes)

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_bound_file_source_rejects_symlink_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.mkdir()
            (target / "catalog.json").write_bytes(b"catalog")
            (root / "linked").symlink_to(target, target_is_directory=True)
            for name in ("metric.json", "registry.json"):
                (root / name).write_bytes(b"x")
            digest = hashlib.sha256(b"x").hexdigest()
            root_bytes = json.dumps(
                {
                    "metric_contract": {
                        "path": "metric.json",
                        "sha256": digest,
                        "size_bytes": 1,
                    },
                    "exact_alpha_attestation_registry": {
                        "path": "registry.json",
                        "sha256": digest,
                        "size_bytes": 1,
                    },
                    "catalogs": [
                        {
                            "path": "linked/catalog.json",
                            "sha256": hashlib.sha256(b"catalog").hexdigest(),
                        }
                    ],
                }
            ).encode("utf-8")
            with self.assertRaisesRegex(QualificationDescriptorError, "symbolic links"):
                _bound_manifest_files(root / "manifest.json", root_bytes)

    def test_output_inside_repository_is_rejected_without_creation(self) -> None:
        output = REPOSITORY_ROOT / ".qualification-test-must-not-exist"
        self.assertFalse(output.exists())
        with self.assertRaisesRegex(QualificationDescriptorError, "outside"):
            _prepare_output(output)
        self.assertFalse(output.exists())

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_output_rejects_a_symlinked_ancestor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real = root / "real"
            real.mkdir()
            linked = root / "linked"
            linked.symlink_to(real, target_is_directory=True)

            with self.assertRaisesRegex(QualificationDescriptorError, "symbolic links"):
                _prepare_output(linked / "output")

            self.assertFalse((real / "output").exists())

    def test_atomic_writer_never_deletes_an_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "evidence.json"
            destination.write_bytes(b"existing evidence")

            with self.assertRaises(FileExistsError):
                _write_new_atomic(destination, b"replacement")

            self.assertEqual(destination.read_bytes(), b"existing evidence")

    def test_bound_writer_never_overwrites_nested_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            item = BoundManifestFile(
                path="nested/catalog.json",
                data=b"new catalog",
                sha256=hashlib.sha256(b"new catalog").hexdigest(),
                size_bytes=len(b"new catalog"),
            )
            _write_bound_manifest_file(output, item)
            with self.assertRaises(FileExistsError):
                _write_bound_manifest_file(output, item)
            self.assertEqual(
                (output / "nested" / "catalog.json").read_bytes(), b"new catalog"
            )

    def test_cli_writes_self_contained_bundle_and_refuses_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"fixture graph bytes")
            contract = json.loads(U2NETP_CONTRACT.read_text(encoding="utf-8"))
            contract["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
            contract["size_bytes"] = artifact.stat().st_size
            contract_path = root / "model-contract.json"
            contract_path.write_text(json.dumps(contract), encoding="utf-8")
            runner, runner_manifest = self._runner_files(root)
            output = root / "bundle"
            arguments = [
                "--model-contract",
                str(contract_path),
                "--model-artifact",
                str(artifact),
                "--runner-build-manifest",
                str(runner_manifest),
                "--runner-binary",
                str(runner),
                "--case-id",
                "orientation-1",
                "--output-directory",
                str(output),
            ]

            self.assertEqual(main(arguments), 0)
            self.assertEqual(
                (output / "corpus-manifest.json").read_bytes(),
                DEFAULT_MANIFEST.read_bytes(),
            )
            bundled_manifest = load_manifest(output / "corpus-manifest.json")
            source_manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
            self.assertEqual(
                bundled_manifest["corpus_id"], source_manifest["corpus_id"]
            )
            for relative_path in (
                "metric-contract.json",
                "exact-alpha-attestations.json",
                "commons-catalog.json",
                "runner-build-manifest.json",
                "run-descriptor.json",
            ):
                self.assertTrue((output / relative_path).is_file(), relative_path)
            descriptor_before = (output / "run-descriptor.json").read_bytes()
            self.assertEqual(main(arguments), 2)
            self.assertEqual(
                (output / "run-descriptor.json").read_bytes(), descriptor_before
            )

    def test_model_artifact_must_match_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "model.onnx"
            artifact.write_bytes(b"different")
            runner, runner_manifest = self._runner_files(root)
            with self.assertRaisesRegex(QualificationDescriptorError, "differs"):
                build_descriptor(
                    manifest_path=DEFAULT_MANIFEST,
                    model_contract_path=U2NETP_CONTRACT,
                    model_artifact_path=artifact,
                    runner_build_manifest_path=runner_manifest,
                    runner_binary_path=runner,
                    selected_case_ids={"orientation-1"},
                )


if __name__ == "__main__":
    unittest.main()
