from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import inventory_source_legal as inventory


def make_archive(
    entries: list[tuple[str, str, bytes]], *, root: str = "source"
) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        root_info = tarfile.TarInfo(root)
        root_info.type = tarfile.DIRTYPE
        root_info.mode = 0o755
        bundle.addfile(root_info)
        for kind, name, payload in entries:
            member = tarfile.TarInfo(name)
            member.mode = 0o644
            if kind == "file":
                member.size = len(payload)
                bundle.addfile(member, io.BytesIO(payload))
            elif kind == "directory":
                member.type = tarfile.DIRTYPE
                bundle.addfile(member)
            elif kind == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = payload.decode("utf-8")
                bundle.addfile(member)
            elif kind == "hardlink":
                member.type = tarfile.LNKTYPE
                member.linkname = payload.decode("utf-8")
                bundle.addfile(member)
            else:
                raise AssertionError(f"unknown synthetic archive entry: {kind}")
    return output.getvalue()


def make_spec(
    data: bytes,
    *,
    root: str = "source",
    required: tuple[str, ...] = ("LICENSE",),
) -> inventory.SourceSpec:
    return inventory.SourceSpec(
        component_id="test-source",
        name="test source",
        role="test-role",
        version="1.2.3",
        immutable_revision="1" * 40,
        source_url="https://example.invalid/source/commit/" + "1" * 40,
        archive_url="https://example.invalid/source.tar.gz",
        archive_sha256=hashlib.sha256(data).hexdigest(),
        archive_size_bytes=len(data),
        license_expression="BSD-2-Clause",
        license_url="https://example.invalid/LICENSE",
        top_level=root,
        required_notice_paths=required,
    )


class SourceLegalInventoryTests(unittest.TestCase):
    def test_classification_is_narrow_and_filename_based(self) -> None:
        expected = {
            "LICENSE": "license",
            "third_party/LICENSE-BSD3": "license",
            "COPYING.txt": "license",
            "doc/PATENTS": "patent",
            "NOTICE.md": "notice",
            "Copyright": "copyright",
            "AUTHORS": "attribution-roster",
            "CONTRIBUTORS.txt": "attribution-roster",
            "third_party/README.libaom": "third-party-readme-notice",
        }
        for path, classification in expected.items():
            with self.subTest(path=path):
                self.assertEqual(
                    inventory.classify_notice_path(path), classification
                )
        for path in ("README.md", "src/license_parser.c", "licensed.txt"):
            with self.subTest(path=path):
                self.assertIsNone(inventory.classify_notice_path(path))

    def test_inspection_selects_raw_payloads_without_extracting_paths(self) -> None:
        license_data = b"license text\n"
        readme_data = b"third party provenance\n"
        data = make_archive(
            [
                ("file", "source/LICENSE", license_data),
                ("directory", "source/third_party", b""),
                ("file", "source/third_party/README.libaom", readme_data),
                ("file", "source/src/code.c", b"int main(void) { return 0; }\n"),
            ]
        )
        report, payloads = inventory.inspect_archive(data, make_spec(data))
        members = report["selection"]["members"]
        self.assertEqual(
            [item["source_relative_path"] for item in members],
            ["LICENSE", "third_party/README.libaom"],
        )
        self.assertEqual(set(payloads.values()), {license_data, readme_data})
        self.assertEqual(report["member_index"]["member_count"], 5)
        self.assertEqual(report["member_index"]["regular_member_count"], 3)
        self.assertEqual(
            report["selection"]["contract"], inventory.SELECTION_CONTRACT
        )

    def test_archive_identity_rejects_size_and_hash_changes(self) -> None:
        data = make_archive([("file", "source/LICENSE", b"license\n")])
        spec = make_spec(data)
        with self.assertRaisesRegex(inventory.InventoryError, "size mismatch"):
            inventory.inspect_archive(data + b"x", spec)
        wrong_hash = replace(spec, archive_sha256="0" * 64)
        with self.assertRaisesRegex(inventory.InventoryError, "hash mismatch"):
            inventory.inspect_archive(data, wrong_hash)

    def test_archive_rejects_traversal_absolute_backslash_and_noncanonical_paths(
        self,
    ) -> None:
        unsafe_paths = (
            "source/../escape/LICENSE",
            "/source/LICENSE",
            "source\\LICENSE",
            "source//LICENSE",
        )
        for unsafe in unsafe_paths:
            with self.subTest(path=unsafe):
                data = make_archive([("file", unsafe, b"license\n")])
                with self.assertRaisesRegex(
                    inventory.InventoryError, "unsafe|nonportable"
                ):
                    inventory.inspect_archive(data, make_spec(data))

    def test_archive_rejects_duplicate_normalized_paths(self) -> None:
        data = make_archive(
            [
                ("file", "source/LICENSE", b"first"),
                ("file", "source/LICENSE", b"second"),
            ]
        )
        with self.assertRaisesRegex(inventory.InventoryError, "duplicate path"):
            inventory.inspect_archive(data, make_spec(data))

    def test_archive_rejects_links(self) -> None:
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                data = make_archive(
                    [
                        ("file", "source/LICENSE", b"license\n"),
                        (kind, "source/linked", b"source/LICENSE"),
                    ]
                )
                with self.assertRaisesRegex(
                    inventory.InventoryError, "unsupported member type"
                ):
                    inventory.inspect_archive(data, make_spec(data))

    def test_archive_rejects_member_count_member_size_and_aggregate_size(self) -> None:
        data = make_archive(
            [
                ("file", "source/LICENSE", b"abc"),
                ("file", "source/other", b"de"),
            ]
        )
        spec = make_spec(data)
        with mock.patch.object(inventory, "MAX_ARCHIVE_MEMBERS", 2):
            with self.assertRaisesRegex(inventory.InventoryError, "member-count"):
                inventory.inspect_archive(data, spec)
        with mock.patch.object(inventory, "MAX_REGULAR_MEMBER_BYTES", 2):
            with self.assertRaisesRegex(inventory.InventoryError, "member exceeds"):
                inventory.inspect_archive(data, spec)
        with mock.patch.object(inventory, "MAX_EXPANDED_BYTES", 4):
            with self.assertRaisesRegex(inventory.InventoryError, "expanded-byte"):
                inventory.inspect_archive(data, spec)

    def test_archive_rejects_selected_member_and_selected_aggregate_size(self) -> None:
        data = make_archive(
            [
                ("file", "source/LICENSE", b"abc"),
                ("file", "source/NOTICE", b"de"),
            ]
        )
        spec = make_spec(data)
        with mock.patch.object(inventory, "MAX_SELECTED_MEMBER_BYTES", 2):
            with self.assertRaisesRegex(
                inventory.InventoryError, "selected legal member"
            ):
                inventory.inspect_archive(data, spec)
        with mock.patch.object(inventory, "MAX_SELECTED_TOTAL_BYTES", 4):
            with self.assertRaisesRegex(inventory.InventoryError, "aggregate byte"):
                inventory.inspect_archive(data, spec)

    def test_archive_requires_exact_root_and_required_legal_paths(self) -> None:
        data = make_archive([("file", "source/NOTICE", b"notice\n")])
        with self.assertRaisesRegex(inventory.InventoryError, "required legal"):
            inventory.inspect_archive(data, make_spec(data))

        no_root = io.BytesIO()
        with tarfile.open(fileobj=no_root, mode="w:gz") as bundle:
            member = tarfile.TarInfo("source/LICENSE")
            payload = b"license\n"
            member.size = len(payload)
            bundle.addfile(member, io.BytesIO(payload))
        no_root_data = no_root.getvalue()
        with self.assertRaisesRegex(inventory.InventoryError, "top-level source"):
            inventory.inspect_archive(no_root_data, make_spec(no_root_data))

    def test_archive_path_requires_absolute_external_no_symlink_exact_file(
        self,
    ) -> None:
        data = make_archive([("file", "source/LICENSE", b"license\n")])
        spec = make_spec(data)
        with (
            tempfile.TemporaryDirectory() as repository_dir,
            tempfile.TemporaryDirectory() as input_dir,
        ):
            repository = Path(repository_dir)
            archive = Path(input_dir) / "source.tar.gz"
            archive.write_bytes(data)
            with mock.patch.object(inventory, "REPOSITORY_ROOT", repository):
                self.assertEqual(inventory.read_archive(str(archive), spec), data)
                with self.assertRaisesRegex(inventory.InventoryError, "absolute"):
                    inventory.read_archive("source.tar.gz", spec)
                link = Path(input_dir) / "source-link.tar.gz"
                link.symlink_to(archive)
                with self.assertRaisesRegex(inventory.InventoryError, "symlink"):
                    inventory.read_archive(str(link), spec)
                changed = Path(input_dir) / "changed.tar.gz"
                changed.write_bytes(data + b"changed")
                with self.assertRaisesRegex(inventory.InventoryError, "size mismatch"):
                    inventory.read_archive(str(changed), spec)

                in_repository = repository / "source.tar.gz"
                in_repository.write_bytes(data)
                with self.assertRaisesRegex(inventory.InventoryError, "outside"):
                    inventory.read_archive(str(in_repository), spec)

    def test_current_registry_binding_is_validated_and_content_addressed(self) -> None:
        candidate, binding = inventory.load_registry_binding()
        self.assertEqual(candidate["candidate_id"], inventory.CANDIDATE_ID)
        self.assertEqual(
            binding["candidate"]["record_sha256"],
            binding["candidate"]["computed_record_sha256"],
        )
        registry_data = inventory.REGISTRY_PATH.read_bytes()
        self.assertEqual(
            binding["registry"]["sha256"], hashlib.sha256(registry_data).hexdigest()
        )
        self.assertFalse(
            binding["registry"]["promotion_interlock"]["promotion_enabled"]
        )

    def test_registry_source_identity_drift_fails_closed(self) -> None:
        registry = json.loads(inventory.REGISTRY_PATH.read_text(encoding="utf-8"))
        candidate = next(
            item
            for item in registry["candidates"]
            if item["candidate_id"] == inventory.CANDIDATE_ID
        )
        candidate["source_components"][0]["source_archive"]["sha256"] = "0" * 64
        candidate["record_sha256"] = inventory.validate_registry.record_sha256(
            candidate
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.json"
            path.write_text(json.dumps(registry), encoding="utf-8")
            with mock.patch.object(inventory, "REGISTRY_PATH", path):
                with self.assertRaisesRegex(
                    inventory.InventoryError, "source contract"
                ):
                    inventory.load_registry_binding()

    def test_producer_binds_all_direct_source_files(self) -> None:
        producer = inventory.producer_identity()
        self.assertEqual(
            set(producer["source_files"]),
            {"driver", "registry_validator", "verified_file_reader"},
        )
        self.assertFalse(
            producer["runtime"]["transitive_python_runtime_fully_content_addressed"]
        )
        for identity in producer["source_files"].values():
            self.assertEqual(len(identity["sha256"]), 64)
            self.assertGreater(identity["size_bytes"], 0)

    def test_inventory_has_only_negative_approval_and_promotion_claims(self) -> None:
        data = make_archive([("file", "source/LICENSE", b"license\n")])
        spec = make_spec(data)
        source_record = inventory._component_contract(spec)
        source_record["required_build_options"] = ["-DTEST=OFF"]
        candidate = {"source_components": [source_record]}
        with mock.patch.object(
            inventory, "SOURCE_SPECS", {spec.component_id: spec}
        ), mock.patch.object(
            inventory,
            "producer_identity",
            return_value={"inventory_id": inventory.INVENTORY_ID},
        ):
            report, payloads = inventory.build_inventory(
                candidate, {"registry": {}, "candidate": {}}, {spec.component_id: data}
            )
        self.assertTrue(report["diagnostic_only"])
        for key in (
            "release_runnable",
            "promotion_evidence_eligible",
            "candidate_promotion_claim",
            "human_legal_approval_claim",
            "code_license_approval_claim",
            "binary_redistribution_approval_claim",
            "patent_approval_claim",
            "complete_notices_claim",
            "sbom_claim",
        ):
            self.assertFalse(report[key], key)
        self.assertEqual(len(payloads), 1)

    def test_external_write_is_content_addressed_read_only_and_deduplicated(
        self,
    ) -> None:
        report = {
            "schema_version": 1,
            "diagnostic_only": True,
            "promotion_evidence_eligible": False,
        }
        payload = b"same legal payload\n"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as parent:
            output = Path(parent) / "inventory"
            result = inventory.write_inventory(
                str(output), report, {digest: payload}
            )
            inventory_path = Path(result["inventory_path"])
            self.assertTrue(inventory_path.is_file())
            self.assertEqual(
                hashlib.sha256(inventory_path.read_bytes()).hexdigest(),
                result["sha256"],
            )
            payload_path = (
                output
                / "payloads"
                / "sha256"
                / digest[:2]
                / f"{digest}.source-member"
            )
            self.assertEqual(payload_path.read_bytes(), payload)
            self.assertEqual(result["payload_count"], 1)
            self.assertEqual(os.stat(inventory_path).st_mode & 0o777, 0o400)
            self.assertEqual(os.stat(payload_path).st_mode & 0o777, 0o400)

    def test_output_root_rejects_existing_symlink_relative_and_repository_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            existing = parent / "existing"
            existing.mkdir()
            with self.assertRaisesRegex(inventory.InventoryError, "new path"):
                inventory._prepare_output_root(str(existing))
            with self.assertRaisesRegex(inventory.InventoryError, "absolute"):
                inventory._prepare_output_root("relative-output")
            link = parent / "link"
            link.symlink_to(existing, target_is_directory=True)
            with self.assertRaisesRegex(inventory.InventoryError, "symlink"):
                inventory._prepare_output_root(str(link / "child"))

            repository = parent / "repository"
            repository.mkdir()
            with mock.patch.object(inventory, "REPOSITORY_ROOT", repository):
                with self.assertRaisesRegex(inventory.InventoryError, "outside"):
                    inventory._prepare_output_root(str(repository / "evidence"))


if __name__ == "__main__":
    unittest.main()
