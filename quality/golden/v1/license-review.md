# Golden corpus license review

Status: automated provenance audit complete; human legal sign-off pending for all
39 Wikimedia Commons records.

The automated audit pinned each original URL, byte size, SHA-256, upstream SHA-1,
source page revision (`oldid`), raw-wikitext evidence URL and SHA-256, creator,
license label, attribution, decoded dimensions, RGBA mode, and alpha statistics.
That is tamper evidence, not legal approval.

## Human review checklist

For every `commons-*` license record:

1. Fetch the pinned source page and its `action=raw` form without changing
   `oldid`; verify the recorded evidence hash.
2. Confirm the creator, source chain, license template, license version, and any
   required attribution or share-alike terms cover the exact uploaded revision.
3. Confirm BG Destroyer may redistribute both the original and deterministic
   recompositions. Record jurisdiction concerns for public-domain marks.
4. Check whether the transparent cutout is itself a credited derivative and retain
   all source/retoucher attribution.
5. Review non-copyright concerns separately (personality/privacy, trademark, or
   culturally restricted subject matter). Do not mislabel that review as copyright
   clearance.
6. Change `review_status` to `approved` only with a named reviewer, actual review
   date, and concrete notes. Use `rejected` if evidence is insufficient.
7. Rebuild `commons-catalog.json`, review the normalized diff, update its SHA-256
   in `manifest.json`, and run development plus release validation.

Current pending IDs are the 39 `commons-*` licenses generated from
`commons-audit.json` and `commons-audit-supplement.json`.
`golden_corpus.py validate --mode release` must continue to fail until none of those
records is pending and all release coverage requirements pass.

Published transparency provenance is a separate question from copyright. Human
license approval does not upgrade an estimated or binary alpha matte to automatic
quality-gate ground truth.
