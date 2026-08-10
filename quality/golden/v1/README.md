# Golden corpus v1

This directory is the metadata-only source of truth for the background-removal
qualification corpus. No photograph, mask, prediction plane, or generated image may
be committed here.

## Layout

- `manifest.json`: root coverage policy plus content-addressed catalog and metric
  contract references.
- `commons-catalog.json`: normalized licenses, remote sources, artifacts, and 39
  deterministic derived cases.
- `commons-audit.json` and `commons-audit-supplement.json`: immutable upstream
  identities and oldid-specific license evidence hashes used to rebuild the catalog.
- `generator-contract.json`: procedural fixture contract.
- `compositor-contract.json`: straight-alpha, linear-light composite contract.
- `metric-contract.json`: executable metric formulas, normalization, aggregation,
  promotion thresholds, guardrails, and reference vectors.
- `metric-contract.schema.json`: coarse interchange schema for that contract. The
  strict executable validator is
  `tools/model-export/export_tools/metric_contract.py`.
- `exact-alpha-attestations.json`: currently empty, manifest-pinned registry for
  independently reviewed exact-recomposited ground truth.
- `exact-alpha-attestations.schema.json`: closed registry and attestation-record
  interchange schema. The executable validator is
  `tools/model-export/export_tools/exact_alpha_attestation.py` plus corpus binding
  checks in `corpus.py`.
- `exact-alpha-attestation-template.md`: deliberately non-loadable authoring
  template and registry/hash update sequence.
- `human-review-attestation.schema.json`: closed schema for review evidence bound to
  one exact candidate prediction index, model, corpus manifest, and producer revision.
- `manifest.schema.json`: coarse interchange schema. The stricter executable
  validator is `tools/model-export/export_tools/corpus.py`.
- `license-review.md`: release-review procedure and current blockers.

Catalog paths are relative to this directory and SHA-256 pinned by the root manifest.
The loader rejects changed, missing, duplicate, escaping, or structurally unexpected
catalogs before validating the normalized tables.

The metric contract is independently bound by ID, protocol ID, relative path, exact
byte size, and SHA-256. Validation rejects a missing, changed, non-regular, symlinked,
or escaping contract before any corpus gate runs. It also compares every declared
formula and threshold with the supported implementation and executes all pinned
reference vectors. A metric or promotion-policy change requires a new protocol and
an intentional code change; editing JSON alone cannot move the gate.

## Current audited state

- 60 cases and 159 artifacts.
- Exactly 20 square, 20 portrait, and 20 landscape cases.
- Required portrait/hair, fur, product, thin-structure, translucent,
  multiple-object, empty-scene, graphics/text, and geometry/orientation counts.
- EXIF orientations 1 through 8.
- 13 RGBA inputs, including 12 with nonopaque source alpha.
- 39 byte-identified Commons originals plus one PyMatting source group.
- All 40 required independent natural source groups.
- 39 Commons license records pending human legal sign-off.

The corpus therefore stays `draft`. Structural coverage passes. Development
validation permits visible pending records; release validation intentionally fails.

## Materialization

From `tools/model-export`:

```bash
uv sync --frozen
uv run python golden_corpus.py materialize \
  --cache-root /absolute/path/outside/the/repository \
  --contact 'mailto:<replace-with-your-real-maintainer-address>'
uv run python golden_corpus.py verify \
  --cache-root /absolute/path/outside/the/repository
```

After the first verified fetch, add `--offline` to prove no network is needed.
Every download is HTTPS, size- and SHA-256-pinned, written atomically, paced per
host, and rejected on mismatch. ZIP sources additionally pin the member inventory,
block traversal/symlinks, and verify each extracted member.

The Commons URLs currently name live upload locations rather than archival binary
URLs. Hashes make replacement fail closed, not continuously available. Human review
and an immutable project-controlled mirror are required before freezing a release
corpus.

## Qualification evidence binding

The closed run-descriptor v2, runner-build-manifest v1, prediction-index v2, and
run-report v2 schemas live with `crates/bg-qualification/`, not in this metadata
directory. Run-descriptor v2 binds a content-addressed runner-build manifest as well
as this root corpus manifest, its transitive metadata, every input, the model
contract, and model bytes. Prediction-index v2 retains the exact runner at
`runner/bg-qualification-runner.bin` and its build manifest at
`runner/runner-build-manifest.json`, then records target/compiler/profile and the
queried ORT/provider/session identity. The evaluator re-hashes those files and
requires the baseline and candidate to use the same exact runner/runtime profile.

The production preprocessing identity is `bg-inference-oriented-rgb-v2`. Model
contracts now choose the input-byte resize explicitly: `lanczos3-u8` for U²-Net
Portable and `bilinear-u8` for the BiRefNet qualification contracts. This is distinct
from each model's output-mask postprocessing and resize contract.

Unbound evidence remains useful only for diagnostics. Promotion requires a nonzero
application revision embedded in a `release` runner and complete ORT
source/archive/build metadata embedded with static linkage. It also requires an
isolated qualification host whose finalized runner, descriptor bundle, model, and
corpus cache cannot change during the run, in addition to all corpus, numeric,
human-review, legal, resource, parity, and platform gates.

## Evidence policy

Only `exact-procedural-alpha` and `exact-recomposited-alpha` may affect automatic
model promotion. The present Commons cutouts are intentionally labeled
`published-estimated-alpha`, except the billiard chalk binary mask. Their
linear-light recompositions are exact transformations of the published alpha, but
the upstream alpha itself is not known physical ground truth. These cases remain
valuable for diagnostics and required human review, never for gaming an approval
threshold.

Do not relabel evidence to make a model pass. New exact-recomposited cases require
an independently defensible exact source-alpha process and written provenance.
Even a numerically strong result stays ineligible until exact evidence represents
every required category and at least eight independent exact-recomposited source
groups.

Every `exact-recomposited-alpha` case must reference one registry record by ID and
canonical record SHA-256. The record binds the case/source group, exact RGBA
foreground and resulting L-alpha identities, allowed synthetic/vector/object-ID
derivation method, immutable recipe and tool identities, pinned compositor recipe
and parameter hashes, source revision and approved redistributable license, and a
named independent human reviewer with a substantive exactness basis. Estimated or
binary provenance, pending licensing, placeholders, future dates, record reuse, or
any byte/artifact mismatch fails corpus validation. The checked-in registry remains
empty, so the current draft gains no automatic evidence from this contract alone.

A numeric pass alone is not promotion approval. A separately content-addressed
`bgd-human-alpha-review-v1` attestation must cover every manifest case in the
portrait/hair, fur, thin-structure, and empty-scene review slices. Named reviewer,
affiliation, real date, per-slice passed/failed disposition, and substantive notes
are mandatory. Attestations and prediction media remain external evidence; do not
commit filled candidate reviews or outputs to this metadata directory.
