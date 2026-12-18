# Codec qualification registry

This directory is evidence plumbing, not a production codec implementation. Nothing
under `tools/codec-qualification/` is read by the desktop application, and a record
here must never add an extension, encoder, decoder, or UI choice. Production support
still requires a separate reviewed change after every gate passes.

## Fixture definitions are not execution results

`../../codecs/fixtures/v1/manifest.json` is a candidate-agnostic definition of the
external codec corpus. Its `fixture_status` values describe only whether a fixture
lane is incomplete, definition-complete, blocked on legal review, or rejected as a
definition. The fixture vocabulary deliberately has no `passed` or `failed` runtime
status. Even `definition-complete` means only that every immutable v1 semantic class
has an accepted or rejected case with verified external bytes, independent reference
planes, and media/tool licenses approved by a named human. It is not evidence that a
candidate decoded or encoded anything, and it cannot make a candidate
promotion-eligible.

Accepted AVIF encode definitions bind two pixel identities separately:

- `input_pixel_facts` describes the exact source straight RGBA8 bytes, including the
  extracted alpha-plane hash, complete alpha population, and dirty hidden-RGB hash;
- `expected.pixel_facts` describes the independently decoded reference bytes and is
  cross-bound to separate raw RGBA8 and alpha8 artifacts.

The validator reads both planes from the disjoint external cache, recomputes those
facts, requires source/reference dimensions and alpha to be exact, and verifies the
observed RGB error against the case's explicit comparison bounds. This prevents
output/reference facts from standing in for an unrecorded encoder source.

Candidate execution remains separate from fixture definition. The strict descriptor
and result-attestation contracts now live under
`../../codecs/qualification/v1/`, and `validate_run.py` verifies them. This validator
does not execute a candidate; there is still no execution runner. The fixture
manifest therefore records `contracts-implemented-runner-pending`, while both
`fixture_manifest_is_execution_evidence` and `fixture_definition_can_promote` remain
immutably false. Its explicit pending payload bridge also records that an encoder's
`candidate-container` has not yet been independently decoded and cross-bound to the
observed RGBA/alpha planes. Merely attaching an AVIF-shaped result artifact cannot
close that bridge.

The run descriptor binds all of the following to exact bytes or canonical hashes:

- the raw candidate registry, exact candidate record hash, and a stable execution
  contract hash over its source, decode, encode, and security contracts;
- the raw fixture manifest, every verified fixture artifact through a canonical
  artifact-root digest, the lane, fixture-definition status, and sorted case set;
- the producer application revision, runner binary, release target/profile/source
  state, complete native-artifact inventory, compiler/linker/build-system identity,
  build command and environment, and canonical toolchain hash. Every native artifact
  cross-binds its candidate source revision/archive, the candidate component's exact
  ordered `required_build_options` and canonical hash, and a separately hashed,
  complete ordered list of the non-path configure options effective for that target
  and toolchain. The validator derives whether the effective list covers every
  candidate-required option and rejects duplicate option keys;
- a canonical runtime binding that records the linked component set and exposed
  capabilities. An `exact` relation means the source/component/capability identities
  are exact and every candidate-required option is covered. It does not mean the
  cross-target minimum is a complete build, nor that Linux x64 deltas apply to
  Windows or macOS. Correctness of each asserted complete effective list remains
  behind the registry's source-build payload interlock;
- an offline/no-system-codec/fresh-process execution policy plus the exact arguments,
  reference generator, worker, timeout, and address-space limit for every case.

Qualification run v1 accepts only `diagnostic` descriptors, and its result schema
and validator require `promotion_evidence_eligible=false`. This remains true for a
definition-complete lane, a clean release/offline producer, every passing case, and
an exact runtime relation: those facts are useful diagnostics but cannot bypass the
closed registry interlock, runner-pending fixture contract, unparsed evidence
payloads, or pending encoder-container bridge. A future promotion mode needs a new
reviewed, content-addressed contract; changing a boolean is not a bridge.

The result attestation binds the raw descriptor SHA-256/size, all resolved identities,
a canonical per-case index hash, and a canonical result-artifact-root hash. The
validator opens every result/reference file without following symlinks, verifies
size and SHA-256, and consumes that same checked handle while recomputing raw pixel
facts and comparisons. Rejected cases must match the fixture's exact typed rejection.
Every result is diagnostic-only and must set both
`promotion_evidence_eligible=false` and `candidate_promotion_claim=false`. A passing
target-specific record is not a registry promotion, four-target package result,
legal approval, or production release decision.

Run-descriptor inputs and result artifacts belong in immutable external roots. The
validator rejects either a repository-contained root or a root that is an ancestor
of the repository, as well as overlap between the immutable input and result roots.
No checked-in descriptor or attestation example is provided because a plausible
sample could be mistaken for executed evidence. Validate an externally produced
bundle with:

```bash
python3 tools/codec-qualification/validate_run.py \
  /absolute/path/to/run-descriptor.json \
  --input-root /absolute/path/to/immutable-codec-run-inputs

python3 tools/codec-qualification/validate_run.py \
  /absolute/path/to/run-descriptor.json \
  --input-root /absolute/path/to/immutable-codec-run-inputs \
  --attestation /absolute/path/to/result-attestation.json \
  --result-root /absolute/path/to/immutable-codec-run-results
```

## Parallel diagnostic v2 contracts

Qualification v2 is a parallel, static contract revision. It does not change a byte
or semantic rule in fixture/run/result v1, populate the checked-in v1 fixture
manifest, implement a corpus/result-attestation runner, or claim that any independent
decoder has been reviewed. Its schemas are:

- `../../codecs/fixtures/v2/manifest.schema.json` for fixture manifest v2;
- `../../codecs/qualification/v2/run-descriptor.schema.json` and
  `result-attestation.schema.json` for the root run/result v2 contracts;
- `../../codecs/qualification/v2/independent-decode-receipt.schema.json` and
  `runner-build-manifest.schema.json` for their subordinate contracts;
- `../../codecs/qualification/v2/source-build-payload-descriptor.schema.json` for
  the separate diagnostic bridge over a raw Linux v4 source-build bundle.

The subordinate receipt and build manifest intentionally use `schema_version: 1`
and IDs ending in `-v1`. They are the first semantic versions of those document
types, even though the root v2 lane is the first consumer that requires them. The
root v2 validators require those exact identities; there is no skipped receipt-v1
or build-manifest-v1 contract and no misleading subordinate v2 alias.

Fixture v2 replaces free-form execution intent with a typed
`bgd-codec-case-execution-request-v2`. It records the exact candidate entry point,
input artifact, transform policy, and, for encode, every frozen codec option. A
rejected `encode-options` case cannot use a request that the frozen candidate
contract fully supports. An encoder or container-probe rejection cannot claim
that a full decode started, and a decode-stage rejection may make that claim only
for the explicit `truncated-or-malformed` semantic class. Generator source
archives, executable bytes, recipes, license evidence, media, and receipts are
verified file bindings beneath one external artifact-root descriptor; a source URL
or digest without the exact archive file is insufficient. The semantic coverage
matrix is immutable under
`bgd-codec-fixture-coverage-v2` and its canonical hash; a fixture cannot weaken its
own required classes. Accepted encode claims are nonvacuous: hidden-RGB cases need
at least one transparent source pixel with nonzero RGB and exact preservation of
all hidden RGB; soft-alpha cases need a partial-alpha source pixel; and
`quality-100-lossy` needs both a color-quality-100 request and bounded-RGB,
exact-alpha comparison with observed nonzero RGB error. An accepted decode
hidden-RGB claim likewise needs nonzero RGB beneath at least one transparent
expected pixel. This first v2 contract accepts AVIF media only. HEIC/HEIF
is fixed to `blocked-legal`, and every HEIC/HEIF case is rejected until a
separately reviewed successor follows the legal gate in `AGENTS.md`.

Fixture v2 is explicitly definition-incomplete. Some immutable coverage names
describe container semantics this static consumer cannot derive from bytes,
`deterministic-bounded-workers` requires at least two fresh candidate processes,
and safe quality-specific RGB bounds are not frozen. V2 therefore rejects
`definition-complete` and fixes every coverage `complete` value false under blocker
`semantic-fixture-attestation-contract-pending`. Mechanically checkable classes
still fail closed here, but unparsed class labels cannot be aggregated into a
definition-complete claim. A reviewed successor must add content-addressed semantic
attestations, repeated-run evidence, and frozen numeric bounds before reopening that
state.

Every accepted fixture case has a parsed
`bgd-codec-independent-decode-receipt-v1`, not merely matching raw plane files:

- an accepted decode receipt consumes the case's exact `input-container` and
  produces the exact expected RGBA8 and alpha8 planes;
- an accepted encode fixture receipt consumes its exact `expected-container` and
  produces the exact expected planes;
- a passing encode result retains a new receipt that consumes that run's exact
  `candidate-container` and produces that run's exact observed planes.

Container identity includes artifact ID, role, SHA-256, byte size, and media type.
Plane identity includes IDs, hashes, byte sizes, parsed pixel facts, and the
canonical pixel-facts hash. A receipt for container A cannot be attached to
container B, and unrelated or copied planes cannot close the bridge without a
receipt that names those exact bytes. The receipt also binds the decoder family,
immutable revision, verified source-archive hash, protocol, executable, recipe,
canonical invocation, bounded process options, integer-exact timing, and successful
exit facts. Its measured duration cannot exceed its exact invocation timeout. For
an accepted encode fixture, that decoder must also be structurally disjoint from
the generator of the exact expected container across implementation family,
revision, source archive, executable, and recipe identities. An accepted decode
applies the same check against its exact input-container generator. These
structural checks do not replace shared-lineage review.

Run v2 binds the exact candidate record/runtime and an exact
`bgd-codec-runner-build-manifest-v1`. That build manifest must retain the exact 15
role/path-labeled validator, shared-dependency, reader, and schema sources in
`bgd-codec-runner-contract-set-v1` plus their canonical set hash. The authoritative
consumer requires every bound source identity to equal the same canonical path in
the executing application-revision checkout; an arbitrary or partial source list
is invalid, and historical evidence requires its exact checkout.
Structural independence is derived against
the candidate's exact linked component IDs, names, roles, revisions, source-archive
hashes, runner hash, and native-artifact hashes. It is not trusted from a producer's
`independent_of_candidate` string. A disjoint result is still recorded only as
`structurally-disjoint-review-pending`; the validator cannot inspect shared source
lineage or replace a named human review. Result v2 therefore fixes
`promotion_evidence_eligible=false`, `candidate_promotion_claim=false`, and
`independent_implementation_review_complete=false`. Candidate and independent
process intervals must also fit inside the exact attested run interval.

Additional AVIF qualification diagnostics now live beside the existing probes:

- `tools/codec-probes/avif-independent-cross-binding`: candidate encode to
  structurally disjoint `libgav1` independent decode with container/sample/plane
  cross-binding facts;
- `tools/codec-qualification/run_avif_corpus_v2.py`: descriptor-bound corpus
  diagnostic report (not a v2 result attestation);
- `tools/codec-qualification/run_avif_semantic_evidence_v2.py`: definition-input
  hidden-RGB/soft-alpha semantic evidence over the frozen procedural raster;
- `tools/codec-qualification/run_avif_determinism_v2.py`: fresh-process independent
  join determinism check across two temporary outputs;
- `tools/codec-qualification/validate_external_fixture_license.py`: external fixture
  license evidence contract with mandatory `human_license_approval=false` until
  reviewed;
- `tools/codec-qualification/fuzz_avif_production_entry.py`: production-entry fuzz
  corpus index plus optional malformed-input corpus materialization
  (`--write-corpus`, `--validate-corpus`). Native sanitizer execution against the
  production decode entry point remains outstanding.
- `tools/codec-qualification/run_avif_production_entry_fuzz_v1.py`: dry-run or
  executor-backed security reports over the malformed-input corpus
  (`--dry-run`, `--execute`, `--require-sanitizers`). Reports remain
  qualification-only and do not satisfy the registry security bridge.
- `tools/codec-qualification/validate_avif_cve_review_v1.py`: pending CVE review
  evidence binding pinned component revisions and the registry cutoff without
  claiming human approval.
- `tools/codec-qualification/fetch_avif_source_archives.sh`: download and
  hash-verify the three pinned libavif/dav1d/libaom archives into an external
  cache outside the repository.
- `tools/codec-qualification/avif_case_worker_client.py` and
  `run_avif_case_worker_fuzz_executor.py`: qualification-only malformed-input
  adapter for the gated `bg-avif-case-worker` decode protocol once a native
  worker binary exists. The shell wrapper
  `run_avif_case_worker_fuzz_executor.sh` matches the
  `run_avif_production_entry_fuzz_v1.py --execute` calling convention when
  `BG_DESTROYER_AVIF_CASE_WORKER_BIN` is set.

Toolchain and archive blockers for the v4 rebuild are documented in
`../../docs/codec-qualification/avif-v4-linux-toolchain-blocker.md`.

See `docs/codec-qualification/external-fixture-license-contract.md`.

The fixture-bound independent executable has an additional, separate Linux x64
diagnostic build record at
`docs/codec-qualification/libgav1-independent-runner-build-contract.md`. It binds
the exact standalone `bg-avif-libgav1-independent` Rust/C source set, locked
vendored Cargo packages, sealed `libgav1` source-build inputs, tool identities,
commands, and two byte-identical clean binaries. It is not a replacement for the
candidate supervisor's generic runner-build manifest, a fixture license approval,
an independent-decode receipt, or a promotion gate.

Result status is a recomputed verdict, not an alias for process exit. A candidate
process `success` or `typed-rejection` is a clean outcome: it is `passed` only when
it exactly satisfies the fixture and is otherwise `failed`. Exit error, signal,
timeout, and spawn error remain `error`; `not-run` has no candidate execution.
Failed accepted decode output retains its exact RGBA/alpha planes, while a failed
accepted encode comparison retains the candidate container, successful independent
receipt, and exact independently decoded planes. The validator re-hashes those artifacts,
recomputes pixel facts and comparison bounds, and rejects a failed label when the
output actually meets the fixture. Unexpected rejection of an accepted case,
unexpected success of a rejected case, and a rejected case's mismatched typed
rejection likewise retain their stage-appropriate facts and must genuinely differ
from the fixture expectation. Every observed rejection keeps the fixture safety
rules: it creates no partial output, encode and container-probe cannot claim a full
decode, and only a decode-stage `truncated-or-malformed` case may claim one. Failure
`kind` and `stage` pairs are a closed enum; free-form messages never determine the
verdict.

If candidate encode succeeds but its configured independent decoder then fails,
the result uses the tagged `independent_decode.kind=failed` variant. It retains the
exact candidate container and cross-binds the configured generator, executable,
recipe, bounded process options, timing, exit, and typed failure. It cannot contain
a receipt or decoded planes. A clean independent typed rejection is a failed case;
independent exit error, signal, timeout, or spawn error is an error rather than a
candidate quality verdict. Non-timeout stage duration must be no greater than the
configured timeout. A timeout duration must be at least that timeout and may exceed
it by at most the fixed 5,000 ms process-termination/reaping grace. The grace is not
additional work time and cannot turn a timeout into a clean result.

All canonical value hashes use
`bgd-contract-value-canonical-json-sha256-v1`: encode
`{"contract": <contract-id>, "value": <value>}` as UTF-8 JSON with sorted keys,
`,`/`:` separators, no floats, and no duplicate keys, then take SHA-256. Receipt,
runner-build, and result self-hashes omit only the document's named self-hash field.
The contract identifier and convention are visible in every relevant schema and
validated by the shared standard-library implementation.

The authoritative v2 consumers intentionally support Linux validation hosts only.
They pre-`lstat` every input-root directory from `/`, open the same chain with
`O_DIRECTORY|O_NOFOLLOW` and `dir_fd`, compare device/inode/type at every level, and
fail closed if a root or parent is replaced. Bound files are
hashed and consumed through the same open handle. This host limitation does not
change the four producer targets that a future runner-build manifest may name; it
means Windows/macOS evidence must currently be transported to an immutable external
root and consumed on Linux. Equivalent native anchored readers require a separate
review. Run v2 also rejects a registry containing bound evidence files until that
legacy-registry payload reader has an equivalent anchored bridge; there is no v1
check/open fallback.

No v2 fixture data, descriptor, build manifest, receipt, or attestation is checked
in because synthetic-looking documents could be mistaken for executed evidence.
The unit tests construct compact external temporary bundles only. Once a real
producer exists, validate an external bundle with:

```bash
python3 tools/codec-qualification/validate_fixture_manifest_v2.py \
  /absolute/path/to/fixture-manifest-v2.json \
  --artifact-root /absolute/path/to/immutable-codec-fixture-cache

python3 tools/codec-qualification/validate_runner_build_manifest_v2.py \
  /absolute/path/to/runner-build-manifest-v1.json \
  --input-root /absolute/path/to/immutable-codec-run-inputs

python3 tools/codec-qualification/validate_independent_decode_receipt_v2.py \
  /absolute/path/to/independent-decode-receipt-v1.json

python3 tools/codec-qualification/validate_run_v2.py \
  /absolute/path/to/run-descriptor-v2.json \
  --input-root /absolute/path/to/immutable-codec-run-inputs \
  --attestation /absolute/path/to/result-attestation-v2.json \
  --result-root /absolute/path/to/immutable-codec-run-results
```

These commands validate supplied evidence only. They never generate media, build a
runner, or promote a codec. The separate `run_avif_case_supervisor_v2.py` launcher
is deliberately not an evidence command: on Linux it may execute one descriptor-
bound candidate case through the guarded supervisor, but retains no result artifact
and cannot produce or amend a v2 attestation.

```bash
BG_DESTROYER_AVIF_CASE_SUPERVISOR=/absolute/path/to/bg-avif-case-supervisor \
  python3 -m unittest tools/codec-qualification/test_run_avif_case_supervisor_v2.py -v
```

The launcher accepts `--descriptor`, `--input-root`, and `--case-id`, validates the
complete descriptor before execution, opens its bound runner and fixture through
anchored handles, and invokes the runner through its inherited descriptor. It has no
result-root argument and does not retain an execution artifact.

`run_avif_independent_join_v2.py` has the same descriptor-only arguments but admits
only an accepted AVIF encode case. It chains the verified candidate response to the
separately fixture-bound independent executable in a fresh empty-environment
Bubblewrap network namespace with `no_new_privs` and the descriptor's address-space limit. It validates
the returned path-free `BGDLGJ01` response before forwarding it, and likewise has no
output path, artifact, receipt, or attestation behavior. The runner-build manifest
now content-addresses both launcher sources (15 exact source roles).

```bash
python3 -m unittest tools/codec-qualification/test_run_avif_independent_join_v2.py -v
```

### Raw source-build payload bridge

`validate_source_build_bridge.py` is a subordinate diagnostic bridge, not the
registry promotion bridge. Its path-free
`bgd-codec-source-build-payload-descriptor-v1` records the exact current registry,
candidate, Linux target, v4 report, v3 inventory, bounded counts, runtime probe, and
negative claims. It fixes `registry_gate_effect=none`, satisfies an empty list of
registry payload bridges, and cannot call its disposition “passed.” The exact six
source/schema dependencies of the consumer are hashed under
`bgd-codec-source-build-consumer-contract-set-v1`.

The descriptor is not a reusable validation receipt. Every validation derives
`evidence/source-build-report.<sha256>.json` from its recorded digest and reconsumes
the raw report, inventory, three source snapshots, 68 bounded logs, and ten native
artifacts through the v4 consumer. A forged or stale descriptor therefore fails
when the raw bundle is absent or changed. Emit a descriptor only after raw
validation, then validate the saved external descriptor against the raw bundle:

```bash
python3 tools/codec-qualification/validate_source_build_bridge.py \
  --bundle-root /absolute/path/to/source-build-bundle \
  --emit-report-sha256 <64-lowercase-hex-report-digest>

python3 tools/codec-qualification/validate_source_build_bridge.py \
  --bundle-root /absolute/path/to/source-build-bundle \
  --descriptor /absolute/path/to/source-build-payload-descriptor-v1.json
```

This closes only a typed aggregation interface over the existing Linux diagnostic.
It deliberately does not modify `codecs/candidates.json`, does not satisfy any of
its four top-level payload bridges, and does not turn same-host path-normalized,
non-transitively-addressed, same-stack smoke evidence into reproducibility,
independent parity, package, or promotion evidence.

Fixture media, generator executables/recipes, and license evidence live only in an
external cache. Validation requires `--artifact-root` as soon as the manifest has a
binding, rejects repository-contained roots and symlinks, and verifies every exact
SHA-256 and byte size. Example:

```bash
python3 tools/codec-qualification/validate_fixture_manifest.py \
  codecs/fixtures/v1/manifest.json \
  --artifact-root /absolute/path/to/immutable-codec-fixture-cache
```

The checked-in manifest is intentionally empty, so its structure can be validated
without an artifact root while all lanes remain incomplete or blocked-legal.

## Procedural AVIF encode-source definition input

`generate_avif_raster_fixture.py` is a qualification-only producer whose checked-in
source declares only Python-standard-library dependencies. It creates one frozen
37x29 straight-sRGBA8 source with asymmetric coordinate ramps, hard alpha edges,
all 256 alpha values, and an RGB triplet other than `(0,0,0)` at every zero-alpha
sample. The producer also extracts the source's exact raw alpha8 plane. Its declared
source-level network-operation set is empty, but the run is neither network-isolated
nor network-observed and the report makes no claim about runtime network activity.

Generation and verification require Linux `/proc/self/exe`, no-follow descriptor
operations, and an unoptimized isolated/no-site interpreter. A platform without
those facilities fails closed. Create a fresh external bundle and verify it in a
separate isolated invocation with:

```bash
fixture_root="$(mktemp -d /tmp/bg-destroyer-avif-raster.XXXXXX)"
python3 -I -S tools/codec-qualification/generate_avif_raster_fixture.py \
  --output-root "$fixture_root"
python3 -I -S tools/codec-qualification/generate_avif_raster_fixture.py \
  --verify-root "$fixture_root"
```

The raw identities frozen by recipe v1 are:

- RGBA8: 4,292 bytes, SHA-256
  `4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1`;
- extracted alpha8: 1,073 bytes, SHA-256
  `eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8`;
- concatenated hidden RGB at the 62 zero-alpha samples: 186 bytes, SHA-256
  `e4039ac494a3c20cdc582c7a101d00e613b6ab24578d9dabd9e7454157ca7cd1`.

The producer accepts only an explicit, existing, empty, absolute, canonical root
that is initially disjoint from the repository. It anchors that root and every read
with no-follow directory descriptors, binds the opened `artifacts` child back to its
live parent entry by device/inode, and repeats path/inode/containment checks before
and after publication and verification. These checks reject redirected success, but
they cannot prevent the same user from renaming an ancestor, the anchored root, or
the bound child in the interval between a check and a write. Use a stable output
parent on an isolated evidence host; a detected move fails the operation and triggers
scoped rollback.

Each content-addressed RGBA8, alpha8, canonical recipe, and canonical generation
report file is published without overwrite and fsynced before its directory entry is
fsynced. The report is published last. On failure, rollback removes only device/inode
identities recorded for that invocation and fsyncs changed directories. It refuses
removal when its pre-unlink identity check observes a change. The same-user race
caveat above still applies to the initial directory-create/open and final
check/unlink intervals. If safe rollback is incomplete, the error says so and the
dedicated root must be discarded rather than reused.

The recipe filename uses the SHA-256 of its exact newline-terminated file bytes. The
recipe remains schema v1; the hardened generation report is schema v2. The report
filename uses its declared self-hash contract:
SHA-256 of canonical JSON with `report_sha256` omitted and without a trailing newline.
Its full raw-file hash is necessarily different after `report_sha256` is inserted, so
the command prints both `report_self_sha256` and `report_file_sha256`. This difference
is deliberate, not an identity mismatch.

The producer captures the script path's bytes during module initialization and
requires that path to retain the same bytes before creating or accepting a report.
This rejects post-initialization replacement but does not claim access to the Python
loader's earlier private source buffer. The executable identity is read from the
running Linux process through `/proc/self/exe`, not mutable `sys.executable`; the
isolated/no-site flags are recorded and validated. The standard library and dynamic
host runtime remain intentionally non-transitively-content-addressed. Raw raster and
recipe identities remain stable across output roots, while a report changes with
these recorded producer observations.

This bundle is **definition input only**. It is not independently decoded AVIF
reference output, a definition-complete fixture, candidate execution evidence, or
promotion evidence. The generator makes no human license, generated-media,
redistribution, or manifest-approval claim. Do not add these artifacts to the
checked-in fixture manifest until an independent reference lane, exact provenance
and license records, and named-human approvals satisfy that manifest's complete
contract. The checked-in manifest must remain empty while those gates are pending.

## Candidate registry

`../../codecs/candidates.json` accepts a candidate only after it has an immutable
source graph and a concrete, bounded pixel contract. A listed candidate remains
non-runnable and unsupported. Registry v1 has a required top-level
`promotion_interlock`: `promotion_enabled` is fixed to false and
`evidence_payload_validation` is fixed to `incomplete`. This is intentional. The
current validator proves evidence file identity and evidence-kind placement, but it
does not yet parse every evidence payload schema or cross-bind every payload to the
candidate and aggregate promotion decision. Candidate records are strict and
content-addressed:

- every native source component pins an immutable revision, source archive SHA-256,
  exact byte size, license expression, and sorted cross-target
  `required_build_options`. These are a minimum contract, never a complete target
  build invocation;
- AVIF and HEIC/HEIF use independent records and cannot share a promotion decision;
- the decode contract fixes brands, still-image exclusions, allocation limits,
  transform order, unassociated hidden-RGB preservation, ICC/CICP behavior, bit depths, chroma/range, and
  the deterministic RGB conversion backend;
- the current AVIF record fixes the ordered compatible-brand allowlist to `avif`,
  `mif1`, `miaf`, `MA1A`; a policy named `allowlist-only` without its actual list is
  invalid;
- an encoder contract fixes bit depth, chroma, range, color, lossless alpha quality,
  the supported 1–100 color-quality range, speed, thread count, metadata stripping,
  and determinism;
- source, legal, security, parity, round-trip, package, SBOM, and notices evidence is
  represented only by bounded relative-path/SHA-256/size bindings;
- all four supported targets have separate native-build and installed-package
  evidence; an operating-system codec, runtime plugin, silent network request, or
  build-time network dependency cannot pass;
- a legal `passed` result requires a named human review. A license scanner is not a
  patent or binary-redistribution approval;
- each candidate's `record_sha256` covers canonical JSON for the complete candidate
  except the hash field itself.

`security_contract` describes mandatory end-state behavior. Its booleans are not
claims that security work has already passed: completion lives only in the matching
`qualification_gates` status and content-addressed evidence. For example,
`requires_production_entrypoint_fuzzing: true` with a pending
`malformed_input_security` gate means production-entry-point fuzzing is required but
has not yet been evidenced.

The JSON Schema is useful for editors and generic tooling. The standard-library
Python validator is authoritative for duplicate-key rejection, semantic cross-field
rules, record hashes, safe evidence paths, and evidence bytes. For a `passed` status,
evidence kinds are an exact semantic contract rather than interchangeable labels:

- code-license and binary-redistribution reviews use `license-review`, patent uses
  `patent-review`, and notices uses `notices`;
- source reproducibility uses `source-build-report`; decoder, orientation, color, and
  alpha parity use `parity-report`; encode round-trip and determinism use
  `roundtrip-report`;
- malformed-input security requires `security-report`, `fuzz-corpus-index`, and
  `cve-review` together; package smokes use `package-smoke-report`; and the combined
  SBOM/notices gate requires both `sbom` and `notices`;
- each passed target's build, native inventory, package smoke, and SBOM fields use
  `source-build-report`, `native-inventory`, `package-smoke-report`, and `sbom`,
  respectively.

Unrelated kinds cannot substitute for or be mixed into these passed-status evidence
lists. Pending, blocked, and failed work can retain diagnostic bindings. A complete
kind matrix is still only structurally placed content-addressed evidence: it cannot
set `promotion_state` to `promotion-ready` while the top-level interlock is locked.

The exact registry-v1 unlock blockers are recorded in
`promotion_interlock.required_payload_bridges`:

- `candidate-run-attestation-registry-bridge` must invoke the strict run/result
  validators and cross-bind eligible candidate runs, raw registry/candidate/fixture
  identities, producer/toolchain/runtime identities, cases, and output artifacts to
  the exact gates they satisfy;
- `fuzz-security-payload-registry-bridge` must schema-validate sanitizer identities,
  the production entry point, bounded duration, corpus and retained regression
  hashes, outcomes, and CVE review against the exact candidate/runtime;
- `human-legal-review-payload-registry-bridge` must schema-validate a named human's
  component/archive-specific code-license, redistribution, patent, and notices
  dispositions rather than trusting a generic JSON file with the right kind;
- `target-package-payload-registry-bridge` must schema-validate and aggregate the
  source-build, native inventory, installed offline package smoke, SBOM, and notices
  payloads for each exact release target.

Unlocking promotion requires a reviewed schema/validator revision that implements
all four bridges and replaces the immutable v1 interlock contract. Flipping a JSON
boolean or writing dummy files with valid hashes can never unlock it.

Run it from the repository root:

```bash
python3 tools/codec-qualification/validate_registry.py \
  codecs/candidates.json
python3 tools/codec-qualification/validate_fixture_manifest.py \
  codecs/fixtures/v1/manifest.json
python3 -m json.tool codecs/qualification/v1/run-descriptor.schema.json >/dev/null
python3 -m json.tool codecs/qualification/v1/result-attestation.schema.json >/dev/null
python3 -m json.tool codecs/fixtures/v2/manifest.schema.json >/dev/null
for schema in codecs/qualification/v2/*.schema.json; do
  python3 -m json.tool "$schema" >/dev/null
done
python3 -m unittest discover -s tools/codec-qualification -p 'test_*.py'
```

The validator verifies evidence relative to the registry directory by default. Use
`--evidence-root` only for an immutable external qualification bundle. It does not
offer a structure-only success mode: missing, changed, symlinked, oversized, or
non-regular evidence fails closed.

Current qualification procedure:

1. Add a bounded candidate contract and all evidence reports to an immutable bundle.
2. Compute the candidate hash with `record_sha256()` from `validate_registry.py`.
3. Run the validator against that exact bundle on every evidence-producing target.
4. Keep the candidate below `promotion-ready`; registry v1 rejects that state even if
   every status and evidence-kind slot says passed.
5. Implement and review the four payload bridges above in a versioned registry and
   authoritative validator change, then rerun the complete immutable evidence set.
6. Only after that interlock is deliberately replaced may a separately reviewed
   production-codec patch consider schema/UI support, packaging, notices, and a
   release-manifest decision. Never read this registry at runtime.

## Offline Linux AVIF source build diagnostic

`build_avif_linux.py` is a qualification-only Linux x64 source builder for the exact
libavif 1.4.2, dav1d 1.5.3, and libaom 3.14.1 archives in the candidate registry. It
accepts only explicit absolute canonical archive paths and a repository-external
empty output root. It verifies every archive hash and size before safe extraction,
then copies each source through a no-follow regular-file descriptor into an fsynced
read-only snapshot under that external root. Every extraction re-verifies and reads
the snapshot into immutable memory first, so replacing an original after preflight
cannot change either clean build. The driver requires exact versions and executable
hashes/sizes for the observed diagnostic tools. Source-build report v4 also binds
the exact driver, registry validator, shared verified-file reader, wrapper CMake,
and wrapper probe source identities. It also copies the linked combined-stack probe
into each clean run's artifact tree, re-verifies that exact copy, executes it, and
inspects its dynamic dependencies before recording it. Artifact identities are
derived from copied destination bytes, and all four symbol inventories inspect those
same copies. The driver clears the ambient
environment both before and inside Bubblewrap, then runs every build, probe, and
inventory command in a separate network namespace. Meson is fixed to
`wrap_mode=nodownload`; CMake
FetchContent is fully disconnected; host codec discovery is isolated or disabled.
Live stdout/stderr capture is bounded at 8 MiB per stream and 16 MiB in aggregate
across both clean runs. An overflow or timeout kills and reaps the isolated process
group; no successful report is emitted after a bounded-command failure.

The driver performs two fresh source extractions and builds both contracts in each:

- a 447,034-byte decoder-backend-only libavif diagnostic plus dav1d. This archive
  and its source-build report are not the exact combined candidate runtime, and the
  report field correctly records no artifact-identity parity bridge. Separately,
  the dual-profile `avif-libavif` probe now supplies a host-local behavioral bridge
  by running the same decode cases through decoder-only and combined profiles;
- the 468,228-byte combined candidate libavif with exact dav1d decode and libaom
  encode archives. Its runtime and symbol inventory must select only those backends;
- a 7,904,344-byte mode-`0500` combined-stack ELF probe. It must print the exact
  selected backend versions and perform the fixed-memory
  `fixed-in-memory-rgba8-2x2-aom-encode-dav1d-decode-v1` round trip: direct AOM
  encode and dav1d decode through the combined libavif public API, decoded 2×2
  8-bit YUV444 plus alpha, and four exact alpha samples.

All four recorded static archive identities and the recorded executable identity
must match in both clean builds before the tool emits a successful content-addressed
source-build report and native inventory. The current v4 report is 15,940 bytes with
SHA-256 `8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95`;
its 58,183-byte native inventory has SHA-256
`7904ea606890347de816625ec186a9d135bfe52486739d98792ec02e3f51253e`.
Both probe copies have SHA-256
`c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114`.
A standalone consumer accepted the final bundle's 34 commands, 10 artifacts, three
source snapshots, and 68 logs totaling 604,972 bytes. It rejects the earlier
pre-log-cap v4 report on producer identity and v3 on schema identity. The tiny
same-stack round trip corrects the prior session-allocation-only overclaim; it is
not independent-decoder, color-parity, external-corpus, production-entry-point, or
installed-package evidence.
A mismatch exits nonzero and emits a content-addressed failure report; neither
report is promotion evidence or a substitute for the other target builds. The
source archives, extracted trees, native artifacts, logs, and reports remain in the
explicit external output root and must not be copied into this repository.

The native outputs are path-normalized deterministic, not path-independent. NASM
embeds source paths in selected objects, so Bubblewrap mounts each fresh host tree at
the recorded virtual `/tmp/bg-avif-source-id.k9Dxsy` path. A deliberate unmapped-path
run failed closed: dav1d changed from 2,036,884 bytes/`8411d093…` to 2,036,916
bytes/`687a199c…`; `cdef_avx512.obj` and `looprestoration_avx2.obj` each grew by 16
bytes. Eleven libaom assembly objects also grew by 16 bytes each. The external failure
report is 475,365 bytes/SHA-256 `a4899cfa…`; a successful report records these facts
and explicitly sets `path_independent_reproducibility` to false.

The report also separates the registry's cross-target required options and hashes
from the complete ordered effective Linux x64 option lists and hashes. Run descriptor
v1 binds both sides and derives coverage. It deliberately does not require those
Linux-only deltas from Windows or macOS runs. Promotion remains blocked until the
source-build payload bridge validates the report semantics and equivalent native
evidence exists for every target. Tool executable hashes still do not close compiler
subprograms, system headers/libraries, Meson's Python modules, libc, or the kernel
into a source bundle, so the transitive host toolchain remains another explicit
release-reproducibility blocker.

The exact Linux x64 additions beyond the candidate-required minimum are:

- dav1d: `--backend=ninja`, `--buildtype=release`, `--libdir=lib`,
  `-Denable_asm=true`, `-Denable_seek_stress=false`, `-Dlogging=true`,
  `-Dtestdata_tests=false`, `-Dfuzzing_engine=none`, `-Dxxhash_muxer=disabled`,
  `-Dtrim_dsp=true`, `-Dmacos_kperf=false`, `-Db_lto=false`, and
  `-Db_ndebug=true`;
- libaom: `-DAOM_TARGET_CPU=x86_64`, `-DCMAKE_BUILD_TYPE=Release`, `-G=Ninja`,
  `-DCONFIG_REALTIME_ONLY=0`, `-DCONFIG_TUNE_BUTTERAUGLI=0`,
  `-DCONFIG_TUNE_VMAF=0`, `-DCONFIG_HIGHWAY=0`, `-DENABLE_NASM=1`, and
  `-DENABLE_WERROR=1`;
- combined libavif: `-DCMAKE_BUILD_TYPE=Release`, `-G=Ninja`,
  `-DCMAKE_DISABLE_FIND_PACKAGE_PkgConfig=ON`, `-DAVIF_FUZZTEST=OFF`,
  `-DAVIF_BUILD_GDK_PIXBUF=OFF`, `-DAVIF_BUILD_MAN_PAGES=OFF`,
  `-DAVIF_ENABLE_COMPLIANCE_WARDEN=OFF`, `-DAVIF_ENABLE_COVERAGE=OFF`,
  `-DAVIF_ENABLE_EXPERIMENTAL_EXTENDED_PIXI=OFF`,
  `-DAVIF_ENABLE_EXPERIMENTAL_MINI=OFF`, `-DAVIF_ENABLE_GOLDEN_TESTS=OFF`, and
  `-DAVIF_ENABLE_WERROR=ON`.

Those lists are intentionally Linux x64 evidence. A Windows or macOS descriptor
must bind its own complete ordered effective options while still covering the same
candidate-required minimum.

Run on the exact diagnostic host with a newly created or empty external directory.
First fetch and verify the three pinned source archives into a cache directory
outside the repository:

```bash
tools/codec-qualification/fetch_avif_source_archives.sh /absolute/cache/bg-avif-sources
```

Then run the offline builder:

```bash
python3 tools/codec-qualification/build_avif_linux.py \
  --libavif-archive /absolute/cache/bg-avif-sources/libavif-1.4.2.tar.gz \
  --dav1d-archive /absolute/cache/bg-avif-sources/dav1d-1.5.3.tar.xz \
  --libaom-archive /absolute/cache/bg-avif-sources/libaom-3.14.1.tar.gz \
  --output-root /absolute/empty/bg-avif-native-build
```

The tool intentionally rejects another compiler, linker, CMake, Meson, Ninja, NASM,
pkg-config, Perl, Python, Bubblewrap, or Binutils version or executable identity. It
proves the existing Linux identities across two fresh, same-host, path-normalized
builds without presenting this research-host toolchain as a final release toolchain.
Windows x64 and both macOS builds still need pinned target-native recipes and their
own two-clean-build evidence.

`validate_source_build.py` is the standalone, read-only consumer for a successful
v4 report. Give it both the content-addressed report and its explicit external
bundle root:

```bash
python3 tools/codec-qualification/validate_source_build.py \
  --bundle-root /absolute/external/bg-avif-native-build \
  /absolute/external/bg-avif-native-build/evidence/source-build-report.<sha256>.json
```

The consumer accepts only duplicate-free canonical JSON with exact bounded keys.
It checks the report filename/self-hash, its content-addressed native inventory,
the current candidate/registry bytes and producer files, source snapshots, two
fresh runs with exactly 17 cleared/network-isolated commands each, every bound log
under a 16 MiB aggregate budget, all eight static archive instances, both exact
mode-`0500` ELF probe instances, defined-symbol/runtime/dependency observations,
cross-run artifact bytes, and the exact non-promotion/path-normalization claims.
Every bundle path is consumed through a descriptor-anchored no-follow directory
tree; changing a parent path after the root descriptor is open cannot redirect a
verified read. A producer or registry edit intentionally makes an older report
stale until the builder emits a newly bound report. This diagnostic consumer is not
the registry's still-pending source-build payload bridge and cannot mark the
candidate promotion-ready.

## Independent `libgav1` source-build diagnostic

`build_libgav1_linux.py` is a separate Linux x64 diagnostic producer for the
structurally disjoint AV1 decoder research candidate. It is not a production
decoder, an AVIF container parser, a package builder, or a registry/promotion
bridge. It accepts only the immutable Android `libgav1` archive documented in
`../../docs/codec-qualification/libgav1-source-build-contract.md`, and refuses an
ambient system installation.

The producer snapshots the archive through a no-follow descriptor, verifies the
exact 408-member flat topology before extraction, and performs two fresh builds in
new Bubblewrap network namespaces mounted at the fixed virtual
`/tmp/bg-avif-libgav1-source` path. Its sandbox has only `HOME`, `LANG`, `LC_ALL`,
`PATH`, `SOURCE_DATE_EPOCH`, and `TZ`. Every C++ command must carry the one-thread,
no-logging, 8-bit, standard-mutex definitions; CMake unused-variable notices or any
other warning reject the run. A successful report retains external copies of the
static archive and the seven public C headers, their SHA-256/size identities, a
defined-symbol inventory, bounded command logs, exact tool identities, and the
two-run byte comparison. It intentionally records no native wrapper, AVIF decode,
parity, release, or promotion result.

Run it with a verified external archive and a new or empty external destination:

```bash
python3 tools/codec-qualification/build_libgav1_linux.py \
  --libgav1-archive /absolute/cache/libgav1-7242c562cb83b18de96bd9a5df94bb1bff4fb329.tar.gz \
  --output-root /absolute/empty/bg-avif-libgav1-build
```

The first report under the current producer identity is ephemeral external evidence
at `/tmp/bg-avif-libgav1-source-build.qTmgLv/evidence/` with SHA-256
`992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12`. Rebuild it
after any producer, archive, tool, or recipe change; do not copy its archives,
headers, logs, or report into this repository.

## Exhaustive candidate/independent AVIF colour diagnostic

`run_avif_colour_parity.py` is a distinct, Linux-only, qualification-only record
producer. It does not parse AVIF, write fixtures, read a corpus, execute a v2
descriptor, or change a registry field. It accepts only an external,
content-addressed `bgd-avif-colour-parity-runner-build-linux-x64-v1` root; a caller
cannot select an arbitrary executable. Before and after running, it validates the
canonical report against the current producer/source closure, rehashes both clean
mode-`0500` harness artifacts, and binds the relative clean-1 artifact it will use.
It freshly inventories `readelf --dynamic`, `nm -D --undefined-only`, and bounded
full `nm --defined-only` output; it rejects RPATH/RUNPATH, dynamic codec
dependencies, and missing static candidate symbols. It then executes once through
Bubblewrap with a fresh empty environment, network namespace, `no_new_privs`, a
1 GiB address-space limit, and bounded output.

The harness has no input file or caller-controlled dimensions. It enumerates all
16,777,216 8-bit full-range YUV444 tuples in fixed Y/U/V order, feeds the
candidate's feature-gated fixed 4096×4096 direct-libavif RGB path, and compares the
packed RGB output with the separate `libgav1` probe's project-written fixed-point
BT.601 mapping. Canonical output must bind the frozen independent stream SHA-256,
the full count, a maximum channel delta no greater than one, first maximal sample,
and balanced rounding-tie records. The current external runner-build record is
`/tmp/bg-avif-colour-parity-runner-build-bound.mJpZLh/evidence/avif-colour-parity-runner-build-report.fec9d62d982e59b05638ee909e089baee7b2baab12d81610984ab137c1b2423e.json`
(54,684 bytes), which binds the shared bounded-command helper and both matching
clean harnesses. The current exhaustive record is
`/tmp/bg-avif-colour-parity-record-bound.STpUin/evidence/avif-colour-parity-run.a52059eea5a05b70a842962de7824e4f718a309b107b31603dbb74b5bce1378a.json`:
candidate RGB SHA-256
`cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, independent
RGB SHA-256
`0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`, and maximum
delta one. The detailed contract and command are in
[`avif-colour-parity-contract.md`](../../docs/codec-qualification/avif-colour-parity-contract.md).

This is a same-host conversion observation only. It provides no independent AVIF
container/decode, arbitrary-asset colour management, transform, alpha, fixture,
receipt, legal, package, or promotion evidence.

## AVIF source legal-file inventory diagnostic

`inventory_source_legal.py` inventories a narrow, filename-selected set of raw
legal and attribution inputs from those same exact three source archives. It is an
offline diagnostic exporter, not a license scanner, legal opinion, SBOM, packaged
notice set, human approval, payload-bridge implementation, or promotion result.
It selects `LICENSE`, `COPYING`, `COPYRIGHT`, `PATENT(S)`, `NOTICE`, `AUTHORS`, and
`CONTRIBUTORS` basenames (including dot or hyphen suffixes), plus libaom's exact
`README.libaom` third-party provenance files. It deliberately does not scan source
headers or decide whether an inventoried file applies to the eventual binary.

The tool no-follow verifies the immutable archive hashes and sizes from the
validated candidate registry, requires each input and a new output root to be an
absolute canonical path outside the repository, and streams tar members without
extracting them. It rejects traversal, noncanonical or non-NFC paths, duplicates,
links, sparse or other unsupported member types, wrong source roots, missing
required top-level legal files, and bounded member/count/expanded-size violations.
Selected raw files are stored only in the external output root under SHA-256 names.
The content-addressed JSON binds the raw registry and candidate record, complete
source-component records, archive/member identities, legal-gate status snapshot,
and exact source hashes for the driver, registry validator, and verified-file
reader. Its negative claim fields must remain false for approval, promotion,
notices completeness, and SBOM status.

The Linux source-build report and native inventory remain separate,
independently content-addressed diagnostics. This source-file inventory does not
cross-bind them because doing so would incorrectly imply that its filename-selected
files are the complete legal inputs for those built artifacts.

Run it with a new external output path:

```bash
python3 tools/codec-qualification/inventory_source_legal.py \
  --libavif-archive /absolute/cache/libavif-1.4.2.tar.gz \
  --dav1d-archive /absolute/cache/dav1d-1.5.3.tar.xz \
  --libaom-archive /absolute/cache/libaom-3.14.1.tar.gz \
  --output-root /absolute/new/bg-avif-source-legal
```

The resulting inventory can prepare material for a later named human review. It
cannot be attached directly as registry legal evidence under v1 because the
`human-legal-review-payload-registry-bridge` is still unimplemented.
