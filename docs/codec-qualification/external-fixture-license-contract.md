# External fixture license contract

Status: contract only. No checked-in external fixture license evidence exists, and
no fixture manifest entry may claim human approval until a named human reviews the
externally cached media and tool licenses.

## Purpose

Qualification v2 requires every independent generator to carry externally cached,
named-human-approved license evidence before a truthful accepted encode fixture can
be written. This contract defines the static evidence document that a future human
review must satisfy. It does not approve any fixture by itself.

## Required evidence shape

Evidence uses `bgd-external-fixture-license-evidence-v1` with:

- `qualification_only=true`
- `human_license_approval=false` until a named human review explicitly approves it
- `redistribution_approval=false` until redistribution is separately approved
- `fixture_manifest_entry_approval=false` until a fixture manifest entry is separately approved
- a bound `license` object with SPDX expression, reviewer name/date, external license
  document hash/size, and `generated_media.approval_required=true`

The validator `tools/codec-qualification/validate_external_fixture_license.py` fails
closed when any approval boolean is true.

## Blocker

Until named-human-approved external evidence exists:

- do not check in fixture manifest v2 cases that bind external media
- do not fabricate approval or substitute synthetic license evidence as promotion proof
- retain AVIF as diagnostic-only qualification work
