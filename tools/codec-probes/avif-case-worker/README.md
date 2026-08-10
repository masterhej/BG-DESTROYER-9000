# AVIF single-case qualification worker

This qualification-only package defines a bounded, path-free binary protocol for
one future AVIF candidate decode or encode. It is deliberately outside the
production Cargo workspace.

**Current status: feature-gated Linux x64 candidate worker.** Its default build is
still the pure protocol library. The `native-worker` feature builds
`bg-avif-case-worker` only when its own sentinel, both native-probe sentinels, the
combined candidate profile, and the exact Linux host/target pair are present. The
worker can execute one framed AVIF decode, encode, or runtime-description request;
it cannot create codec qualification evidence. The desktop, picker, IPC schema,
release dependency graph, and supported formats are unchanged.

## Trust boundary

The separately reviewed `../avif-case-supervisor` now owns one fresh worker process,
stdin closure, timeout/address-space/empty-environment/network policy, and response
validation for one Linux diagnostic invocation. A later corpus runner must still
bind every fixture/result identity and atomically retain evidence. The worker itself
does none of that supervisor or evidence work. In particular, a payload SHA-256 in a
response is transport integrity, not a v2 attestation or fixture binding.

The protocol requires exactly one request followed by EOF and exactly one response
followed by EOF. It accepts no path, URI, environment-selected input, second frame,
or trailing byte. Unsupported encode options still consume the exact declared,
bounded payload into a fixed-size discard buffer and require EOF before returning a
clean candidate rejection. A missing, truncated, oversized, or trailing payload is
a protocol error instead.

All integers are unsigned big-endian unless marked `i32`. Reserved bytes must be
zero. Frame version 1 uses these closed layouts.

### Request

The 24-byte request header is:

| Offset | Bytes | Meaning                                           |
| -----: | ----: | ------------------------------------------------- |
|      0 |     8 | ASCII `BGDCWREQ`                                  |
|      8 |     2 | protocol version `1`                              |
|     10 |     1 | operation: decode `1`, encode `2`, describe `3`   |
|     11 |     1 | flags, fixed `0`                                  |
|     12 |     2 | metadata length: decode/describe `0`, encode `32` |
|     14 |     2 | reserved, fixed `0`                               |
|     16 |     8 | payload length                                    |

Decode carries no metadata and one nonempty AVIF payload of at most 64 MiB. Encode
metadata is width `u32`, height `u32`, color quality `i32`, alpha quality `i32`, bit
depth `i32`, chroma `u8`, range `u8`, alpha mode `u8`, speed `i32`, worker limit
`i32`, and metadata policy `u8`, in that order. Its exact 32-byte offsets are
`0,4,8,12,16,20,21,22,23,27,31`.

The only accepted encode contract is 1–100 color quality, alpha quality 100,
8-bit YUV444 full range, straight unassociated dirty alpha, speed 10, one worker,
and stripped metadata. Dimensions are nonzero, at most 16,384 per side and
64,000,000 pixels; the RGBA8 payload must be exactly `width * height * 4` and at
most 256,000,000 bytes. Every encode frame, including one expected to reject its
options, must carry a nonempty bounded artifact payload. Known but unsupported enum
values are candidate option rejections. Unknown wire enum values are protocol
errors.

Describe carries no metadata or payload. It reports the fixed protocol/target/
qualification limits and exact native versions and hashes. It cannot report a path,
current directory, timestamp, PID, hostname, user, or environment value.

Supervisors stream valid and deliberately unsupported attempts through
`write_encode_attempt_from_reader`; they do not need a parallel private frame
implementation or another full-size fixture copy. The ordinary `write_request` API
accepts only already-validated executable requests.

### Response

The 80-byte response header is:

| Offset | Bytes | Meaning                                                                                      |
| -----: | ----: | -------------------------------------------------------------------------------------------- |
|      0 |     8 | ASCII `BGDCWRES`                                                                             |
|      8 |     2 | protocol version `1`                                                                         |
|     10 |     1 | status: decoded `1`, encoded `2`, rejected `3`, worker error `4`, described `5`              |
|     11 |     1 | stage: none `0`, container probe `1`, decode `2`, encode options `3`, encode `4`, worker `5` |
|     12 |     1 | native progress: not started `0`, started `1`, unknown `2`                                   |
|     13 |     3 | reserved, fixed `0`                                                                          |
|     16 |     4 | final width                                                                                  |
|     20 |     4 | final height                                                                                 |
|     24 |     4 | raw decoded width, otherwise `0`                                                             |
|     28 |     4 | raw decoded height, otherwise `0`                                                            |
|     32 |     4 | encode quality `i32`, otherwise `-1`                                                         |
|     36 |     8 | payload length                                                                               |
|     44 |    32 | payload SHA-256, all zero only for an empty payload                                          |
|     76 |     2 | error-code byte length                                                                       |
|     78 |     2 | message byte length                                                                          |

The header is followed by the lowercase identifier-like error code, UTF-8 message,
and payload. Codes are at most 128 bytes; messages are at most 4,096 bytes and
contain no control characters. Decoded output is bounded straight RGBA8; final
dimensions must equal the bounded raw dimensions or their orientation swap.
Encoded output is nonempty and at most 64 MiB. Rejections, worker errors, and
descriptions carry no media payload. A description uses stage `worker`, native
progress `not started`, no error code, and one bounded deterministic message.

`native progress` means specifically whether the candidate's full pixel decode or
encode call was entered. Container-probe and encode-options rejections are always
`not started`; decode and encode rejections are always `started`. An unprovable
phase is a `worker error` with `unknown`, never a candidate rejection and never a
guessed v2 `full_decode_started` value.

## Local verification

No native archive or opt-in environment is needed for the protocol library:

```bash
CARGO_TARGET_DIR=/tmp/bg-avif-case-protocol-target \
  cargo fmt --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml -- --check
CARGO_TARGET_DIR=/tmp/bg-avif-case-protocol-target \
  cargo clippy --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --offline --locked --all-targets -- -D warnings
CARGO_TARGET_DIR=/tmp/bg-avif-case-protocol-target \
  cargo test --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --offline --locked
```

## Native verification and exact continuation point

Use the complete environment documented in `HANDOFF.md` with the additional exact
`BG_DESTROYER_AVIF_CASE_WORKER=qualification-only` sentinel:

```bash
CARGO_TARGET_DIR=/tmp/bg-avif-case-worker-native-target \
  cargo test --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --features native-worker --offline --locked
```

The native tests cover real bounded encode→decode alpha retention, one-frame EOF
process behavior with empty stderr on success/rejection, typed protocol worker
errors, and path-free runtime description. Native verification additionally checks
no-own-opt-in failure, tampered combined-archive failure, and static
dependency/symbol inventory. The worker remains a candidate case worker—not a
corpus runner, independent decoder, attestation producer, or promotion bridge.

The next boundary is a corpus/result-attestation runner. It must bind every
fixture/result identity and preserve evidence without moving any decode, encode,
transform, or alpha work out of these Rust probe APIs.
