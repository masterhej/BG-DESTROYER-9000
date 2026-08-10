# Exhaustive AVIF colour-parity diagnostic contract

`run_avif_colour_parity.py` records one narrow Linux diagnostic. It compares the
candidate direct-`libavif` YUV-to-RGB route against the separately written
`libgav1` probe's frozen integer BT.601 converter. It is not an AVIF fixture,
decoder result, receipt, package test, release capability, or promotion gate.

## Fixed coverage and comparison

The standalone `avif-colour-parity` binary constructs three packed planes in
lexicographic `Y`, then `U`, then `V` order. Each byte runs from 0 through 255,
so the fixed 4096×4096 image covers all 16,777,216 8-bit full-range YUV444 tuples
exactly once. There are no files, paths, caller dimensions, fixture pixels, or
production APIs in this harness.

The candidate half uses the direct-`libavif` 1.4.2 combined candidate stack with
YUV444, full range, CICP 1/13/6, `avoidLibYUV=true`, RGB8 output, and one thread.
Its test-only C boundary accepts exactly three 16,777,216-byte planes and one
50,331,648-byte RGB buffer. The independent half is the `libgav1` probe's own
fixed-point full-range BT.601 mapping. The harness hashes each packed RGB stream,
checks every channel's absolute delta, and records the first maximal sample plus
rounding-tie behavior.

The accepted diagnostic bound is an absolute channel delta of at most one. This is
only an observed conversion compatibility bound: it does not establish ICC/CICP
policy equivalence for arbitrary AVIF assets, transform behavior, alpha behavior,
or a quality threshold for an eventual decoder.

## Producer boundary

The Python producer accepts an external, content-addressed
`bgd-avif-colour-parity-runner-build-linux-x64-v1` root and a new or empty external
output directory; it does not accept an arbitrary executable path. It rejects
repository overlap, symlinks, oversized/non-executable/set-ID artifacts, a
non-canonical report name, stale current producer/source identities, malformed
records, changed sealed-input rechecks, missing clean builds, or non-identical
clean artifacts. It rehashes both mode-`0500` harnesses, checks their recorded
RPATH/RUNPATH/dynamic-codec and static-symbol assertions, then performs a fresh
`readelf --dynamic` and `nm` inventory of the selected clean-1 artifact before
execution. The record and both artifacts are revalidated after the run.

It then runs that selected binary once in a fresh Bubblewrap network namespace with
an empty environment, `no_new_privs`, a 1 GiB address-space cap, fixed virtual
executable path, bounded 16 KiB stdout and stderr, and a 120-second timeout. The
fresh `readelf` and dynamic-undefined `nm` inventories are each capped at 64 KiB;
the complete defined `nm` inventory is separately capped at 2 MiB because Rust
release symbols exceed the generic diagnostic table budget and static-library
symbols need not remain global exports after linking.

The producer accepts only exactly canonical JSON with the fixed contract,
dimensions, exhaustive tuple count, the frozen independent stream SHA-256
`0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`, a
maximum delta no greater than one, and internally balanced tie records. It
rehashes all bound sources and the complete runner-build binding after execution.
The resulting record carries the runner-build report identity, producer identity,
selected clean run, and relative harness identity—never a caller-selected executable
path. A content-addressed report is fsynced through a private temporary file and
atomically hard-linked into the output root without replacing an existing report.

Run it only after the documented candidate and independent native builds, using
external paths:

```bash
python3 tools/codec-qualification/run_avif_colour_parity.py \
  --runner-build-root /absolute/path/to/bg-avif-colour-parity-runner-build \
  --output-root /absolute/new/bg-avif-colour-parity-record
```

The report binds a locally validated harness-build record rather than proving a
complete transitive toolchain or a four-target package. `readelf`, `nm`, Bubblewrap,
the loader, libc, the Rust/sysroot/linker inputs, and the read-only-visible host
root remain same-host diagnostic assumptions. No report from this producer can set
any fixture, receipt, release, or promotion claim true.
