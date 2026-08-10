# Golden corpus and candidate quality protocol

Status: foundation implemented; release corpus remains draft.

## Architecture

The root manifest is normalized at load time from SHA-256-pinned catalog fragments.
Only metadata is versioned. Media materializes into a disjoint external cache from
procedural recipes, fail-closed hash-pinned HTTPS files, bounded ZIP members, and
deterministic linear-light composites. Every artifact has an exact encoded identity,
dimensions, mode, role, creator, source page, attribution, and license record.

`manifest.json` also binds `metric-contract.json` by contract ID, protocol ID,
relative path, exact size, and SHA-256. The loader verifies that identity, rejects
symlinks and non-regular files, strictly checks its formula/normalization and
promotion-policy declarations, and executes its reference vectors. This makes the
metric implementation and release thresholds a versioned protocol rather than
mutable evaluator constants.

The current Commons binary URLs point to the live file location. Their expected
hashes prevent silent replacement, but a future upstream replacement can make a
cold cache unavailable. After human approval, mirror the approved exact bytes at a
project-controlled immutable release location before calling the corpus frozen.

The compositor decodes straight RGBA, converts sRGB to linear light, downsamples
premultiplied color and alpha together, pads to a canonical aspect frame, composites
against a versioned background, and writes canonical PNG bytes. Transparent RGB
junk cannot influence the result.

## Evidence tiers

Automatic promotion is restricted to:

- `exact-procedural-alpha`
- `exact-recomposited-alpha`

`published-soft-alpha`, `published-estimated-alpha`,
`published-binary-mask`, and `qualitative-only` are diagnostics and human-review
slices. They never improve an automatic gate. Group balancing prevents several
variants of one source from dominating aggregate SAD.

### Exact-recomposited ground-truth attestation

The root manifest content-addresses `exact-alpha-attestations.json` by registry ID,
safe relative path, exact size, and SHA-256. The registry is metadata-only and uses
`bgd-canonical-json-v1`: UTF-8 JSON with keys sorted, no insignificant whitespace,
non-ASCII emitted directly as UTF-8, and no non-finite numbers. Each exact-recomposited
case pins the canonical SHA-256 of exactly one record, so a review cannot be reused
after changing a case, source, recipe, or alpha artifact.

An attestation must bind all of the following:

- case ID/source group plus exact foreground source, SHA-256, size, dimensions,
  RGBA mode, and EXIF orientation;
- exact resulting grayscale alpha SHA-256, size, and dimensions;
- an allowed independently exact source-alpha method (deterministic vector
  coverage, object-ID render, or controlled synthetic alpha), immutable tool
  revision/artifact hash, and recipe hash;
- the registered compositor ID, its recipe-contract hash, and canonical hash of
  this case's composition parameters;
- immutable source revision, creator/page, provenance evidence, and the exact
  manifest license/evidence, which must already be human-approved and
  redistributable;
- a named independent reviewer, affiliation/contact, real non-future date,
  `approved-exact-ground-truth` disposition, and substantive written basis.

The executable validator rejects traversal, symlinks, changed registry bytes,
duplicate or unknown fields, placeholders, dangling records, record reuse, and all
cross-manifest identity mismatches. License concerns that identify an estimated or
binary matte explicitly disqualify exact evidence. The current registry is empty;
published Commons/PyMatting cases remain diagnostic.

## Metrics and promotion

The evaluator reports SAD, MSE, alpha-matting gradient error, connectivity error,
opaque recall, and empty-scene false-positive rate per case and aggregated by case,
source group, category, and evidence tier. Automatic evidence requires:

- at least 20% group-balanced SAD improvement over the baseline;
- no exact-evidence category SAD regression over 5%;
- complete, valid predictions for the gated comparison;
- baseline and candidate raw outputs produced at removal strength 50;
- exact evidence in every required corpus category;
- at least eight independent `exact-recomposited-alpha` source groups;
- opaque recall of at least `0.98` wherever exact truth contains opaque pixels;
- empty-scene false-positive rate at most `0.001` and empty-scene mean absolute
  alpha error at most `0.01` wherever exact truth is empty.

Near-zero ratio denominators use a fixed `1e-6` floor. Estimated/binary cases remain
visible in the same report but do not vote on promotion.

Promotion also requires a release-eligible corpus: structural coverage must pass,
all used licenses must be human-approved and redistributable, status must be
`release-candidate` or `frozen`, and exact-evidence breadth must pass. Baseline and
candidate sets must come from the same `bg-destroyer-9000` SemVer and immutable
revision and must use ONNX Runtime `1.28.0` on CPU. Reports record the content-addressed
metric contract and this execution profile.

## Prediction index v2

The closed interchange schemas in `crates/bg-qualification/` cover run-descriptor
v2, runner-build-manifest v1, prediction-index v2, and run-report v2.

Each baseline or candidate index is exact-key JSON containing:

- schema version, prediction-set ID, model ID, corpus ID, root corpus-manifest
  SHA-256, and metric protocol;
- producer application, SemVer, and 40- or 64-hex revision embedded into the
  qualification runner at build time;
- the retained runner executable and runner-build-manifest paths, hashes, sizes,
  target triple, Cargo profile, and Rust compiler version;
- model artifact SHA-256 and model-manifest SHA-256;
- queried ONNX Runtime version/build information, `ort` binding/API identity,
  linkage and source/build provenance, explicit CPU execution-provider/device
  selection, provider options, graph optimization, thread policy, and resolved
  thread count;
- exact production preprocessing `bg-inference-oriented-rgb-v2` and postprocessing
  `bg-inference-final-alpha-u8-v1` contract IDs;
- integer removal strength;
- one entry per case with a relative non-symlink path, SHA-256, exact byte size,
  `[height,width]` shape, and `uint8` dtype. Float model planes belong to the
  separate cross-framework parity workflow and cannot enter this final-alpha gate.

The evaluator hashes every plane, rejects traversal and symlinks, records typed
per-case failures without aborting the remaining corpus, and marks an incomplete
comparison ineligible for promotion. The report is written atomically and performs
no network access. The root corpus-manifest hash transitively pins the metric-contract
binding, while the report records the contract ID, protocol ID, path, size, and
SHA-256 directly. Baseline and candidate indexes must use the same exact production
pipeline contracts; alternate handcrafted preprocessing or postprocessing is
rejected before its planes can enter the numerical gate. The final-alpha-u8
contract is also coupled to `uint8` planes, so an unquantized float plane cannot
claim production provenance.

Preprocessing v2 closes a previously implicit input-resize choice. Production first
applies EXIF orientation and converts the decoded image to 8-bit RGB, then uses the
model contract's exact input kernel: `lanczos3-u8` for U²-Net Portable or
`bilinear-u8` for the BiRefNet qualification contracts. Normalization occurs after
that byte resize. Output-mask resize and quantization remain separate closed model
contracts; the resulting model alpha is then bounded by source alpha, and this gate
stores only that exact final `uint8` plane.

Each prediction directory retains
`runner/bg-qualification-runner.bin` and
`runner/runner-build-manifest.json`. The evaluator independently streams and hashes
the executable, hashes/parses the closed build manifest, and cross-checks every
runner/runtime field against prediction provenance. Baseline and candidate indexes
must use the same exact content-addressed runner and the same queried runtime,
provider, and resolved session configuration; matching a version string alone is
insufficient.

Producer binding and runtime binding are independent. A runner built without
`BG_DESTROYER_BUILD_REVISION` accepts only the all-zero diagnostic revision. A build
without the complete `BG_DESTROYER_ORT_SOURCE_*`, `BG_DESTROYER_ORT_BUILD_FLAGS`, and
`BG_DESTROYER_ORT_LINKAGE=static` set records an unbound runtime. Either condition,
or a runner whose build profile is not `release`, leaves promotion incomplete even
when numeric and human review pass. A bound source revision must agree with the
runtime's queried `git-commit-id`; dynamic-runtime evidence is not accepted because
the retained executable would not bind the separate runtime bytes.

Release qualification must use a finalized runner with the exact application
revision and static runtime source/build identity embedded, then run on an isolated
host where the runner, descriptor bundle, model, and corpus cache are immutable.
Pre/post-use hashing is defense in depth, not a substitute for isolation against a
same-user path-replacement race.

## Human-review attestation v1

Passing numeric gates is necessary but not sufficient for promotion. Report
`status` and `numeric_status` are explicitly `numeric-only`. Each candidate also has
a separate `promotion_eligibility` result, and the command exits successfully only
when both the numeric gate and a bound human review pass.

`human-review-attestation.schema.json` defines the closed JSON interchange. One
attestation binds itself to exactly one candidate using its prediction-set and model
IDs, prediction-index SHA-256 and byte size, model artifact and model-manifest
SHA-256 values, corpus ID and root-manifest SHA-256, metric protocol, and producer
application, SemVer, and immutable revision. Changed evidence cannot reuse an old
review. Attestation files must be regular non-symlinked files no larger than 1 MiB.

The `bgd-human-alpha-review-v1` protocol requires a named human reviewer,
affiliation, real non-future ISO review date, and non-placeholder notes. The
reviewer inspects
every manifest case in each required slice at 100% and 200% over checker, white, and
black backgrounds, comparing the oriented source and candidate result. Hair, fur,
and thin-structure review checks foreground retention, severed detail, halos, and
background leakage; empty-scene review checks any hallucinated foreground. Each of
`portrait-hair`, `fur`, `thin-structures`, and `empty` receives exactly one `passed`
or `failed` disposition. `pending`, `unknown`, omitted cases, cherry-picked subsets,
automated reviewers, and placeholder identities or notes are invalid evidence.

Pass one `--human-review /absolute/review.json` for each reviewed candidate. A
missing attestation still produces the numeric diagnostic report, but promotion is
`incomplete` and the command exits nonzero. A structurally invalid or mismatched
attestation is a report-contract error; a valid `failed` disposition is a conclusive
promotion failure.

`bg-inference` exposes a read-only native float model plane and the exact final,
oriented, source-alpha-bounded `uint8` plane used by RGBA assembly. The non-Tauri
`bg-qualification` runner consumes a content-addressed run descriptor, invokes those
same production stages at strength 50, and atomically emits prediction-index v2.
Python only derives and verifies corpus/model metadata; it does not approximate
production decode, preprocessing, resize, inference, or alpha application.

## Current gaps

The manifest has 60 cases and meets every category, aspect, orientation, RGBA, and
40-independent-natural-source minimum. The 39 Commons records are byte-audited but
await human legal sign-off. Those Commons mattes are estimated/binary evidence, so
additional defensible exact-alpha sources
are also needed before a quality result can represent natural edge performance. In
particular, exact portrait/hair, fur, product, and thin-structure categories and all
eight required exact-recomposited source groups are still missing, so the evaluator
must report automatic promotion as incomplete.
