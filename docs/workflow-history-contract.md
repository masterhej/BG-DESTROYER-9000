# Local workflow history contract

Workflow history is a local, optional recovery aid. It is not an account,
cloud sync, analytics, or a second processing implementation. The default is
off. Until the user enables **Keep workflow history**, BG Destroyer does not
retain input paths, output paths, queue contents, or completed-run records.

## Storage and migration

The opt-in lives in strict `preferences-v2.json` in Tauri's platform app-config
directory. An existing strict `preferences-v1.json` is accepted only when no
v2 file exists, is migrated in memory with history disabled, and is written as
v2 by the ordinary atomic preference save. Invalid or unknown fields fail
closed; migration never guesses consent.

Retained runs live separately in strict `workflow-history-v1.json` in the same
directory. The document contains JSON metadata only—never source pixels,
output pixels, thumbnails, previews, model bytes, or image metadata copied from
the file. It is written through a sibling temporary file, flushed, synced, and
atomically persisted. A malformed, oversized, or unsupported history document
is reported rather than overwritten.

Disabling the opt-in pauses future recording. It does not disguise deletion:
existing records remain visible until the user deletes them, clears all
history, or retention removes them. A run records only after its batch reaches
terminal per-file states. A history-write failure cannot relabel or delete
successfully written image outputs; the UI reports the history warning
separately.

## Retention and bounds

Whole runs expire 30 days after their recorded finish time. The newest 100 runs
are retained, subject to a second aggregate ceiling of 20,000 per-file results
and a 16 MiB JSON document limit. Loading and appending prune expired and oldest
whole runs. The implementation never truncates one run into a misleading
partial record.

The drawer exposes the active retention period, run limit, and current encoded
ledger size. Per-run storage facts have deliberately narrow meanings:

- `generatedStorageBytes` is the sum of completed output-file byte sizes. It is
  new storage occupied because BG Destroyer keeps the inputs.
- `outputSizeDelta` compares completed output bytes with their corresponding
  input bytes. “Smaller” does not mean disk space was freed.
- Failed, skipped, and cancelled files have no invented output bytes or elapsed
  processing time.

## Retained run identity

Each run stores the exact validated `ImagePipeline`, terminal result for every
requested file, input/output paths, available input byte sizes, persisted
output dimensions/format/bytes, elapsed time for completed files, bounded error
text for failures, and batch totals derived again from those file results.

The engine snapshot is also explicit. Conversion-only and Graphics & Text runs
record their reviewed built-in identity. An AI run additionally records the
model ID, display name, manifest version, runtime artifact SHA-256, and exact
artifact byte size. Summary totals and engine facts are revalidated whenever
the strict document is loaded.

A custom saved-background path and explicit output-directory path are part of
the exact pipeline and therefore enter this ledger only after history opt-in.
They remain excluded from path-free preferences and presets.

## Delete, clear, and export

Deleting one run and clearing all runs require a visible second confirmation.
Deleting the final run removes the live history file. Clearing removes the
entire live file; there is no hidden tombstone or cloud copy. These actions do
not delete source images or generated outputs.

Export is an explicit native save-dialog action. It writes the strict pruned
history document to an absolute user-selected JSON filename and includes the
retained local paths. Export never overwrites the live store and does not start
a network request.

## Exact re-run preflight

Re-run is an entry point into the same schema-v2 Rust planner and executor, not
a duplicated history processor. Before queueing any file, Rust revalidates the
whole saved run:

1. The saved pipeline still passes current capability validation.
2. Every original input exists, is a regular supported image, and can be
   represented as a current `ImageCandidate`.
3. A custom background still exists and is supported.
4. An explicit output directory still exists.
5. An AI engine still exists in the release catalog and its current version,
   SHA-256, and byte size exactly match the retained engine snapshot.
6. The required AI artifact is present and checksum-valid in the local model
   store.

Any blocker prevents the entire repeat from starting; BG Destroyer does not
silently run a partial subset, substitute another engine, change the strength,
or download a model. The user must explicitly restore/download the requirement
and try again. A ready repeat receives fresh request IDs but reuses the exact
saved pipeline and all original inputs through normal batch planning, collision
handling, output leases, cancellation, and atomic persistence.

## Verification ownership

Rust tests cover strict round-trip validation, truthful byte summaries,
retention pruning, duplicate/tampered/in-progress rejection, atomic export,
per-run deletion, and complete clearing. Desktop component tests lock history
off by default, explicit opt-in at batch submission, exact pipeline replay, and
whole-run blocking when preflight reports a missing dependency.
