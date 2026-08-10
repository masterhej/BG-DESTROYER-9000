#!/usr/bin/env python3
"""Fail-closed preflight for a Balanced background-removal model candidate.

This is deliberately a gatekeeper, not a model exporter or a quality runner.  It
allows the team to record a rejection with the same strictness as a later pass,
and prevents an unresolved candidate from reaching an expensive or misleading
showcase experiment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


POLICY_ID = "bgd-balanced-model-preflight-v1"
MAX_POLICY_BYTES = 128 * 1024
MAX_RECORD_BYTES = 512 * 1024
MAX_CATALOG_BYTES = 8 * 1024 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REVISION = re.compile(r"^[0-9a-f]{40}$")
HTTPS_URL = re.compile(r"^https://[^\s]+$")
GATE_IDS = (
    "immutable-weight-identity",
    "checkpoint-redistribution-rights",
    "training-data-provenance",
    "reproducible-fp32-export",
    "current-ort-standard-operators",
    "production-pipeline-contract",
    "peak-rss-budget",
    "private-banner-preservation",
    "exact-procedural-guardrails",
)
EXPORT_PERMISSION_GATES = GATE_IDS[:3]
PASS_STATUSES = frozenset({"passed", "blocked", "not-run"})
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class PreflightError(ValueError):
    """The record violates the preflight contract."""


class PreflightBlocked(RuntimeError):
    """A syntactically valid record has not reached the requested permission."""


def _fail(message: str) -> None:
    raise PreflightError(message)


def _read_json(path: Path, maximum_bytes: int) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError as error:
        _fail(f"cannot stat {path}: {error}")
    if size < 1 or size > maximum_bytes:
        _fail(f"{path} is outside the permitted size range")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        _fail(f"cannot read JSON {path}: {error}")
    if not isinstance(value, dict):
        _fail(f"{path} must contain a JSON object")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_keys(value: dict[str, Any], expected: set[str], label: str) -> None:
    actual = set(value)
    if actual != expected:
        _fail(
            f"{label} keys must be exactly {sorted(expected)}; got {sorted(actual)}"
        )


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{label} must be non-empty text")
    return value


def _require_https(value: Any, label: str) -> str:
    text = _require_text(value, label)
    if not HTTPS_URL.fullmatch(text):
        _fail(f"{label} must be an HTTPS URL")
    return text


def _require_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        _fail(f"{label} must be a lowercase SHA-256")
    return value


def _require_positive_int(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        _fail(f"{label} must be a positive integer")
    return value


def _load_policy(path: Path) -> dict[str, Any]:
    policy = _read_json(path, MAX_POLICY_BYTES)
    _require_keys(
        policy,
        {
            "schema_version",
            "policy_id",
            "release_runnable",
            "defined_host",
            "required_exact_procedural_case_count",
            "gates",
            "promotion_interlock",
        },
        "policy",
    )
    if policy["schema_version"] != 1 or policy["policy_id"] != POLICY_ID:
        _fail("policy identity is not the supported Balanced preflight policy")
    if policy["release_runnable"] is not False:
        _fail("a preflight policy can never be release-runnable")
    host = policy["defined_host"]
    if not isinstance(host, dict):
        _fail("policy defined_host must be an object")
    _require_keys(host, {"host_id", "maximum_peak_rss_bytes"}, "policy defined_host")
    if host["host_id"] != "linux-x64-8-core-16gib-v1":
        _fail("policy must use the defined Linux x64 8-core/16-GiB host")
    if host["maximum_peak_rss_bytes"] != 3 * 1024 * 1024 * 1024:
        _fail("policy peak RSS budget must be exactly 3 GiB")
    if policy["required_exact_procedural_case_count"] != 20:
        _fail("policy must require all 20 exact-procedural cases")
    gates = policy["gates"]
    if not isinstance(gates, list) or len(gates) != len(GATE_IDS):
        _fail("policy must define every preflight gate once")
    gate_ids: list[str] = []
    for index, gate in enumerate(gates):
        if not isinstance(gate, dict):
            _fail(f"policy gate {index} must be an object")
        _require_keys(gate, {"gate_id", "purpose"}, f"policy gate {index}")
        gate_ids.append(_require_text(gate["gate_id"], f"policy gate {index} id"))
        _require_text(gate["purpose"], f"policy gate {index} purpose")
    if tuple(gate_ids) != GATE_IDS:
        _fail("policy gates are missing, duplicated, or out of order")
    _require_text(policy["promotion_interlock"], "policy promotion_interlock")
    return policy


def _candidate_from_catalog(catalog: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    candidates = catalog.get("candidates")
    if not isinstance(candidates, list):
        _fail("candidate catalog must contain candidates")
    matches = [item for item in candidates if isinstance(item, dict) and item.get("id") == candidate_id]
    if len(matches) != 1:
        _fail(f"candidate catalog must contain exactly one {candidate_id!r} entry")
    return matches[0]


def _validate_snapshot(snapshot: Any, candidate: dict[str, Any]) -> None:
    if not isinstance(snapshot, dict):
        _fail("candidate_snapshot must be an object")
    _require_keys(snapshot, {"candidate_id", "upstream", "source_checkpoint"}, "candidate_snapshot")
    candidate_id = _require_text(snapshot["candidate_id"], "candidate_snapshot candidate_id")
    if candidate.get("id") != candidate_id:
        _fail("candidate_snapshot candidate_id does not match the catalog")
    upstream = snapshot["upstream"]
    checkpoint = snapshot["source_checkpoint"]
    if not isinstance(upstream, dict) or not isinstance(checkpoint, dict):
        _fail("candidate_snapshot upstream and source_checkpoint must be objects")
    _require_keys(upstream, {"repository", "revision"}, "candidate_snapshot upstream")
    _require_keys(
        checkpoint,
        {"filename", "url", "sha256", "size_bytes", "format"},
        "candidate_snapshot source_checkpoint",
    )
    _require_https(upstream["repository"], "candidate_snapshot upstream repository")
    if not isinstance(upstream["revision"], str) or not REVISION.fullmatch(upstream["revision"]):
        _fail("candidate_snapshot upstream revision must be a full lowercase Git revision")
    _require_text(checkpoint["filename"], "candidate_snapshot checkpoint filename")
    _require_https(checkpoint["url"], "candidate_snapshot checkpoint URL")
    _require_sha256(checkpoint["sha256"], "candidate_snapshot checkpoint SHA-256")
    _require_positive_int(checkpoint["size_bytes"], "candidate_snapshot checkpoint size")
    _require_text(checkpoint["format"], "candidate_snapshot checkpoint format")
    if candidate.get("upstream") != upstream or candidate.get("source_checkpoint") != checkpoint:
        _fail("candidate_snapshot must exactly match the immutable catalog facts")


def _validate_passed_gate(
    gate_id: str,
    gate: dict[str, Any],
    policy: dict[str, Any],
    snapshot: dict[str, Any],
    catalog_path: Path,
) -> None:
    evidence = gate.get("evidence")
    if not isinstance(evidence, dict):
        _fail(f"passed {gate_id} requires structured evidence")
    if gate_id == "immutable-weight-identity":
        _require_keys(
            evidence,
            {
                "kind",
                "candidates_catalog",
                "candidate_id",
                "upstream_revision",
                "checkpoint_sha256",
                "checkpoint_size_bytes",
            },
            "immutable-weight-identity evidence",
        )
        if evidence["kind"] != "catalog-identity-match":
            _fail("immutable-weight-identity evidence kind is invalid")
        _require_text(evidence["candidates_catalog"], "identity evidence catalog")
        _require_text(evidence["candidate_id"], "identity evidence candidate ID")
        if not isinstance(evidence["upstream_revision"], str) or not REVISION.fullmatch(evidence["upstream_revision"]):
            _fail("identity evidence revision must be a full lowercase Git revision")
        _require_sha256(evidence["checkpoint_sha256"], "identity evidence checkpoint SHA-256")
        _require_positive_int(evidence["checkpoint_size_bytes"], "identity evidence checkpoint size")
        expected_catalog = _repository_relative(catalog_path)
        if evidence["candidates_catalog"] != expected_catalog:
            _fail("identity evidence must name the supplied candidate catalog")
        checkpoint = snapshot["source_checkpoint"]
        if (
            evidence["candidate_id"] != snapshot["candidate_id"]
            or evidence["upstream_revision"] != snapshot["upstream"]["revision"]
            or evidence["checkpoint_sha256"] != checkpoint["sha256"]
            or evidence["checkpoint_size_bytes"] != checkpoint["size_bytes"]
        ):
            _fail("identity evidence must exactly match the immutable candidate snapshot")
        return
    if gate_id == "peak-rss-budget":
        _require_keys(evidence, {"host_id", "peak_rss_bytes", "report"}, "peak-rss evidence")
        if evidence["host_id"] != policy["defined_host"]["host_id"]:
            _fail("peak-rss evidence used a host other than the defined host")
        if _require_positive_int(evidence["peak_rss_bytes"], "peak RSS") > policy["defined_host"]["maximum_peak_rss_bytes"]:
            _fail("peak RSS exceeds the 3 GiB preflight budget")
        _validate_file_binding(evidence["report"], "peak-rss report")
        return
    if gate_id == "private-banner-preservation":
        _require_keys(
            evidence,
            {"private_case_sha256", "passed", "report"},
            "private-banner evidence",
        )
        _require_sha256(evidence["private_case_sha256"], "private banner case hash")
        if evidence["passed"] is not True:
            _fail("private banner must pass before full parity")
        _validate_file_binding(evidence["report"], "private-banner report")
        return
    if gate_id == "exact-procedural-guardrails":
        _require_keys(
            evidence,
            {"case_count", "case_ids", "all_passed", "strength", "raw_alpha", "report"},
            "exact-procedural evidence",
        )
        count = _require_positive_int(evidence["case_count"], "exact-procedural case_count")
        case_ids = evidence["case_ids"]
        if not isinstance(case_ids, list) or len(case_ids) != count or len(set(case_ids)) != count:
            _fail("exact-procedural evidence must name each distinct case")
        if not all(isinstance(case_id, str) and case_id for case_id in case_ids):
            _fail("exact-procedural case IDs must be non-empty text")
        if count < policy["required_exact_procedural_case_count"]:
            _fail("a single showcase or partial case set cannot pass the guardrail gate")
        if evidence["all_passed"] is not True or evidence["strength"] != 50 or evidence["raw_alpha"] is not True:
            _fail("exact-procedural evidence must be raw production alpha at strength 50 and all pass")
        _validate_file_binding(evidence["report"], "exact-procedural report")
        return
    _require_keys(evidence, {"report"}, f"{gate_id} evidence")
    _validate_file_binding(evidence["report"], f"{gate_id} report")


def _validate_file_binding(binding: Any, label: str) -> None:
    if not isinstance(binding, dict):
        _fail(f"{label} must be a content-addressed local binding")
    _require_keys(binding, {"path", "sha256", "size_bytes"}, label)
    path = _require_text(binding["path"], f"{label} path")
    candidate = Path(path)
    if candidate.is_absolute() or ".." in candidate.parts:
        _fail(f"{label} path must be a safe repository-relative file")
    expected_hash = _require_sha256(binding["sha256"], f"{label} SHA-256")
    expected_size = _require_positive_int(binding["size_bytes"], f"{label} size")
    resolved = (REPOSITORY_ROOT / candidate).resolve()
    try:
        resolved.relative_to(REPOSITORY_ROOT)
    except ValueError:
        _fail(f"{label} path resolves outside the repository")
    if not resolved.is_file() or resolved.is_symlink():
        _fail(f"{label} must name a regular non-symlink file")
    actual_size = resolved.stat().st_size
    if actual_size != expected_size or _sha256(resolved) != expected_hash:
        _fail(f"{label} content identity does not match its binding")


def _repository_relative(path: Path) -> str:
    """Render an in-tree path in its unambiguous repository-relative form."""
    try:
        return path.resolve().relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _policy_path_matches(recorded_path: str, supplied_path: Path) -> bool:
    """Accept the exact supplied path plus the stable in-tree representation."""
    supplied = supplied_path.resolve()
    return recorded_path in {
        supplied_path.as_posix(),
        supplied.as_posix(),
        _repository_relative(supplied),
    }


def _validate_catalog_preflight_reference(
    candidate: dict[str, Any], record: dict[str, Any], record_path: Path, policy_path: Path
) -> None:
    """Make the human-facing catalog point at the exact machine-checked record."""
    reference = candidate.get("preflight")
    if not isinstance(reference, dict):
        _fail("candidate catalog must link the Balanced preflight record")
    _require_keys(
        reference,
        {"policy", "record", "record_sha256", "status", "date"},
        "candidate catalog preflight reference",
    )
    if reference["policy"] != _repository_relative(policy_path):
        _fail("candidate catalog preflight policy path does not match the supplied policy")
    if reference["record"] != _repository_relative(record_path):
        _fail("candidate catalog preflight record path does not match the supplied record")
    if reference["record_sha256"] != _sha256(record_path):
        _fail("candidate catalog preflight record SHA-256 does not match")
    _require_text(reference["status"], "candidate catalog preflight status")
    _require_text(reference["date"], "candidate catalog preflight date")
    expected_status = f"{record['decision']}-at-{record['blocked_gate']}"
    if reference["status"] != expected_status:
        _fail("candidate catalog preflight status does not match the record decision")


def _validate_blocked_gate(gate_id: str, gate: dict[str, Any]) -> None:
    evidence = gate.get("evidence")
    blocker = gate.get("blocker")
    if not isinstance(evidence, dict) or not isinstance(blocker, dict):
        _fail(f"blocked {gate_id} requires evidence and a concrete blocker")
    _require_keys(blocker, {"blocker_id", "owner", "action"}, f"{gate_id} blocker")
    for field in blocker:
        _require_text(blocker[field], f"{gate_id} blocker {field}")
    if gate_id == "checkpoint-redistribution-rights":
        _require_keys(
            evidence,
            {
                "kind",
                "code_license_url",
                "model_card_url",
                "written_checkpoint_redistribution_review",
            },
            "checkpoint-redistribution evidence",
        )
        if evidence["kind"] != "upstream-license-observation":
            _fail("checkpoint-redistribution evidence kind is invalid")
        _require_https(evidence["code_license_url"], "checkpoint-redistribution code license")
        _require_https(evidence["model_card_url"], "checkpoint-redistribution model card")
        if evidence["written_checkpoint_redistribution_review"] != "not-approved":
            _fail("blocked redistribution gate must state not-approved")


def validate_record(
    record_path: Path, policy_path: Path, catalog_path: Path
) -> dict[str, Any]:
    """Validate the record and return its machine-readable decision summary."""
    policy = _load_policy(policy_path)
    record = _read_json(record_path, MAX_RECORD_BYTES)
    catalog = _read_json(catalog_path, MAX_CATALOG_BYTES)
    _require_keys(
        record,
        {
            "schema_version",
            "record_id",
            "policy",
            "candidate_snapshot",
            "decision",
            "blocked_gate",
            "gates",
            "next_permitted_action",
        },
        "preflight record",
    )
    if record["schema_version"] != 1:
        _fail("preflight record schema_version must be 1")
    _require_text(record["record_id"], "preflight record_id")
    policy_ref = record["policy"]
    if not isinstance(policy_ref, dict):
        _fail("preflight record policy must be an object")
    _require_keys(policy_ref, {"path", "sha256"}, "preflight record policy")
    if not _policy_path_matches(_require_text(policy_ref["path"], "preflight policy path"), policy_path):
        _fail("preflight record policy path does not name the supplied policy")
    if policy_ref["sha256"] != _sha256(policy_path):
        _fail("preflight record policy SHA-256 does not match the supplied policy")
    snapshot = record["candidate_snapshot"]
    if not isinstance(snapshot, dict):
        _fail("preflight record candidate_snapshot must be an object")
    candidate_id = snapshot.get("candidate_id")
    if not isinstance(candidate_id, str):
        _fail("candidate_snapshot must name a candidate")
    candidate = _candidate_from_catalog(catalog, candidate_id)
    _validate_snapshot(snapshot, candidate)
    _validate_catalog_preflight_reference(candidate, record, record_path, policy_path)
    gates = record["gates"]
    if not isinstance(gates, dict) or set(gates) != set(GATE_IDS):
        _fail("preflight record must contain exactly the policy gate IDs")
    blocked_at: str | None = None
    for gate_id in GATE_IDS:
        gate = gates[gate_id]
        if not isinstance(gate, dict):
            _fail(f"{gate_id} gate must be an object")
        status = gate.get("status")
        if status not in PASS_STATUSES:
            _fail(f"{gate_id} has an unsupported status")
        _require_text(gate.get("notes") if status != "not-run" else gate.get("reason"), f"{gate_id} rationale")
        if status == "passed":
            if blocked_at is not None:
                _fail(f"{gate_id} cannot pass after a blocked gate")
            _require_keys(gate, {"status", "evidence", "notes"}, f"passed {gate_id}")
            _validate_passed_gate(gate_id, gate, policy, snapshot, catalog_path)
        elif status == "blocked":
            if blocked_at is not None:
                _fail("only the first unmet preflight gate may be blocked")
            _require_keys(gate, {"status", "evidence", "notes", "blocker"}, f"blocked {gate_id}")
            _validate_blocked_gate(gate_id, gate)
            blocked_at = gate_id
        else:
            if blocked_at is None:
                _fail(f"{gate_id} cannot be not-run before a concrete blocked gate")
            _require_keys(gate, {"status", "reason"}, f"not-run {gate_id}")
    if blocked_at is None:
        if record["blocked_gate"] is not None:
            _fail("an all-passed preflight must set blocked_gate to null")
        if record["decision"] != "eligible-for-full-parity":
            _fail("an all-passed preflight is eligible for full parity only")
    else:
        if blocked_at != record["blocked_gate"]:
            _fail("blocked_gate must name the first blocked gate")
        if record["decision"] not in {
            "blocked-before-export",
            "blocked-before-full-parity",
        }:
            _fail("a blocked record must use a supported blocked decision")
        if blocked_at in EXPORT_PERMISSION_GATES and record["decision"] != "blocked-before-export":
            _fail("a legal/provenance block must be labelled blocked-before-export")
        if blocked_at not in EXPORT_PERMISSION_GATES and record["decision"] != "blocked-before-full-parity":
            _fail("a technical block must be labelled blocked-before-full-parity")
    _require_text(record["next_permitted_action"], "next_permitted_action")
    return {
        "record_id": record["record_id"],
        "candidate_id": candidate_id,
        "decision": record["decision"],
        "blocked_gate": blocked_at,
        "export_eligible": all(
            gates[gate_id]["status"] == "passed" for gate_id in EXPORT_PERMISSION_GATES
        ),
        "full_parity_eligible": blocked_at is None,
    }


def require_export_eligible(summary: dict[str, Any]) -> None:
    if not summary["export_eligible"]:
        raise PreflightBlocked(
            f"{summary['candidate_id']} is not eligible for export: blocked at {summary['blocked_gate']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="candidate preflight JSON record")
    parser.add_argument(
        "--policy",
        type=Path,
        default=Path("models/preflight/balanced-v1/policy.json"),
        help="pinned preflight policy",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path("models/candidates.json"),
        help="candidate provenance catalog",
    )
    parser.add_argument(
        "--require-export-eligible",
        action="store_true",
        help="exit nonzero unless every legal/provenance gate has passed",
    )
    arguments = parser.parse_args(argv)
    try:
        summary = validate_record(arguments.record, arguments.policy, arguments.catalog)
        if arguments.require_export_eligible:
            require_export_eligible(summary)
    except (PreflightError, PreflightBlocked) as error:
        print(f"preflight: {error}", file=sys.stderr)
        return 3
    print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
