# Exact-alpha attestation record template

This is a non-loadable authoring template. Replace every angle-bracket marker, add
the completed record to `exact-alpha-attestations.json`, compute its
`bgd-canonical-json-v1` SHA-256, and place that hash plus the registry/attestation IDs
in the matching case's `ground_truth_attestation`. Then update the registry binding's
size and SHA-256 in `manifest.json`. Never use an estimated, extracted, or binary
published matte as an exact source.

```json
{
  "schema_version": 1,
  "attestation_id": "<unique-lowercase-id>",
  "case_id": "<exact-case-id>",
  "source_group": "<exact-source-group>",
  "foreground_artifact": {
    "artifact_id": "<foreground-artifact-id>",
    "source_id": "<source-id>",
    "sha256": "<64-hex>",
    "size_bytes": 1,
    "width": 1,
    "height": 1,
    "mode": "RGBA",
    "exif_orientation": 1
  },
  "result_alpha_artifact": {
    "artifact_id": "<alpha-artifact-id>",
    "sha256": "<64-hex>",
    "size_bytes": 1,
    "width": 1,
    "height": 1,
    "mode": "L"
  },
  "source_alpha_derivation": {
    "method": "<controlled-synthetic-alpha|deterministic-object-id-render|deterministic-vector-coverage>",
    "output_semantics": "exact-straight-alpha-object-coverage",
    "tool": {
      "name": "<tool-name>",
      "version": "<semver>",
      "immutable_revision": "<40-or-64-hex>",
      "artifact_sha256": "<64-hex>",
      "source_url": "<immutable-https-url>"
    },
    "recipe_sha256": "<64-hex>"
  },
  "corpus_derivation": {
    "method": "source-alpha-through-pinned-compositor",
    "compositor_id": "bgd-linear-composite-v1",
    "recipe_contract_sha256": "<64-hex>",
    "parameters_sha256": "<canonical-composition-parameters-sha256>"
  },
  "source_provenance": {
    "creator": "<source-creator>",
    "source_page": "<immutable-https-url>",
    "immutable_source_revision": "<40-or-64-hex>",
    "provenance_evidence_sha256": "<64-hex>",
    "license_id": "<manifest-license-id>",
    "license_spdx": "<spdx-expression>",
    "license_evidence_sha256": "<manifest-license-evidence-sha256>",
    "independence_statement": "<substantive source-alpha provenance statement>"
  },
  "review": {
    "reviewer_name": "<named-human-reviewer>",
    "reviewer_affiliation": "<affiliation>",
    "reviewer_contact": "<mailto-or-https-contact>",
    "independent_of_source_creator": true,
    "review_date": "<nonfuture-yyyy-mm-dd>",
    "disposition": "approved-exact-ground-truth",
    "exactness_basis": "<substantive review of geometry, tool, recipe, source alpha, and resulting alpha>"
  }
}
```
