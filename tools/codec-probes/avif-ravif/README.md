# Direct-ravif AVIF encode probe

This is a qualification-only package. It is intentionally excluded from the root
Cargo workspace and is not linked into BG Destroyer 9000, exposed through IPC, or
included in release packages.

**Status: rejected on 2026-08-09 under the exact-alpha contract.** The package is
retained as reproducible rejection evidence pending a relevant upstream change; it
is not the current production encoder candidate.

The probe freezes the evaluated encoder contract:

- `ravif` 0.13.0 with default features disabled, so neither its assembly nor its
  own threading feature is enabled;
- 8-bit, full-resolution 4:4:4 YCbCr with the encoder's sRGB/BT.709 AV1 color
  description; `avif-serialize` omits the redundant container `colr` box when its
  default BT.709/sRGB/BT.601/full-range values match;
- unassociated dirty alpha, alpha quality 100, color quality 80, speed 10, and a
  private one-thread Rayon pool around the complete encode;
- a deterministic 37×29 RGBA fixture generated in memory, including opaque, soft,
  and fully transparent pixels with nonzero hidden RGB.

Quality 100 is not called lossless. The color channel remains deliberately lossy.
The optional reference test asks only whether alpha quality 100 survives an exact
round trip through the pinned libavif 1.4.2 command-line decoder.

`default-features = false` does **not** make the dependency graph Rayon-free.
`rav1e` 0.8.1 depends on `av-scenechange` 0.14.1, which unconditionally depends on
real `rayon`; this is separate from `rav1e`'s feature-controlled `maybe-rayon`
adapter. The probe therefore pins Rayon 1.12.0 directly and executes the entire
ravif call inside a private one-thread pool. This bounds nested `rayon::scope` and
parallel-iterator work without initializing or changing the process-global pool.
There is no `nasm-rs` package in this lockfile, and the supported-host feature tree
does not enable rav1e's `asm` feature. A `cc` package is retained only by rav1e's
target-specific WASM/libFuzzer dependency; it is not active in the supported
desktop target graph and is not evidence of assembly being enabled.

Run the pure-Rust encode and container-contract tests with:

```bash
cargo test --manifest-path tools/codec-probes/avif-ravif/Cargo.toml --locked
```

No external decoder is discovered or invoked by default. To opt into the reference
alpha test, provide the explicit path to a libavif 1.4.2 `avifdec` executable:

```bash
BG_DESTROYER_AVIFDEC=/absolute/path/to/avifdec \
  cargo test --manifest-path tools/codec-probes/avif-ravif/Cargo.toml \
  --locked -- --nocapture
```

The opt-in test checks `avifdec --version`, decodes with one job and explicit tiny
resource limits, verifies the PNG dimensions, and compares every decoded alpha byte
with the generated source. It does not qualify libavif packaging, color parity,
orientation, malformed-input handling, fuzzing, or any production adapter.

## Current diagnostic result

On Linux x64 with Rust 1.97.1, the generated straight-RGBA bytes have SHA-256
`8c87efa7f717f982b3ad18ba6b768aa6b3ce2b59be1397e399f3526af6b04588`; debug
and release builds both produced AVIF SHA-256
`81ed18da9a9892c5ed78413f6c2e127d6f50e1c6fca9850f222700168dd8ec1d`.

The exact-alpha gate currently **fails** with the locally installed libavif 1.4.2
tool backed by dav1d 1.5.4: 148 of 1,073 alpha samples changed, all by one byte.
This is useful rejection evidence, not a tolerance to adopt silently. The opt-in
test intentionally remains exact and fails until a revised encoder contract proves
exact soft alpha or the product explicitly approves a separately documented lossy
alpha contract.
