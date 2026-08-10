#!/usr/bin/env python3
"""Build the hash-pinned Commons-derived golden-corpus catalog.

The source audit is checked in, but media stays in an external cache. This
command verifies every audited original before deriving deterministic,
linear-light composites and writing the normalized catalog to stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from export_tools.compositor import compose_foreground
from export_tools.corpus import (
    MAX_CORPUS_ARTIFACT_BYTES,
    MAX_CORPUS_IMAGE_PIXELS,
    MAX_CORPUS_IMAGE_SIDE,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_AUDIT = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "commons-audit.json"
DEFAULT_AUDIT_SUPPLEMENT = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "commons-audit-supplement.json"
)
DEFAULT_AUDITS = (DEFAULT_AUDIT, DEFAULT_AUDIT_SUPPLEMENT)

CATEGORY_BY_SLUG = {
    "fanny-young": "portrait-hair",
    "thomas-rooke": "portrait-hair",
    "pauline-auzou": "portrait-hair",
    "john-laurens": "portrait-hair",
    "cat-pipi": "fur",
    "cat-kharn-ka": "fur",
    "cat-oriental-shorthair": "fur",
    "flamingo": "fur",
    "billiard-chalk": "products",
    "recorder-single": "products",
    "recorders-multiple": "multiple-objects",
    "climbing-hammer": "products",
    "violin": "thin-structures",
    "black-racer": "multiple-objects",
    "bugulina": "multiple-objects",
    "phoronopsis": "thin-structures",
    "barentsia": "translucent",
    "micrura": "translucent",
    "pseudosagitta": "translucent",
    "symbion": "translucent",
    "basshunter-guitar": "portrait-hair",
    "john-thune": "portrait-hair",
    "eduardo-frei": "portrait-hair",
    "rafiq-hariri": "portrait-hair",
    "irish-setter": "fur",
    "barn-owl-flying": "thin-structures",
    "kiwi-bird": "thin-structures",
    "amd-ryzen-5-2600": "products",
    "apple-emac": "products",
    "blackberry-q10": "products",
    "breda-anti-aircraft-gun": "thin-structures",
    "eurypterus-paleoart": "translucent",
    "hd785-haul-truck": "products",
    "imperial-moth": "translucent",
    "jagerfly": "products",
    "plasticware-isolated": "multiple-objects",
    "sumerian-silver-account": "products",
    "ulysses-spacecraft": "thin-structures",
    "watch-no-background": "products",
}
EXPECTED_CATEGORY_COUNTS = {
    "portrait-hair": 8,
    "fur": 5,
    "products": 10,
    "thin-structures": 6,
    "translucent": 6,
    "multiple-objects": 4,
}

AUDIT_KEYS = {
    "schema_version",
    "audit_id",
    "audit_date",
    "review_status",
    "notes",
    "sources",
}
AUDIT_SOURCE_KEYS = {
    "slug",
    "title",
    "oldid",
    "url",
    "creator",
    "spdx",
    "license_label",
    "license_url",
    "sha1",
    "sha256",
    "size_bytes",
    "width",
    "height",
    "alpha_partial_percent",
    "evidence_sha256",
    "evidence_tier",
}
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
SHA1_PATTERN = re.compile(r"^[0-9a-f]{40}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

ASPECTS = ("square", "portrait", "landscape")
BACKGROUNDS = ("studio-cool", "studio-warm", "outdoor-soft", "textured-neutral")
SCALES = (112, 124, 138, 150)
ALIGNMENTS = ((0.5, 0.5), (0.35, 0.42), (0.65, 0.58), (0.45, 0.62))


class CatalogBuildError(RuntimeError):
    """Raised when checked-in audit data and cached media disagree."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _object_without_duplicate_keys(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise CatalogBuildError(f"duplicate JSON object key: {key!r}")
        value[key] = item
    return value


def _nonempty_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogBuildError(f"{label} must be a non-empty string")
    return value


def _https_url(value: Any, label: str) -> str:
    url = _nonempty_text(value, label)
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise CatalogBuildError(f"{label} must be a credential-free HTTPS URL")
    return url


def _load_audit(path: Path) -> tuple[dict[str, Any], str]:
    try:
        data = path.read_bytes()
        audit = json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogBuildError(f"cannot read audit {path}: {error}") from error
    if not isinstance(audit, dict) or set(audit) != AUDIT_KEYS:
        raise CatalogBuildError(f"audit {path} must contain exactly {sorted(AUDIT_KEYS)}")
    if audit["schema_version"] != 1:
        raise CatalogBuildError(f"audit {path} schema_version must be 1")
    audit_id = _nonempty_text(audit["audit_id"], f"audit {path}.audit_id")
    if not ID_PATTERN.fullmatch(audit_id):
        raise CatalogBuildError(f"audit {path}.audit_id must be a lowercase ID")
    if not isinstance(audit["audit_date"], str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", audit["audit_date"]
    ):
        raise CatalogBuildError(f"audit {path}.audit_date must use YYYY-MM-DD")
    _nonempty_text(audit["review_status"], f"audit {path}.review_status")
    _nonempty_text(audit["notes"], f"audit {path}.notes")
    if not isinstance(audit["sources"], list) or not audit["sources"]:
        raise CatalogBuildError(f"audit {path}.sources must be a non-empty array")
    for index, row in enumerate(audit["sources"]):
        label = f"audit {path}.sources[{index}]"
        if not isinstance(row, dict) or set(row) != AUDIT_SOURCE_KEYS:
            raise CatalogBuildError(
                f"{label} must contain exactly {sorted(AUDIT_SOURCE_KEYS)}"
            )
        slug = _nonempty_text(row["slug"], f"{label}.slug")
        if not ID_PATTERN.fullmatch(slug):
            raise CatalogBuildError(f"{label}.slug must be a lowercase ID")
        for key in ("title", "creator", "spdx", "license_label"):
            _nonempty_text(row[key], f"{label}.{key}")
        _https_url(row["url"], f"{label}.url")
        _https_url(row["license_url"], f"{label}.license_url")
        if (
            not isinstance(row["oldid"], int)
            or isinstance(row["oldid"], bool)
            or row["oldid"] <= 0
        ):
            raise CatalogBuildError(f"{label}.oldid must be a positive integer")
        if not isinstance(row["sha1"], str) or not SHA1_PATTERN.fullmatch(
            row["sha1"]
        ):
            raise CatalogBuildError(f"{label}.sha1 must be a lowercase SHA-1")
        for key in ("sha256", "evidence_sha256"):
            if not isinstance(row[key], str) or not SHA256_PATTERN.fullmatch(row[key]):
                raise CatalogBuildError(f"{label}.{key} must be a lowercase SHA-256")
        for key in ("size_bytes", "width", "height"):
            if (
                not isinstance(row[key], int)
                or isinstance(row[key], bool)
                or row[key] <= 0
            ):
                raise CatalogBuildError(f"{label}.{key} must be a positive integer")
        if row["size_bytes"] > MAX_CORPUS_ARTIFACT_BYTES:
            raise CatalogBuildError(f"{label}.size_bytes exceeds the artifact limit")
        if (
            row["width"] > MAX_CORPUS_IMAGE_SIDE
            or row["height"] > MAX_CORPUS_IMAGE_SIDE
            or row["width"] * row["height"] > MAX_CORPUS_IMAGE_PIXELS
        ):
            raise CatalogBuildError(f"{label} exceeds corpus image limits")
        partial = row["alpha_partial_percent"]
        if (
            not isinstance(partial, (int, float))
            or isinstance(partial, bool)
            or not 0.0 <= float(partial) <= 100.0
        ):
            raise CatalogBuildError(
                f"{label}.alpha_partial_percent must be in [0,100]"
            )
        if row["evidence_tier"] not in {
            "published-estimated-alpha",
            "published-binary-mask",
        }:
            raise CatalogBuildError(f"{label}.evidence_tier is not audit-safe")
    return audit, _sha256(data)


def _commons_page(title: str, oldid: int) -> str:
    encoded_title = urllib.parse.quote(f"File:{title}", safe="")
    return (
        "https://commons.wikimedia.org/w/index.php?"
        f"title={encoded_title}&oldid={oldid}"
    )


def _validate_original(row: dict[str, Any], path: Path) -> tuple[bytes, int]:
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode):
            raise CatalogBuildError(f"audited original must be regular: {path}")
        if metadata.st_size != row["size_bytes"]:
            raise CatalogBuildError(
                f"audited original size differs before read: {row['slug']}"
            )
        if metadata.st_size > MAX_CORPUS_ARTIFACT_BYTES:
            raise CatalogBuildError(f"audited original is too large: {row['slug']}")
        data = path.read_bytes()
    except CatalogBuildError:
        raise
    except OSError as error:
        raise CatalogBuildError(f"cannot read audited original {path}: {error}") from error
    if len(data) != row["size_bytes"] or _sha256(data) != row["sha256"]:
        raise CatalogBuildError(f"audited byte identity mismatch: {row['slug']}")
    try:
        with Image.open(path) as image:
            image.load()
            if image.mode != "RGBA":
                raise CatalogBuildError(
                    f"{row['slug']} must decode as straight RGBA, got {image.mode}"
                )
            if image.size != (row["width"], row["height"]):
                raise CatalogBuildError(
                    f"{row['slug']} dimensions differ from the checked-in audit"
                )
            alpha = np.asarray(image.getchannel("A"), dtype=np.uint8)
    except OSError as error:
        raise CatalogBuildError(f"cannot decode {row['slug']}: {error}") from error
    if int(alpha.min()) != 0 or int(alpha.max()) != 255:
        raise CatalogBuildError(f"{row['slug']} must contain transparent and opaque pixels")
    alpha_levels = int(np.unique(alpha).size)
    partial_percent = float(np.mean((alpha > 0) & (alpha < 255)) * 100.0)
    if abs(partial_percent - float(row["alpha_partial_percent"])) > 5.1e-7:
        raise CatalogBuildError(
            f"{row['slug']} partial-alpha statistics differ from the checked-in audit"
        )
    if (
        row["evidence_tier"] == "published-binary-mask"
        and alpha_levels != 2
    ):
        raise CatalogBuildError(f"{row['slug']} is declared binary but is not binary")
    if (
        row["evidence_tier"] == "published-estimated-alpha"
        and alpha_levels <= 2
    ):
        raise CatalogBuildError(
            f"{row['slug']} is estimated-alpha evidence but decodes as binary"
        )
    return data, alpha_levels


def _artifact(
    *,
    identifier: str,
    role: str,
    source: str,
    cache_path: str,
    mode: str,
    width: int,
    height: int,
    sha256: str,
    size_bytes: int,
    license_id: str,
    creator: str,
    source_page: str,
    attribution: str,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "role": role,
        "source": source,
        "cache_path": cache_path,
        "media_type": "image/png",
        "encoded_format": "png",
        "mode": mode,
        "width": width,
        "height": height,
        "exif_orientation": 1,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "license": license_id,
        "creator": creator,
        "source_page": source_page,
        "attribution": attribution,
    }


def build_catalog(
    audit_paths: list[Path], foreground_directories: list[Path]
) -> dict[str, Any]:
    if not audit_paths or not foreground_directories:
        raise CatalogBuildError("at least one audit and foreground directory are required")
    rows: dict[str, dict[str, Any]] = {}
    review_dates: dict[str, str] = {}
    source_audits: list[dict[str, Any]] = []
    for audit_path in audit_paths:
        audit, audit_sha256 = _load_audit(audit_path)
        source_audits.append(
            {
                "audit_id": audit["audit_id"],
                "sha256": audit_sha256,
                "source_count": len(audit["sources"]),
            }
        )
        for row in audit["sources"]:
            slug = row["slug"]
            if slug in rows:
                raise CatalogBuildError(f"duplicate source slug across audits: {slug}")
            rows[slug] = row
            review_dates[slug] = audit["audit_date"]
    if len(rows) != 39:
        raise CatalogBuildError(
            f"combined Commons audits must contain 39 sources, got {len(rows)}"
        )
    if set(rows) != set(CATEGORY_BY_SLUG):
        missing = sorted(set(rows).difference(CATEGORY_BY_SLUG))
        stale = sorted(set(CATEGORY_BY_SLUG).difference(rows))
        raise CatalogBuildError(
            f"category allocation differs from audits; missing mappings {missing}, "
            f"stale mappings {stale}"
        )
    if Counter(CATEGORY_BY_SLUG.values()) != Counter(EXPECTED_CATEGORY_COUNTS):
        raise CatalogBuildError("Commons category allocation violates the frozen counts")

    licenses: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    originals: dict[str, bytes] = {}

    for slug, row in rows.items():
        matches = [
            directory / f"{slug}.png"
            for directory in foreground_directories
            if (directory / f"{slug}.png").is_file()
        ]
        if len(matches) != 1:
            raise CatalogBuildError(
                f"{slug} must exist in exactly one foreground directory, got {len(matches)}"
            )
        original, alpha_levels = _validate_original(row, matches[0])
        originals[slug] = original
        source_page = _commons_page(row["title"], row["oldid"])
        evidence_url = f"{source_page}&action=raw"
        license_id = f"commons-{slug}"
        attribution = (
            f"{row['title']} by {row['creator']} ({row['license_label']}); "
            "deterministically recomposited by BG Destroyer 9000."
        )
        concern = (
            "Human legal sign-off is pending. The original page and oldid-specific "
            "wikitext are pinned. The published transparency is a binary mask and "
            "must not hard-gate model promotion."
            if row["evidence_tier"] == "published-binary-mask"
            else
            "Human legal sign-off is pending. The original page and oldid-specific "
            "wikitext are pinned. The published transparency is estimated provenance "
            "and must not hard-gate model promotion."
        )
        licenses.append(
            {
                "id": license_id,
                "spdx": row["spdx"],
                "license_url": row["license_url"],
                "source_page": source_page,
                "evidence_url": evidence_url,
                "evidence_sha256": row["evidence_sha256"],
                "creator": row["creator"],
                "attribution": attribution,
                "distribution": "redistributable",
                "review_status": "pending",
                "reviewer": "automated provenance audit; human sign-off pending",
                "review_date": review_dates[slug],
                "provenance_concerns": concern,
            }
        )
        source_id = f"commons-{slug}-source"
        sources.append(
            {
                "id": source_id,
                "kind": "https-file",
                "url": row["url"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "upstream_sha1": row["sha1"],
                "minimum_interval_seconds": 1.0,
                "requires_contact": True,
            }
        )
        artifacts.append(
            {
                **_artifact(
                    identifier=f"commons-{slug}.foreground",
                    role="foreground",
                    source=source_id,
                    cache_path=f"natural/commons/{slug}/foreground.png",
                    mode="RGBA",
                    width=row["width"],
                    height=row["height"],
                    sha256=row["sha256"],
                    size_bytes=row["size_bytes"],
                    license_id=license_id,
                    creator=row["creator"],
                    source_page=source_page,
                    attribution=attribution,
                ),
                "alpha_level_count": alpha_levels,
                "alpha_partial_percent": row["alpha_partial_percent"],
            }
        )

    for index, (slug, row) in enumerate(rows.items()):
        category = CATEGORY_BY_SLUG[slug]
        case_id = f"commons-{slug}-1"
        aspect = ASPECTS[index % len(ASPECTS)]
        align_x, align_y = ALIGNMENTS[index % len(ALIGNMENTS)]
        parameters = {
            "max_foreground_side": 1024,
            "aspect": aspect,
            "canvas_scale_percent": SCALES[index % len(SCALES)],
            "align_x": align_x,
            "align_y": align_y,
            "background": BACKGROUNDS[index % len(BACKGROUNDS)],
            "seed": 9000 + index * 7919,
        }
        pair = compose_foreground(originals[slug], parameters)
        license_id = f"commons-{slug}"
        source_page = _commons_page(row["title"], row["oldid"])
        attribution = (
            f"{row['title']} by {row['creator']} ({row['license_label']}); "
            "deterministically recomposited by BG Destroyer 9000."
        )
        artifacts.extend(
            (
                _artifact(
                    identifier=f"{case_id}.input",
                    role="input",
                    source="bgd-linear-composite-v1",
                    cache_path=f"derived/commons/{case_id}/input.png",
                    mode=pair.input.mode,
                    width=pair.input.width,
                    height=pair.input.height,
                    sha256=pair.input.sha256,
                    size_bytes=pair.input.size_bytes,
                    license_id=license_id,
                    creator=row["creator"],
                    source_page=source_page,
                    attribution=attribution,
                ),
                _artifact(
                    identifier=f"{case_id}.alpha",
                    role="alpha",
                    source="bgd-linear-composite-v1",
                    cache_path=f"derived/commons/{case_id}/alpha.png",
                    mode=pair.alpha.mode,
                    width=pair.alpha.width,
                    height=pair.alpha.height,
                    sha256=pair.alpha.sha256,
                    size_bytes=pair.alpha.size_bytes,
                    license_id=license_id,
                    creator=row["creator"],
                    source_page=source_page,
                    attribution=attribution,
                ),
            )
        )
        tags = ["commons", "recomposited", category]
        if category == "multiple-objects":
            tags.append("multi-component")
        cases.append(
            {
                "id": case_id,
                "source_group": f"commons-{slug}",
                "input": f"{case_id}.input",
                "alpha": f"{case_id}.alpha",
                "primary_category": category,
                "tags": tags,
                "origin": "generated-composite",
                "evidence_tier": row["evidence_tier"],
                "aspect": aspect,
                "source_mode": "RGB",
                "source_alpha_nonopaque": False,
                "target_semantics": "final-output-alpha",
                "evaluation_regions": ["full-frame"],
                "human_review_slices": [category, row["evidence_tier"]],
                "composition": {
                    "foreground": f"commons-{slug}.foreground",
                    "parameters": parameters,
                },
            }
        )

    return {
        "schema_version": 1,
        "catalog_id": "commons-cutouts-v1",
        "source_audits": source_audits,
        "licenses": licenses,
        "sources": sources,
        "artifacts": artifacts,
        "cases": cases,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audit",
        type=Path,
        action="append",
        help="Audit JSON; repeat to override the two checked-in default audits.",
    )
    parser.add_argument(
        "--foreground-dir",
        type=Path,
        action="append",
        required=True,
        help="External directory containing audited <slug>.png files; repeatable.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        catalog = build_catalog(
            args.audit or list(DEFAULT_AUDITS),
            args.foreground_dir,
        )
    except CatalogBuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    json.dump(catalog, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
