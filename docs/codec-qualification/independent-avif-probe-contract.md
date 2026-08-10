# Independent `libgav1` AVIF probe contract

Status: partial Linux-x64 diagnostic implementation. The extractor, opt-in public
`libgav1` callback wrapper, fixed-point join, and descriptor-only process handoff
exist; no populated descriptor fixture, frozen-matrix evidence, or receipt exists.
This narrows the future independent decoder to the reviewed candidate encoder's
output, not arbitrary AVIF. It does not make AVIF a supported desktop format.

## Scope

The v2 lane needs an independently decoded result after an accepted candidate
**encode** case. It does not need the independent probe to accept every AVIF that
the candidate decoder may accept. The probe therefore accepts only an exact,
evidence-backed sub-profile emitted by the frozen direct libavif/libaom encoder:

- one still image with a primary colour item and one alpha auxiliary item;
- 8-bit, full-range, YUV 4:4:4 colour and 8-bit, full-range monochrome alpha;
- straight, unassociated alpha, including nonzero RGB under alpha zero;
- CICP `colour_primaries=1`, `transfer_characteristics=13`, and
  `matrix_coefficients=6` (BT.709 primaries, sRGB transfer, BT.601 matrix);
- stripped metadata, no ICC profile, no gain map, no pixel aspect ratio, clean
  aperture, rotation, mirror, grid, sequence, or sample transform.

The direct encoder sets this profile in
`tools/codec-probes/avif-libavif-aom/native/avif_encode_shim.c`; that source is
candidate code and **must not** be copied, imported, linked, or otherwise reused by
the independent parser or converter. Its only role here is to state the profile a
future emitted-container test must verify. If the candidate output does not satisfy
this profile, the independent stage fails. Widening the profile requires a new
reviewed contract and test corpus, not a compatibility patch.

## Independent implementation boundary

The pure Rust extractor now lives in the separate qualification-only
`tools/codec-probes/avif-libgav1` workspace, apart from the `avif-libavif`,
`avif-libavif-aom`, worker, and supervisor workspaces. It may eventually link only
the static `libgav1.a` built by
`libgav1-source-build-contract.md`, libc, libm, libgcc, and the C++ runtime. It
must not depend on their Rust crates, source modules, C shims, header snapshots,
or image/container libraries. It may share the path-free worker *wire framing*
only through an independently reviewed byte-level contract; it must not share any
container, decoded-plane, transform, colour, or alpha function.

The implementation has three independently testable stages:

1. A narrow ISO-BMFF/AVIF item extractor returns read-only ranges into the exact
   checked input container; it does not return pixels or invoke a decoder.
2. One `libgav1` decoder instance at a time decodes the primary AV1 sample and
   then the alpha AV1 sample through its public C API and caller-owned buffers.
3. A project-written fixed-point converter copies decoded primary samples to RGB,
   writes decoded alpha samples to A, and records raw-plane identities before the
   buffer is released.

The default crate implements stage 1. Its four pure adversarial tests exercise a
valid synthetic profile plus top-level, extent, CICP, and association drift. A
one-way **candidate test-only** dev dependency feeds direct encoder output to that
extractor at the frozen quality/dimension matrix; the extractor itself has no
candidate crate/dependency. The default build therefore has no native codec.

The separate default-off `native-probe` feature now implements stages 2 and 3 in
memory. It binds only the sealed external libgav1 report/archive/header/tool inputs,
decodes primary and alpha sequentially through caller-owned public-C-API buffers,
reserves output before primary decode, converts primary with the specified integer
formula, fills alpha without changing RGB, and returns container/sample/displayed-
plane/final-RGBA hashes. A retained external 37×29 candidate smoke at qualities
1/80/100 reached that join and established alpha CICP 2/2/2. The separately
implemented framed handoff accepts only a successful candidate encode response,
cross-binds that complete response and its container/sample/plane/RGBA identities,
and is invoked only by the descriptor-anchored Linux parent. This code has no file
path API and no candidate implementation dependency. No real v2 descriptor has
yet bound it, so it does not prove the complete frozen matrix or colour parity, and
cannot claim structural review or promotion evidence.

No stage may invoke libavif, libheif, dav1d, libaom, an OS codec, libyuv, a colour
management library, or a generic image decoder. A build/dependency inspection must
prove those absences on the final executable.

## Container acceptance and extraction

The parser reads a bounded in-memory byte slice after its SHA-256/size was bound by
the v2 descriptor runner. It must use checked `usize`/`u64` arithmetic for every
box offset, size, count, and extent. It accepts an exact top-level structure only
after emitted-container fixtures demonstrate that it is sufficient: `ftyp` at byte
zero, exactly one `meta`, exactly one `mdat`, and no unrecognised top-level box.
It must reject a size-zero box, a box that crosses its parent/container, 64-bit size
overflow, duplicate essential box, a `meta` box without the expected full-box
version, and any unknown essential item/property/reference.

Before native decode, it must independently cross-bind all of the following:

- `ftyp` brands, pictorial handler, primary item, and exactly the two permitted
  item types/identifiers;
- item-location construction method, base offset, extent count, extent offset and
  length, with each sample restricted to one nonempty extent wholly inside `mdat`;
- primary/alpha item identities, dimensions, `pixi`, `av1C`, CICP `nclx`, alpha
  auxiliary URN, property association uniqueness, and absence of `prem`;
- AV1C and decoded AV1 sequence facts (profile, bit depth, monochrome,
  subsampling, full-range flag, CICP) against the container properties;
- absence of transform/metadata/gain-map/grid/sequence structures.

Single-extent samples are an intentional resource boundary: the parser hands a
slice of the checked input directly to `Libgav1DecoderEnqueueFrame` and never
concatenates attacker-selected extents. A container with multiple extents is a
typed independent-stage failure even if the candidate decoder can read it. The
candidate-side emitted-container regression verifies the exact top-level, two-item,
single-extent-`mdat` layout at qualities 1, 50, and 100; dimensions 1×1, 2×3, and
37×29; and transparent, partial, and opaque alpha. It establishes this frozen
candidate output sub-profile only. It is not independent decode, arbitrary AVIF
compatibility, or a promotion claim.

## Resource and lifecycle contract

These maxima match or are stricter than the current candidate encode limits:

| resource | maximum | enforcement point |
| --- | ---: | --- |
| container bytes | 67,108,864 | before parsing or decoder creation |
| width or height | 16,384 | `ispe`, AV1C/sequence facts, and callback |
| pixels | 64,000,000 | checked multiplication in all three stages |
| primary frame buffers | 268,435,456 bytes aggregate | size-change/get-frame callback |
| alpha frame buffers | 100,663,296 bytes aggregate | size-change/get-frame callback |
| output straight RGBA | 256,000,000 bytes | fallible reserve before conversion |
| item/property/reference/extent count | 32 each | parser before allocation |
| workers | 1 | compile definition and decoder settings |

The descriptor's address-space limit remains an outer hard limit. The independent
worker must reject a request whose declared limit cannot accommodate its fixed
working-set contract; it must not silently relax a parser, callback, or output
limit because the process limit is larger. It decodes primary and alpha sequentially
so it never retains both native frame sets. It reserves the final RGBA vector before
the primary native frame is converted, releases/signals EOS before allocating the
alpha frame set, and fills alpha in-place. Every callback validates bit depth,
format, dimensions, borders, stride alignment, computed frame-buffer sizes, and
aggregate live allocation *before* allocation. A null/overflow/allocation/native
status error is failure, not a partial pixel result.

`Libgav1DecoderSettings.threads` is exactly one; `frame_parallel`,
`output_all_layers`, and `parse_only` are zero. A successful primary or alpha decode
must produce exactly one display frame; a second frame, sequence change, missing
plane, unexpected stride, unconsumed queued output, or error from `SignalEOS` fails
the stage. Input samples stay alive through their corresponding dequeue/EOS boundary
as required by the C API.

## Deterministic colour and alpha conversion

For the accepted full-range 8-bit BT.601-matrix profile, conversion is a
project-owned integer calculation. Let `y`, `u`, and `v` be the decoded primary
plane bytes (with 4:4:4 coordinates), `cb = u - 128`, and `cr = v - 128`. For each
channel, clamp its rational value to `[0, 255]` and round half upward:

```text
R = round_clamped((1000*y + 1402*cr) / 1000)
G = round_clamped((587000*y - 202008*cb - 419198*cr) / 587000)
B = round_clamped((1000*y + 1772*cb) / 1000)
A = decoded monochrome alpha byte
```

`round_clamped(n/d)` is zero for `n <= 0`, 255 for `n >= 255*d`, otherwise
`floor((2*n + d) / (2*d))`; all operands use checked signed 64-bit arithmetic.
The coefficients are the BT.601 `Kr=0.299`, `Kb=0.114` full-range inverse matrix
expressed as rationals. No floating-point instruction, ICC conversion, premultiply,
or alpha-dependent RGB edit is permitted. The 8-bit sRGB transfer is signalling in
this narrowly encoded profile; no additional transfer transform is applied.

Before calling this a parity contract, an exhaustive 256³ Y/U/V mapping test must
compare this independent integer converter with the frozen candidate's direct
conversion only as a diagnostic reference. The test must freeze the maximum channel
difference and every observed tie behavior. Any disagreement greater than one or a
change in the frozen bound is a blocker, not a reason to substitute candidate code.
Fixture tests must additionally prove exact alpha, dimensions, transparent-pixel
RGB retention, primary/alpha plane hashes, and deterministic output across fresh
processes.

The independent side is now separately frozen over all 16,777,216 tuples by the
native-only `fixed_point_bt601_full_domain_mapping_is_frozen` test. Ordered
`(Y,U,V)` iteration and packed RGB output hash to
`0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`.
That only guards accidental drift in the independently written formula. The separate
test-only candidate bridge and `avif-colour-parity` harness have now compared every
tuple with direct libavif's fixed full-range CICP 1/13/6 RGB path. The rebuilt,
two-clean harness produced external run record
`a52059eea5a05b70a842962de7824e4f718a309b107b31603dbb74b5bce1378a`, bound to
runner-build record `fec9d62d982e59b05638ee909e089baee7b2baab12d81610984ab137c1b2423e`.
The run consumer rejects caller-selected harness paths, rehashes both record-bound
clean artifacts, and observed the candidate stream SHA-256
`cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, maximum
per-channel delta one, first maximum `(20,78,178,G,1,2)`, and tie records
`R [0,0,0,0]`, `G [474,25,449,0]`, `B [17408,0,17408,0]` for
`[total,candidate-minus-one,exact,candidate-plus-one]`. The harness and its
content-addressed runner are described in
[`avif-colour-parity-contract.md`](avif-colour-parity-contract.md). This is still
not arbitrary-asset colour-management parity, independent AVIF decode evidence,
or a promotion claim.

## Evidence and failure semantics

The eventual descriptor-bound run records the exact container identity, separate
primary/alpha sample-range hashes, extractor/probe/recipe/libgav1 identities,
validated resource options, CICP/sequence facts, raw Y/U/V/alpha plane hashes,
final RGBA and alpha hashes, and a typed failure stage. It must never create a v2
receipt merely because libgav1 decoded bytes. The receipt validator still needs
explicit fields for the raw sample/plane cross-binding before a human can treat the
result as independent-decode evidence.

Malformed or unsupported containers, extractor mismatch, native failure, resource
limit, colour mismatch, duplicate display frame, timeout, signal, or supervisor
failure all remain failures. Only a final descriptor-bound receipt with every
cross-binding and separately reviewed structural relation can be diagnostic
independent-decode evidence; none is promotion-eligible under the current v2
contract.
