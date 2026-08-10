from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_avif_raster_fixture as fixture


def empty_bundle_root(parent: Path, name: str = "bundle") -> Path:
    root = parent / name
    root.mkdir(mode=0o700)
    return root


def bundle_files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class AvifRasterFixtureGeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.interpreter_flags = mock.patch.object(
            fixture,
            "_interpreter_execution_flags",
            return_value=dict(fixture.REQUIRED_INTERPRETER_FLAGS),
        )
        self.interpreter_flags.start()

    def tearDown(self) -> None:
        self.interpreter_flags.stop()

    def test_frozen_pixel_contract_has_every_alpha_and_dirty_hidden_rgb(self) -> None:
        rgba8, alpha8 = fixture.generate_pixels()
        facts = fixture._pixel_facts(rgba8, alpha8)

        self.assertEqual(len(rgba8), 37 * 29 * 4)
        self.assertEqual(len(alpha8), 37 * 29)
        self.assertEqual(rgba8[3::4], alpha8)
        self.assertEqual(set(alpha8), set(range(256)))
        self.assertEqual(
            hashlib.sha256(rgba8).hexdigest(),
            fixture.EXPECTED_RGBA8_SHA256,
        )
        self.assertEqual(
            hashlib.sha256(alpha8).hexdigest(), fixture.EXPECTED_ALPHA8_SHA256
        )
        self.assertEqual(facts["alpha"]["zero_sample_count"], 62)
        self.assertEqual(facts["alpha"]["partial_sample_count"], 940)
        self.assertEqual(facts["alpha"]["full_sample_count"], 71)
        self.assertEqual(
            facts["hidden_rgb_at_zero_alpha"]["distinct_sample_count"], 62
        )

        hidden_rgb = [
            rgba8[index * 4 : index * 4 + 3]
            for index, alpha in enumerate(alpha8)
            if alpha == 0
        ]
        self.assertTrue(hidden_rgb)
        self.assertTrue(all(sample != b"\x00\x00\x00" for sample in hidden_rgb))

        def pixel(x: int, y: int) -> tuple[int, int, int, int]:
            offset = (y * fixture.WIDTH + x) * 4
            return tuple(rgba8[offset : offset + 4])  # type: ignore[return-value]

        self.assertEqual(pixel(0, 0), (17, 31, 174, 0))
        self.assertEqual(pixel(4, 4), (249, 39, 31, 0))
        self.assertEqual(pixel(18, 14), (66, 74, 235, 0))
        self.assertEqual(pixel(36, 28), (25, 251, 120, 255))
        self.assertTrue(
            all(alpha8[y * fixture.WIDTH + x] == 0 for y in range(5) for x in range(5))
        )
        self.assertTrue(
            all(
                alpha8[y * fixture.WIDTH + x] == 255
                for y in range(23, 29)
                for x in range(31, 37)
            )
        )
        self.assertTrue(
            all(alpha8[14 * fixture.WIDTH + x] in {0, 255} for x in range(37))
        )
        self.assertTrue(
            all(alpha8[y * fixture.WIDTH + 18] in {0, 255} for y in range(29))
        )

    def test_bundle_is_canonical_content_addressed_and_fsynced(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-fixture-") as directory:
            root = empty_bundle_root(Path(directory))
            original_fsync = os.fsync
            with mock.patch.object(
                fixture.os,
                "fsync",
                wraps=original_fsync,
            ) as fsync:
                result = fixture.generate_bundle(str(root))

            self.assertTrue(result["verified"])
            self.assertTrue(result["definition_input_only"])
            self.assertFalse(result["promotion_evidence_eligible"])
            self.assertGreaterEqual(fsync.call_count, 9)

            files = bundle_files(root)
            self.assertEqual(len(files), 4)
            self.assertFalse(any(".tmp-" in path for path in files))
            self.assertIn(
                "artifacts/source-rgba8."
                f"{fixture.EXPECTED_RGBA8_SHA256}.rgba8",
                files,
            )
            self.assertIn(
                "artifacts/source-alpha8."
                f"{fixture.EXPECTED_ALPHA8_SHA256}.alpha8",
                files,
            )

            report_data = files[result["report_path"]]
            report = json.loads(report_data)
            self.assertEqual(report["schema_version"], 2)
            self.assertEqual(
                report["report_id"],
                "bgd-procedural-raster-generation-report-v2",
            )
            self.assertEqual(
                fixture.canonical_json_bytes(report, newline=True), report_data
            )
            unsealed = dict(report)
            self_hash = unsealed.pop("report_sha256")
            self.assertEqual(fixture.object_sha256(unsealed), self_hash)
            self.assertEqual(self_hash, result["report_self_sha256"])
            self.assertEqual(
                hashlib.sha256(report_data).hexdigest(),
                result["report_file_sha256"],
            )
            self.assertNotEqual(
                result["report_self_sha256"],
                result["report_file_sha256"],
            )
            self.assertEqual(set(report["claims"].values()), {False})
            self.assertEqual(
                report["network_contract"],
                {
                    "declared_source_network_operations": [],
                    "network_isolation_enforced": False,
                    "runtime_network_observation_performed": False,
                },
            )
            self.assertEqual(
                report["producer"]["script"]["sha256"],
                hashlib.sha256(fixture.SCRIPT_PATH.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                report["producer"]["interpreter"]["executable"]["sha256"],
                hashlib.sha256(Path("/proc/self/exe").read_bytes()).hexdigest(),
            )
            self.assertEqual(
                report["producer"]["interpreter"]["execution_flags"],
                fixture.REQUIRED_INTERPRETER_FLAGS,
            )

            recipe_path = report["recipe"]["path"]
            recipe_data = files[recipe_path]
            self.assertEqual(json.loads(recipe_data)["schema_version"], 1)
            self.assertEqual(
                fixture.canonical_json_bytes(json.loads(recipe_data), newline=True),
                recipe_data,
            )
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o222, 0)

    def test_two_roots_produce_byte_identical_bundles(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-repeat-") as directory:
            parent = Path(directory)
            first = empty_bundle_root(parent, "first")
            second = empty_bundle_root(parent, "second")
            first_result = fixture.generate_bundle(str(first))
            second_result = fixture.generate_bundle(str(second))

            first_without_root = dict(first_result)
            second_without_root = dict(second_result)
            del first_without_root["output_root"]
            del second_without_root["output_root"]
            self.assertEqual(first_without_root, second_without_root)
            self.assertEqual(bundle_files(first), bundle_files(second))

    def test_verifier_rejects_tamper_and_bound_artifact_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-tamper-") as directory:
            parent = Path(directory)
            tampered = empty_bundle_root(parent, "tampered")
            result = fixture.generate_bundle(str(tampered))
            report = json.loads((tampered / result["report_path"]).read_bytes())
            rgba_path = tampered / report["artifacts"]["source_straight_rgba8"]["path"]
            original = rgba_path.read_bytes()
            rgba_path.chmod(0o600)
            rgba_path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            with self.assertRaisesRegex(fixture.FixtureGenerationError, "hash"):
                fixture.verify_bundle(str(tampered))

            linked = empty_bundle_root(parent, "linked")
            linked_result = fixture.generate_bundle(str(linked))
            linked_report = json.loads(
                (linked / linked_result["report_path"]).read_bytes()
            )
            alpha_path = (
                linked
                / linked_report["artifacts"]["derived_alpha8_plane"]["path"]
            )
            external = parent / "external-alpha"
            external.write_bytes(alpha_path.read_bytes())
            alpha_path.unlink()
            alpha_path.symlink_to(external)
            with self.assertRaisesRegex(
                fixture.FixtureGenerationError,
                "regular file|symlink",
            ):
                fixture.verify_bundle(str(linked))

    def test_artifact_bindings_require_exact_contract_and_hash_filename(self) -> None:
        _, alpha8 = fixture.generate_pixels()
        digest = fixture.sha256_bytes(alpha8)
        name = f"source-alpha8.{digest}.alpha8"
        with tempfile.TemporaryDirectory(prefix="bgd-raster-binding-") as directory:
            root = Path(directory)
            path = root / name
            path.write_bytes(alpha8)
            descriptor = os.open(root, fixture._directory_open_flags())
            identity = {
                "artifact_contract": (
                    "raw-alpha8-extracted-from-source-rgba8-v1"
                ),
                "path": f"artifacts/{name}",
                "sha256": digest,
                "size_bytes": len(alpha8),
            }
            arguments = {
                "label": "derived alpha8 artifact",
                "maximum": fixture.ALPHA8_SIZE_BYTES,
                "expected_contract": (
                    "raw-alpha8-extracted-from-source-rgba8-v1"
                ),
                "filename_prefix": "source-alpha8.",
                "filename_suffix": ".alpha8",
            }
            try:
                self.assertEqual(
                    fixture._verify_identity(descriptor, identity, **arguments),
                    alpha8,
                )
                wrong_contract = dict(identity)
                wrong_contract["artifact_contract"] = "unreviewed-contract"
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "contract changed",
                ):
                    fixture._verify_identity(
                        descriptor,
                        wrong_contract,
                        **arguments,
                    )
                wrong_name = dict(identity)
                wrong_name["path"] = "artifacts/not-content-addressed.alpha8"
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "content-addressed",
                ):
                    fixture._verify_identity(
                        descriptor,
                        wrong_name,
                        **arguments,
                    )
            finally:
                os.close(descriptor)

    def test_output_root_rejects_relative_noncanonical_symlink_and_nonempty_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-paths-") as directory:
            parent = Path(directory)
            with self.assertRaisesRegex(fixture.FixtureGenerationError, "absolute"):
                fixture.generate_bundle("relative-bundle")

            canonical = empty_bundle_root(parent, "canonical")
            noncanonical = str(parent / "other" / ".." / "canonical")
            with self.assertRaisesRegex(
                fixture.FixtureGenerationError,
                "lexically normalized",
            ):
                fixture.generate_bundle(noncanonical)

            real = empty_bundle_root(parent, "real")
            linked = parent / "linked"
            linked.symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(fixture.FixtureGenerationError, "symlink"):
                fixture.generate_bundle(str(linked))

            occupied = empty_bundle_root(parent, "occupied")
            sentinel = occupied / "keep"
            sentinel.write_bytes(b"preserve me")
            with self.assertRaisesRegex(fixture.FixtureGenerationError, "empty"):
                fixture.generate_bundle(str(occupied))
            self.assertEqual(sentinel.read_bytes(), b"preserve me")

            not_directory = parent / "not-directory"
            not_directory.write_bytes(b"file")
            with self.assertRaisesRegex(fixture.FixtureGenerationError, "directory"):
                fixture.generate_bundle(str(not_directory))

    def test_output_root_rejects_repository_containment_both_directions(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-repository-") as directory:
            outer = Path(directory)
            repository = outer / "repository"
            repository.mkdir()
            contained = empty_bundle_root(repository, "contained")
            with mock.patch.object(fixture, "REPOSITORY_ROOT", repository):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "disjoint|outside",
                ):
                    fixture._open_external_root(
                        str(contained),
                        require_empty=True,
                        for_writes=True,
                    )

            ancestor = outer / "ancestor"
            ancestor.mkdir()
            nested_repository = ancestor / "repository"
            nested_repository.mkdir()
            with mock.patch.object(fixture, "REPOSITORY_ROOT", nested_repository):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "disjoint|outside",
                ):
                    fixture._open_external_root(
                        str(ancestor),
                        require_empty=True,
                        for_writes=True,
                    )

    def test_atomic_publish_sets_mode_before_sync_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-atomic-") as directory:
            root = Path(directory)
            descriptor = os.open(root, fixture._directory_open_flags())
            original_fchmod = os.fchmod
            original_fsync = os.fsync
            original_link = os.link
            original_unlink = os.unlink
            events: list[str] = []

            def observed_fchmod(file_descriptor: int, mode: int) -> None:
                events.append("fchmod")
                original_fchmod(file_descriptor, mode)

            def observed_fsync(file_descriptor: int) -> None:
                events.append("fsync")
                original_fsync(file_descriptor)

            def observed_link(*args: object, **kwargs: object) -> None:
                events.append("link")
                original_link(*args, **kwargs)  # type: ignore[arg-type]

            def observed_unlink(*args: object, **kwargs: object) -> None:
                events.append("unlink")
                original_unlink(*args, **kwargs)  # type: ignore[arg-type]

            try:
                with mock.patch.object(
                    fixture.os,
                    "fchmod",
                    side_effect=observed_fchmod,
                ), mock.patch.object(
                    fixture.os,
                    "fsync",
                    side_effect=observed_fsync,
                ), mock.patch.object(
                    fixture.os,
                    "link",
                    side_effect=observed_link,
                ), mock.patch.object(
                    fixture.os,
                    "unlink",
                    side_effect=observed_unlink,
                ):
                    fixture._atomic_publish_at(descriptor, "new.bin", b"new")
                self.assertEqual(
                    events,
                    ["fchmod", "fsync", "link", "unlink", "fsync"],
                )
                self.assertEqual((root / "new.bin").read_bytes(), b"new")

                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "without overwrite",
                ):
                    fixture._atomic_publish_at(descriptor, "new.bin", b"replacement")
                self.assertEqual((root / "new.bin").read_bytes(), b"new")
                self.assertFalse(any(".tmp-" in path.name for path in root.iterdir()))
            finally:
                os.close(descriptor)

    def test_root_replacement_before_descriptor_anchor_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-root-race-") as directory:
            parent = Path(directory)
            root = empty_bundle_root(parent)
            original_open_chain = fixture._open_directory_chain
            moved = parent / "moved"
            replaced = False

            def replace_then_open(path: Path, label: str) -> int:
                nonlocal replaced
                if not replaced and path == root:
                    root.rename(moved)
                    root.mkdir()
                    replaced = True
                return original_open_chain(path, label)

            with mock.patch.object(
                fixture,
                "_open_directory_chain",
                side_effect=replace_then_open,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "changed before|no longer selects|revalidate anchored",
                ):
                    fixture.generate_bundle(str(root))

            self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(list(moved.iterdir()), [])

    def test_parent_replacement_after_anchor_fails_final_membership_check(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-parent-race-") as directory:
            outer = Path(directory)
            parent = outer / "parent"
            parent.mkdir()
            root = empty_bundle_root(parent)
            fixture.generate_bundle(str(root))

            original_verify = fixture._verify_bundle_at
            moved_parent = outer / "moved-parent"
            replaced = False

            def replace_then_verify(
                root_fd: int,
                artifacts_fd: int,
            ) -> dict[str, object]:
                nonlocal replaced
                if not replaced:
                    parent.rename(moved_parent)
                    parent.mkdir()
                    (parent / "bundle").mkdir()
                    replaced = True
                return original_verify(root_fd, artifacts_fd)

            with mock.patch.object(
                fixture,
                "_verify_bundle_at",
                side_effect=replace_then_verify,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "no longer selects|revalidate anchored",
                ):
                    fixture.verify_bundle(str(root))

            self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(len(bundle_files(moved_parent / "bundle")), 4)

    def test_verification_rejects_replaced_artifact_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-child-verify-") as directory:
            parent = Path(directory)
            root = empty_bundle_root(parent)
            fixture.generate_bundle(str(root))
            original_open_child = fixture._open_child_directory
            detached = parent / "detached-artifacts"
            replacement = root / "artifacts"
            replaced = False

            def open_then_replace(
                parent_fd: int,
                name: str,
                label: str,
            ) -> int:
                nonlocal replaced
                descriptor = original_open_child(parent_fd, name, label)
                if not replaced and name == "artifacts":
                    replacement.rename(detached)
                    replacement.mkdir()
                    (replacement / "caller-entry").write_bytes(b"preserve me")
                    replaced = True
                return descriptor

            with mock.patch.object(
                fixture,
                "_open_child_directory",
                side_effect=open_then_replace,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "artifact directory.*no longer selects",
                ):
                    fixture.verify_bundle(str(root))

            self.assertEqual(
                (replacement / "caller-entry").read_bytes(),
                b"preserve me",
            )
            self.assertEqual(len(bundle_files(detached)), 2)

    def test_generation_rejects_replaced_artifact_directory_and_rolls_back_own_files(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-child-generate-") as directory:
            parent = Path(directory)
            root = empty_bundle_root(parent)
            original_publish = fixture._atomic_publish_at
            detached = parent / "detached-artifacts"
            replacement = root / "artifacts"
            replaced = False

            def publish_then_replace(*args: object, **kwargs: object) -> None:
                nonlocal replaced
                original_publish(*args, **kwargs)  # type: ignore[arg-type]
                if not replaced:
                    replacement.rename(detached)
                    replacement.mkdir()
                    (replacement / "caller-entry").write_bytes(b"preserve me")
                    replaced = True

            with mock.patch.object(
                fixture,
                "_atomic_publish_at",
                side_effect=publish_then_replace,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    (
                        "artifact directory.*no longer selects.*"
                        "safe rollback incomplete"
                    ),
                ):
                    fixture.generate_bundle(str(root))

            self.assertEqual(
                (replacement / "caller-entry").read_bytes(),
                b"preserve me",
            )
            self.assertEqual(bundle_files(detached), {})
            self.assertEqual(
                sorted(path.relative_to(root).as_posix() for path in root.rglob("*")),
                ["artifacts", "artifacts/caller-entry"],
            )

    def test_cli_requires_isolated_no_site_execution(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-isolated-") as directory:
            root = empty_bundle_root(Path(directory))
            fixture.generate_bundle(str(root))

            plain = subprocess.run(
                [
                    sys.executable,
                    str(fixture.SCRIPT_PATH),
                    "--verify-root",
                    str(root),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(plain.returncode, 1)
            self.assertIn("python3 -I -S", plain.stderr)

            isolated = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(fixture.SCRIPT_PATH),
                    "--verify-root",
                    str(root),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(isolated.returncode, 0, isolated.stderr)
            self.assertTrue(json.loads(isolated.stdout)["verified"])

    def test_producer_binds_proc_executable_and_rejects_script_mutation(self) -> None:
        baseline = fixture.producer_identity()
        with tempfile.TemporaryDirectory(prefix="bgd-raster-producer-") as directory:
            root = Path(directory)
            fake_executable = root / "not-python"
            fake_executable.write_bytes(b"not a Python executable")
            with mock.patch.object(
                fixture.sys,
                "executable",
                str(fake_executable),
            ):
                observed = fixture.producer_identity()
            self.assertEqual(observed, baseline)
            self.assertEqual(
                observed["interpreter"]["executable"]["path"],
                str(Path("/proc/self/exe").resolve(strict=True)),
            )

            script_copy = root / "generate-copy.py"
            script_copy.write_bytes(fixture.SCRIPT_BYTES_AT_MODULE_INITIALIZATION)
            script_copy.write_bytes(b"# changed after module initialization\n")
            with mock.patch.object(fixture, "SCRIPT_PATH", script_copy):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "changed after module initialization",
                ):
                    fixture.producer_identity()

    def test_descriptor_preflight_rejects_missing_directory_flag(self) -> None:
        with mock.patch.object(fixture.os, "O_DIRECTORY", None):
            with self.assertRaisesRegex(
                fixture.FixtureGenerationError,
                "no-follow descriptor-anchored",
            ):
                fixture._require_descriptor_platform(for_writes=True)

    def test_root_membership_mutation_during_verification_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-membership-") as directory:
            root = empty_bundle_root(Path(directory))
            fixture.generate_bundle(str(root))
            _, root_fd = fixture._open_external_root(
                str(root),
                require_empty=False,
                for_writes=False,
            )
            artifacts_fd = fixture._open_child_directory(
                root_fd,
                "artifacts",
                "artifact directory",
            )
            original_read = fixture._read_regular_at
            injected = False

            def inject_after_initial_listing(
                directory_fd: int,
                name: str,
                label: str,
                *,
                maximum: int,
            ) -> bytes:
                nonlocal injected
                data = original_read(
                    directory_fd,
                    name,
                    label,
                    maximum=maximum,
                )
                if not injected and directory_fd == root_fd:
                    injected_fd = os.open(
                        "unexpected",
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        0o600,
                        dir_fd=root_fd,
                    )
                    try:
                        os.write(injected_fd, b"x")
                    finally:
                        os.close(injected_fd)
                    injected = True
                return data

            try:
                with mock.patch.object(
                    fixture,
                    "_read_regular_at",
                    side_effect=inject_after_initial_listing,
                ):
                    with self.assertRaisesRegex(
                        fixture.FixtureGenerationError,
                        "membership changed",
                    ):
                        fixture._verify_bundle_at(root_fd, artifacts_fd)
            finally:
                os.close(artifacts_fd)
                os.close(root_fd)

    def test_self_consistent_report_and_recipe_tamper_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-json-tamper-") as directory:
            parent = Path(directory)
            report_root = empty_bundle_root(parent, "report")
            report_result = fixture.generate_bundle(str(report_root))
            report_path = report_root / report_result["report_path"]
            report = json.loads(report_path.read_bytes())
            report["claims"]["candidate_promotion_claim"] = True
            del report["report_sha256"]
            report = fixture._seal_report(report)
            report_data = fixture.canonical_json_bytes(report, newline=True)
            report_path.unlink()
            updated_report_path = (
                report_root
                / f"generation-report.{report['report_sha256']}.json"
            )
            updated_report_path.write_bytes(report_data)
            with self.assertRaisesRegex(
                fixture.FixtureGenerationError,
                "contract or producer changed",
            ):
                fixture.verify_bundle(str(report_root))

            recipe_root = empty_bundle_root(parent, "recipe")
            recipe_result = fixture.generate_bundle(str(recipe_root))
            old_report_path = recipe_root / recipe_result["report_path"]
            recipe_report = json.loads(old_report_path.read_bytes())
            old_recipe_path = recipe_root / recipe_report["recipe"]["path"]
            recipe = json.loads(old_recipe_path.read_bytes())
            recipe["purpose"] = "tampered-purpose"
            recipe_data = fixture.canonical_json_bytes(recipe, newline=True)
            recipe_sha256 = fixture.sha256_bytes(recipe_data)
            recipe_name = f"recipe.{recipe_sha256}.json"
            recipe_report["recipe"] = fixture._identity(
                recipe_data,
                path=recipe_name,
            )
            del recipe_report["report_sha256"]
            recipe_report = fixture._seal_report(recipe_report)
            updated_report_data = fixture.canonical_json_bytes(
                recipe_report,
                newline=True,
            )
            old_report_path.unlink()
            old_recipe_path.unlink()
            (recipe_root / recipe_name).write_bytes(recipe_data)
            (
                recipe_root
                / f"generation-report.{recipe_report['report_sha256']}.json"
            ).write_bytes(updated_report_data)
            with self.assertRaisesRegex(
                fixture.FixtureGenerationError,
                "recipe contract changed",
            ):
                fixture.verify_bundle(str(recipe_root))

    def test_publication_failure_rolls_back_created_entries_and_syncs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-rollback-") as directory:
            root = empty_bundle_root(Path(directory))
            original_publish = fixture._atomic_publish_at
            original_sync = fixture._fsync_directory
            publication_count = 0
            sync_labels: list[str] = []

            def fail_third_publication(*args: object, **kwargs: object) -> None:
                nonlocal publication_count
                publication_count += 1
                if publication_count == 3:
                    raise fixture.FixtureGenerationError(
                        "injected publication failure"
                    )
                original_publish(*args, **kwargs)  # type: ignore[arg-type]

            def observe_sync(descriptor: int, label: str) -> None:
                sync_labels.append(label)
                original_sync(descriptor, label)

            with mock.patch.object(
                fixture,
                "_atomic_publish_at",
                side_effect=fail_third_publication,
            ), mock.patch.object(
                fixture,
                "_fsync_directory",
                side_effect=observe_sync,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "injected publication failure",
                ):
                    fixture.generate_bundle(str(root))

            self.assertEqual(list(root.iterdir()), [])
            self.assertIn("artifact directory after rollback", sync_labels)
            self.assertIn("bundle root after rollback", sync_labels)
            self.assertTrue(fixture.generate_bundle(str(root))["verified"])

    def test_rollback_preserves_a_concurrently_added_caller_entry(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-rollback-entry-") as directory:
            root = empty_bundle_root(Path(directory))
            original_publish = fixture._atomic_publish_at
            publication_count = 0
            sentinel = root / "caller-entry"

            def inject_entry_then_fail(*args: object, **kwargs: object) -> None:
                nonlocal publication_count
                publication_count += 1
                if publication_count == 3:
                    sentinel.write_bytes(b"preserve me")
                    raise fixture.FixtureGenerationError(
                        "injected publication failure"
                    )
                original_publish(*args, **kwargs)  # type: ignore[arg-type]

            with mock.patch.object(
                fixture,
                "_atomic_publish_at",
                side_effect=inject_entry_then_fail,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "safe rollback incomplete.*caller-entry",
                ):
                    fixture.generate_bundle(str(root))

            self.assertEqual(sentinel.read_bytes(), b"preserve me")
            self.assertEqual([path.name for path in root.iterdir()], ["caller-entry"])

    def test_relocated_root_is_rejected_and_created_entries_roll_back(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bgd-raster-relocated-") as directory:
            outer = Path(directory)
            repository = outer / "repository"
            repository.mkdir()
            root = outer / "external" / "bundle"
            root.parent.mkdir()
            root.mkdir()
            relocated = repository / "relocated-bundle"
            producer = fixture.producer_identity()
            original_sync = fixture._fsync_directory
            moved = False

            def relocate_on_first_sync(descriptor: int, label: str) -> None:
                nonlocal moved
                if not moved:
                    root.rename(relocated)
                    root.mkdir()
                    moved = True
                original_sync(descriptor, label)

            with mock.patch.object(
                fixture,
                "REPOSITORY_ROOT",
                repository,
            ), mock.patch.object(
                fixture,
                "producer_identity",
                return_value=producer,
            ), mock.patch.object(
                fixture,
                "_fsync_directory",
                side_effect=relocate_on_first_sync,
            ):
                with self.assertRaisesRegex(
                    fixture.FixtureGenerationError,
                    "no longer selects|revalidate anchored",
                ):
                    fixture.generate_bundle(str(root))

            self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(list(relocated.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
