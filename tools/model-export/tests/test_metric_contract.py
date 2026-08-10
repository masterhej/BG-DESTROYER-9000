from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from export_tools.metric_contract import (
    METRIC_CONTRACT_ID,
    METRIC_CONTRACT_PATH,
    METRIC_CONTRACT_SHA256,
    METRIC_CONTRACT_SIZE_BYTES,
    MetricContractError,
    decode_metric_contract,
    load_bound_metric_contract,
    validate_metric_contract_binding,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CONTRACT_PATH = (
    REPOSITORY_ROOT / "quality" / "golden" / "v1" / METRIC_CONTRACT_PATH
)
BINDING = {
    "id": METRIC_CONTRACT_ID,
    "protocol_id": METRIC_CONTRACT_ID,
    "path": METRIC_CONTRACT_PATH,
    "sha256": METRIC_CONTRACT_SHA256,
    "size_bytes": METRIC_CONTRACT_SIZE_BYTES,
}


class MetricContractTests(unittest.TestCase):
    def test_checked_in_contract_has_the_supported_identity_and_vectors_execute(
        self,
    ) -> None:
        identity = load_bound_metric_contract(CONTRACT_PATH.parent, BINDING)
        self.assertEqual(identity.as_dict(), BINDING)
        self.assertEqual(len(CONTRACT_PATH.read_bytes()), METRIC_CONTRACT_SIZE_BYTES)

    def test_binding_rejects_mutated_identity_path_size_and_fields(self) -> None:
        mutations = {
            "unsupported metric contract id": lambda value: value.__setitem__(
                "id", "other-contract-v1"
            ),
            "unsafe path": lambda value: value.__setitem__(
                "path", "../metric-contract.json"
            ),
            "unsupported metric contract SHA-256": lambda value: value.__setitem__(
                "sha256", "0" * 64
            ),
            "unsupported metric contract byte size": lambda value: value.__setitem__(
                "size_bytes", METRIC_CONTRACT_SIZE_BYTES + 1
            ),
            "invalid fields": lambda value: value.__setitem__("notes", "mutable"),
        }
        for message, mutate in mutations.items():
            with self.subTest(message=message):
                binding = copy.deepcopy(BINDING)
                mutate(binding)
                with self.assertRaisesRegex(MetricContractError, message):
                    validate_metric_contract_binding(binding)

    def test_same_size_file_mutation_fails_before_contract_parsing(self) -> None:
        changed = CONTRACT_PATH.read_bytes().replace(
            b'"schema_version": 1', b'"schema_version": 2', 1
        )
        self.assertEqual(len(changed), METRIC_CONTRACT_SIZE_BYTES)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / METRIC_CONTRACT_PATH
            path.write_bytes(changed)
            with self.assertRaisesRegex(MetricContractError, "hash mismatch"):
                load_bound_metric_contract(path.parent, BINDING)

    def test_contract_path_must_be_a_regular_file_without_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "actual.json"
            target.write_bytes(CONTRACT_PATH.read_bytes())
            try:
                (root / METRIC_CONTRACT_PATH).symlink_to(target)
            except OSError as error:
                self.skipTest(f"file symlinks unavailable: {error}")
            with self.assertRaisesRegex(MetricContractError, "must not use symlinks"):
                load_bound_metric_contract(root, BINDING)

    def test_semantic_and_reference_vector_mutations_are_rejected(self) -> None:
        document = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        semantic_change = copy.deepcopy(document)
        semantic_change["promotion_policy"]["group_balanced_sad"][
            "candidate_to_baseline_ratio_maximum"
        ] = 0.81
        with self.assertRaisesRegex(MetricContractError, "promotion_policy differs"):
            decode_metric_contract(
                json.dumps(semantic_change).encode("utf-8"), label="mutated contract"
            )

        vector_change = copy.deepcopy(document)
        vector_change["reference_vectors"][1]["expected"]["sad"] = 0.5
        with self.assertRaisesRegex(MetricContractError, "structured-error metric sad"):
            decode_metric_contract(
                json.dumps(vector_change).encode("utf-8"), label="mutated vector"
            )

    def test_duplicate_keys_and_nonfinite_json_numbers_are_rejected(self) -> None:
        duplicate = CONTRACT_PATH.read_text(encoding="utf-8").replace(
            '"schema_version": 1,',
            '"schema_version": 1,\n  "schema_version": 1,',
            1,
        )
        with self.assertRaisesRegex(MetricContractError, "duplicate"):
            decode_metric_contract(duplicate.encode("utf-8"), label="duplicate")

        nonfinite = CONTRACT_PATH.read_text(encoding="utf-8").replace(
            '"absolute_tolerance": 1e-12', '"absolute_tolerance": NaN', 1
        )
        with self.assertRaisesRegex(MetricContractError, "invalid JSON number"):
            decode_metric_contract(nonfinite.encode("utf-8"), label="nonfinite")


if __name__ == "__main__":
    unittest.main()
