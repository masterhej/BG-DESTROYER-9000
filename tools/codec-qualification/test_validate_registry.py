from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import validate_registry as registry  # noqa: E402


def _gate(status: str = "pending") -> dict[str, object]:
    return {
        "status": status,
        "evidence": [],
        "notes": "Qualification evidence has not been produced yet.",
    }


def _legal(status: str = "pending") -> dict[str, object]:
    return {
        "status": status,
        "reviewer": None,
        "evidence": [],
        "notes": "A named human review is still required before promotion.",
    }


def _reviewer() -> dict[str, str]:
    return {
        "name": "Ada Reviewer",
        "affiliation": "Codec Review Lab",
        "contact": "mailto:ada@review.invalid",
        "review_date": "2026-08-09",
    }


def _binding(kind: str, evidence_id: str) -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "kind": kind,
        "path": f"evidence/{evidence_id}.json",
        "sha256": "3" * 64,
        "size_bytes": 1,
    }


def _write_binding(root: Path, kind: str) -> dict[str, object]:
    evidence_id = kind
    path = root / "evidence" / f"{evidence_id}.json"
    path.parent.mkdir(exist_ok=True)
    payload = json.dumps(
        {"evidence_id": evidence_id, "kind": kind},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    path.write_bytes(payload)
    return {
        "evidence_id": evidence_id,
        "kind": kind,
        "path": f"evidence/{evidence_id}.json",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": len(payload),
    }


def _candidate() -> dict[str, object]:
    candidate: dict[str, object] = {
        "schema_version": 1,
        "candidate_id": "avif-test-candidate",
        "record_sha256": "0" * 64,
        "release_runnable": False,
        "promotion_state": "qualification-incomplete",
        "format_family": "avif",
        "capabilities": ["decode", "encode"],
        "source_components": [
            {
                "component_id": "codec-backend",
                "name": "Codec Backend",
                "role": "container-and-pixel-codec",
                "version": "1.2.3",
                "source_url": "https://code.example.invalid/codec",
                "immutable_revision": "1" * 40,
                "source_archive": {
                    "url": "https://code.example.invalid/codec/archive/1111111111111111111111111111111111111111.tar.gz",
                    "sha256": "2" * 64,
                    "size_bytes": 12345,
                },
                "license_expression": "BSD-3-Clause",
                "license_url": "https://code.example.invalid/codec/license",
                "required_build_options": ["-DBUILD_SHARED_LIBS=OFF"],
            }
        ],
        "decode_contract": {
            "accepted_extensions": ["avif"],
            "accepted_major_brands": ["avif"],
            "compatible_brand_policy": "allowlist-only",
            "accepted_compatible_brands": ["avif", "mif1", "miaf", "MA1A"],
            "still_image_only": True,
            "rejected_features": [
                "gain-map",
                "grid",
                "image-sequence",
                "sample-transform",
            ],
            "limits": {
                "max_encoded_bytes": 1_073_741_824,
                "max_dimension": 65_535,
                "max_pixels": 150_000_000,
                "max_image_count": 1,
                "max_item_count": 4096,
                "max_extent_count": 8192,
                "max_metadata_bytes": 16_777_216,
                "max_rust_rgba_working_set_bytes": 1_200_000_000,
            },
            "transforms": {
                "irot": "apply-once",
                "imir": "apply-once",
                "clap": "reject",
                "pasp": "reject-non-square",
                "application_order": "clap-pasp-irot-imir",
            },
            "alpha": {
                "supported": True,
                "premultiplied_input": "unpremultiply-to-straight",
                "output": "straight-rgba8",
                "zero_alpha_rgb": "preserve-unassociated",
            },
            "color": {
                "icc_cicp_precedence": "icc-first",
                "malformed_profile_policy": "reject",
                "output_space": "srgb",
                "hdr_policy": "reject",
                "wide_gamut_policy": "convert-to-srgb",
                "accepted_bit_depths": [8],
                "chroma_formats": ["yuv420", "yuv444"],
                "range_modes": ["full", "limited"],
                "matrix_coefficients": ["bt601", "bt709"],
                "rgb_conversion_backend_component_id": "codec-backend",
                "deterministic_rgb_conversion": True,
            },
        },
        "encode_contract": {
            "backend_component_id": "codec-backend",
            "input_contract": "rgba8-srgb-straight-alpha",
            "bit_depth": 8,
            "chroma_format": "yuv444",
            "range_mode": "full",
            "quality_range": {"minimum": 1, "maximum": 100},
            "alpha_quality": 100,
            "speed": 6,
            "thread_count": 1,
            "deterministic": True,
            "metadata": "strip",
        },
        "security_contract": {
            "limits_checked_before_full_decode": True,
            "decode_during_header_probe": False,
            "requires_production_entrypoint_fuzzing": True,
            "required_sanitizers": ["address", "undefined"],
            "minimum_fuzz_seconds": 86400,
            "malformed_case_classes": [
                "cyclic-properties",
                "excessive-item-count",
                "invalid-offset",
                "metadata-bomb",
                "oversized-declaration",
                "truncated-input",
            ],
            "cve_review_cutoff": "2026-08-09",
        },
        "legal_reviews": {
            "code_license": _legal(),
            "binary_redistribution": _legal(),
            "patent": _legal(),
            "notices": _legal(),
        },
        "qualification_gates": {
            "source_reproducibility": _gate(),
            "decoder_contract": _gate(),
            "malformed_input_security": _gate(),
            "orientation_parity": _gate(),
            "color_parity": _gate(),
            "alpha_parity": _gate(),
            "encode_roundtrip": _gate(),
            "determinism": _gate(),
            "package_smokes": _gate(),
            "sbom_and_notices": _gate(),
        },
        "target_results": [
            {
                "target": target,
                "status": "pending",
                "linkage": "static",
                "uses_system_codec": False,
                "runtime_plugin_loading": False,
                "network_during_build": None,
                "startup_network_observed": None,
                "build_evidence": [],
                "native_inventory_evidence": [],
                "package_smoke_evidence": [],
                "sbom_evidence": [],
                "notes": "Native package qualification has not run on this target.",
            }
            for target in registry.TARGETS
        ],
        "blockers": [
            {
                "blocker_id": "produce-evidence",
                "category": "parity",
                "owner": "codec-engineering",
                "action": "Produce every content-addressed parity and package report.",
            }
        ],
    }
    candidate["record_sha256"] = registry.record_sha256(candidate)
    return candidate


def _registry(candidate: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "schema_version": 1,
        "registry_id": registry.REGISTRY_ID,
        "record_hash_contract": registry.RECORD_HASH_CONTRACT,
        "release_runnable": False,
        "promotion_interlock": {
            "interlock_id": registry.PROMOTION_INTERLOCK_ID,
            "promotion_enabled": False,
            "evidence_payload_validation": "incomplete",
            "required_payload_bridges": list(registry.REQUIRED_PAYLOAD_BRIDGES),
        },
        "candidates": [] if candidate is None else [candidate],
    }


class CodecRegistryTests(unittest.TestCase):
    def test_checked_in_registry_and_schema_are_valid_json(self) -> None:
        loaded = registry.load_registry(ROOT / "codecs/candidates.json")
        self.assertEqual(
            [candidate["candidate_id"] for candidate in loaded["candidates"]],
            ["avif-libavif-1.4.2-dav1d-1.5.3-libaom-3.14.1"],
        )
        schema = json.loads((ROOT / "codecs/candidates.schema.json").read_text())
        self.assertEqual(schema["$defs"]["alpha"]["properties"]["zero_alpha_rgb"]["enum"], [
            "not-applicable",
            "preserve-unassociated",
        ])
        self.assertIn(
            "max_rust_rgba_working_set_bytes",
            schema["$defs"]["limits"]["required"],
        )
        self.assertNotIn("max_decoded_bytes", schema["$defs"]["limits"]["properties"])
        checked_in = loaded["candidates"][0]
        self.assertEqual(checked_in["decode_contract"]["transforms"]["pasp"], "reject")
        self.assertEqual(
            checked_in["decode_contract"]["color"]["icc_cicp_precedence"],
            "reject-any-icc",
        )
        self.assertEqual(
            checked_in["decode_contract"]["accepted_compatible_brands"],
            ["avif", "mif1", "miaf", "MA1A"],
        )
        self.assertTrue(
            checked_in["security_contract"][
                "requires_production_entrypoint_fuzzing"
            ]
        )
        self.assertNotIn(
            "production_entrypoint_fuzzed",
            checked_in["security_contract"],
        )
        self.assertEqual(
            checked_in["decode_contract"]["limits"][
                "max_rust_rgba_working_set_bytes"
            ],
            256_000_000,
        )
        self.assertEqual(
            loaded["promotion_interlock"],
            {
                "interlock_id": registry.PROMOTION_INTERLOCK_ID,
                "promotion_enabled": False,
                "evidence_payload_validation": "incomplete",
                "required_payload_bridges": list(registry.REQUIRED_PAYLOAD_BRIDGES),
            },
        )
        interlock_schema = schema["$defs"]["promotionInterlock"]
        self.assertEqual(
            interlock_schema["properties"]["promotion_enabled"], {"const": False}
        )
        self.assertEqual(
            interlock_schema["properties"]["evidence_payload_validation"],
            {"const": "incomplete"},
        )
        promotion_state_interlock = schema["allOf"][0]["properties"]["candidates"]
        self.assertEqual(
            promotion_state_interlock["items"]["not"]["properties"][
                "promotion_state"
            ],
            {"const": "promotion-ready"},
        )

    def test_full_incomplete_avif_contract_validates(self) -> None:
        candidate = _candidate()
        decoded = registry.decode_registry(
            json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
        )
        self.assertEqual(decoded["candidates"][0]["candidate_id"], "avif-test-candidate")

    def test_promotion_interlock_is_required_and_immutable_in_registry_v1(self) -> None:
        missing = _registry()
        del missing["promotion_interlock"]
        with self.assertRaisesRegex(registry.CodecRegistryError, "missing"):
            registry.decode_registry(json.dumps(missing).encode(), evidence_root=ROOT)

        enabled = _registry()
        enabled["promotion_interlock"]["promotion_enabled"] = True  # type: ignore[index]
        with self.assertRaisesRegex(registry.CodecRegistryError, "must remain disabled"):
            registry.decode_registry(json.dumps(enabled).encode(), evidence_root=ROOT)

        falsely_complete = _registry()
        falsely_complete["promotion_interlock"][  # type: ignore[index]
            "evidence_payload_validation"
        ] = "complete"
        with self.assertRaisesRegex(registry.CodecRegistryError, "must remain incomplete"):
            registry.decode_registry(
                json.dumps(falsely_complete).encode(), evidence_root=ROOT
            )

        missing_bridge = _registry()
        missing_bridge["promotion_interlock"][  # type: ignore[index]
            "required_payload_bridges"
        ].pop()  # type: ignore[union-attr]
        with self.assertRaisesRegex(registry.CodecRegistryError, "at least 4 item"):
            registry.decode_registry(
                json.dumps(missing_bridge).encode(), evidence_root=ROOT
            )

    def test_record_hash_covers_every_candidate_field(self) -> None:
        candidate = _candidate()
        candidate["encode_contract"]["thread_count"] = 2  # type: ignore[index]
        with self.assertRaisesRegex(registry.CodecRegistryError, "record hash mismatch"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

    def test_required_build_options_are_a_sorted_cross_target_minimum(self) -> None:
        candidate = _candidate()
        component = candidate["source_components"][0]  # type: ignore[index]
        component["required_build_options"] = [  # type: ignore[index]
            "-DSECOND=ON",
            "-DFIRST=ON",
        ]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(
            registry.CodecRegistryError,
            "required_build_options must be sorted and unique",
        ):
            registry.decode_registry(
                json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
            )

    def test_required_build_option_aliases_cannot_override_one_another(self) -> None:
        for options in (
            ["--default-library=static", "-Ddefault_library=shared"],
            ["--wrap-mode=nodownload", "-Dwrap_mode=forcefallback"],
            ["--buildtype=release", "-Dbuildtype=debug"],
            ["--backend=ninja", "-Dbackend=vs"],
            ["--libdir=lib", "-Dlibdir=lib64"],
            ["--prefix=/qualification/a", "-Dprefix=/qualification/b"],
            ["-DBUILD_SHARED_LIBS=OFF", "-UBUILD_SHARED_LIBS"],
            ["-Dbitdepths=8", "-Ubitdepths"],
            ["-G=Ninja", "-GUnix Makefiles"],
        ):
            with self.subTest(options=options):
                candidate = _candidate()
                component = candidate["source_components"][0]  # type: ignore[index]
                component["required_build_options"] = sorted(options)  # type: ignore[index]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError,
                    "conflicting option keys",
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

        for unset_expression in ("-UBUILD_*", "-UBUILD?SHARED", "-U[AB]UILD"):
            with self.subTest(unset_expression=unset_expression):
                candidate = _candidate()
                component = candidate["source_components"][0]  # type: ignore[index]
                component["required_build_options"] = [unset_expression]  # type: ignore[index]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError,
                    "globbing expressions are forbidden",
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_avif_compatible_brand_allowlist_is_exact_and_ordered(self) -> None:
        for compatible_brands in (
            ["avif", "mif1", "miaf"],
            ["MA1A", "avif", "mif1", "miaf"],
            ["avif", "mif1", "miaf", "MA1B"],
        ):
            with self.subTest(compatible_brands=compatible_brands):
                candidate = _candidate()
                candidate["decode_contract"][  # type: ignore[index]
                    "accepted_compatible_brands"
                ] = compatible_brands
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError,
                    "compatible-brand allowlist must be exactly ordered",
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_security_contract_names_fuzzing_as_a_requirement(self) -> None:
        candidate = _candidate()
        candidate["security_contract"][  # type: ignore[index]
            "requires_production_entrypoint_fuzzing"
        ] = False
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(
            registry.CodecRegistryError,
            "must require production-entrypoint fuzzing",
        ):
            registry.decode_registry(
                json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
            )

    def test_hidden_rgb_and_lossless_alpha_contracts_fail_closed(self) -> None:
        candidate = _candidate()
        candidate["decode_contract"]["alpha"]["zero_alpha_rgb"] = "canonical-transparent-black"  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "preserve unassociated"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

        candidate = _candidate()
        candidate["encode_contract"]["alpha_quality"] = 99  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "exactly 100"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

    def test_unbounded_header_decode_and_system_codec_are_rejected(self) -> None:
        candidate = _candidate()
        candidate["security_contract"]["decode_during_header_probe"] = True  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "header probing"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

        candidate = _candidate()
        candidate["target_results"][0]["uses_system_codec"] = True  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "operating-system codec"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

    def test_explicit_icc_and_pasp_rejections_match_feature_list(self) -> None:
        candidate = _candidate()
        rejected = candidate["decode_contract"]["rejected_features"]  # type: ignore[index]
        rejected.extend(["icc-profile", "pixel-aspect-ratio"])  # type: ignore[union-attr]
        rejected.sort()  # type: ignore[union-attr]
        candidate["decode_contract"]["transforms"]["pasp"] = "reject"  # type: ignore[index]
        candidate["decode_contract"]["color"]["icc_cicp_precedence"] = "reject-any-icc"  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

        candidate["decode_contract"]["transforms"]["pasp"] = "reject-non-square"  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "pasp policy"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

        candidate["decode_contract"]["transforms"]["pasp"] = "reject"  # type: ignore[index]
        candidate["decode_contract"]["color"]["icc_cicp_precedence"] = "reject-both-present"  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "ICC policy"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

    def test_duplicate_keys_and_floats_are_rejected(self) -> None:
        duplicate = b'{"schema_version":1,"schema_version":1}'
        with self.assertRaisesRegex(registry.CodecRegistryError, "duplicate JSON key"):
            registry.decode_registry(duplicate, evidence_root=ROOT)
        floating = json.dumps(_registry()).replace('"candidates": []', '"candidates": [], "float": 1.5')
        with self.assertRaisesRegex(registry.CodecRegistryError, "floating-point"):
            registry.decode_registry(floating.encode(), evidence_root=ROOT)

    def test_content_addressed_evidence_is_verified_and_symlinks_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "reports" / "parity.json"
            evidence.parent.mkdir()
            evidence.write_bytes(b'{"result":"diagnostic"}\n')
            binding = {
                "evidence_id": "parity-report",
                "kind": "parity-report",
                "path": "reports/parity.json",
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                "size_bytes": evidence.stat().st_size,
            }
            candidate = _candidate()
            candidate["qualification_gates"]["orientation_parity"]["evidence"] = [binding]  # type: ignore[index]
            candidate["record_sha256"] = registry.record_sha256(candidate)
            data = json.dumps(_registry(candidate)).encode()
            registry.decode_registry(data, evidence_root=root)

            evidence.write_bytes(b"changed-but-same-size-content")
            with self.assertRaisesRegex(registry.CodecRegistryError, "size mismatch|hash mismatch"):
                registry.decode_registry(data, evidence_root=root)

            evidence.unlink()
            target = root / "actual.json"
            target.write_bytes(b'{"result":"diagnostic"}\n')
            evidence.symlink_to(target)
            binding["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
            binding["size_bytes"] = target.stat().st_size
            candidate["record_sha256"] = registry.record_sha256(candidate)
            data = json.dumps(_registry(candidate)).encode()
            with self.assertRaisesRegex(registry.CodecRegistryError, "must not use symlinks"):
                registry.decode_registry(data, evidence_root=root)

    def test_passed_legal_reviews_reject_wrong_evidence_kinds(self) -> None:
        for review_name in registry._LEGAL_EVIDENCE_KINDS:
            with self.subTest(review_name=review_name):
                candidate = _candidate()
                review = candidate["legal_reviews"][review_name]  # type: ignore[index]
                review["status"] = "passed"  # type: ignore[index]
                review["reviewer"] = _reviewer()  # type: ignore[index]
                review["evidence"] = [  # type: ignore[index]
                    _binding("parity-report", f"wrong-{review_name.replace('_', '-')}")
                ]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError, "invalid evidence kinds"
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_passed_qualification_gates_reject_wrong_evidence_kinds(self) -> None:
        for gate_name in registry._QUALIFICATION_EVIDENCE_KINDS:
            with self.subTest(gate_name=gate_name):
                candidate = _candidate()
                gate = candidate["qualification_gates"][gate_name]  # type: ignore[index]
                gate["status"] = "passed"  # type: ignore[index]
                gate["evidence"] = [  # type: ignore[index]
                    _binding("license-review", f"wrong-{gate_name.replace('_', '-')}")
                ]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError, "invalid evidence kinds"
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_composite_passed_gates_require_every_evidence_kind(self) -> None:
        partial_kinds = {
            "malformed_input_security": "security-report",
            "sbom_and_notices": "sbom",
        }
        for gate_name, partial_kind in partial_kinds.items():
            with self.subTest(gate_name=gate_name):
                candidate = _candidate()
                gate = candidate["qualification_gates"][gate_name]  # type: ignore[index]
                gate["status"] = "passed"  # type: ignore[index]
                gate["evidence"] = [  # type: ignore[index]
                    _binding(partial_kind, f"partial-{gate_name.replace('_', '-')}")
                ]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(registry.CodecRegistryError, "missing"):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_passed_target_results_reject_wrong_evidence_kinds(self) -> None:
        for evidence_key, required_kinds in registry._TARGET_EVIDENCE_KINDS.items():
            with self.subTest(evidence_key=evidence_key):
                candidate = _candidate()
                result = candidate["target_results"][0]  # type: ignore[index]
                result["status"] = "passed"  # type: ignore[index]
                result["network_during_build"] = False  # type: ignore[index]
                result["startup_network_observed"] = False  # type: ignore[index]
                for key, kinds in registry._TARGET_EVIDENCE_KINDS.items():
                    kind = next(iter(kinds))
                    result[key] = [  # type: ignore[index]
                        _binding(kind, f"target-{key.replace('_', '-')}")
                    ]
                self.assertNotIn("license-review", required_kinds)
                result[evidence_key] = [  # type: ignore[index]
                    _binding("license-review", f"wrong-{evidence_key.replace('_', '-')}")
                ]
                candidate["record_sha256"] = registry.record_sha256(candidate)
                with self.assertRaisesRegex(
                    registry.CodecRegistryError, "invalid evidence kinds"
                ):
                    registry.decode_registry(
                        json.dumps(_registry(candidate)).encode(), evidence_root=ROOT
                    )

    def test_promotion_ready_is_blocked_even_with_complete_evidence_kind_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bindings = {
                kind: _write_binding(root, kind) for kind in registry._EVIDENCE_KINDS
            }
            candidate = _candidate()
            candidate["promotion_state"] = "promotion-ready"
            candidate["blockers"] = []

            for review_name, kinds in registry._LEGAL_EVIDENCE_KINDS.items():
                review = candidate["legal_reviews"][review_name]  # type: ignore[index]
                review["status"] = "passed"  # type: ignore[index]
                review["reviewer"] = _reviewer()  # type: ignore[index]
                review["evidence"] = [copy.deepcopy(bindings[kind]) for kind in kinds]  # type: ignore[index]

            for gate_name, kinds in registry._QUALIFICATION_EVIDENCE_KINDS.items():
                gate = candidate["qualification_gates"][gate_name]  # type: ignore[index]
                gate["status"] = "passed"  # type: ignore[index]
                gate["evidence"] = [copy.deepcopy(bindings[kind]) for kind in kinds]  # type: ignore[index]

            for result in candidate["target_results"]:  # type: ignore[union-attr]
                result["status"] = "passed"
                result["network_during_build"] = False
                result["startup_network_observed"] = False
                for evidence_key, kinds in registry._TARGET_EVIDENCE_KINDS.items():
                    result[evidence_key] = [copy.deepcopy(bindings[kind]) for kind in kinds]

            candidate["record_sha256"] = registry.record_sha256(candidate)
            with self.assertRaisesRegex(
                registry.CodecRegistryError,
                "promotion-ready is disabled.*payload schemas are not yet cross-validated",
            ):
                registry.decode_registry(
                    json.dumps(_registry(candidate)).encode(), evidence_root=root
                )

    def test_heif_encode_and_incomplete_platform_matrix_are_rejected(self) -> None:
        candidate = _candidate()
        candidate["format_family"] = "heif-hevc"
        candidate["decode_contract"]["accepted_extensions"] = ["heic", "heif"]  # type: ignore[index]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "HEIC/HEIF encoding"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)

        candidate = _candidate()
        candidate["target_results"].pop()  # type: ignore[union-attr]
        candidate["record_sha256"] = registry.record_sha256(candidate)
        with self.assertRaisesRegex(registry.CodecRegistryError, "exactly four"):
            registry.decode_registry(json.dumps(_registry(candidate)).encode(), evidence_root=ROOT)


if __name__ == "__main__":
    unittest.main()
