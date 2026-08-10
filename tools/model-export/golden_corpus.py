from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from export_tools.corpus import (
    CorpusError,
    audit_repository_media,
    load_manifest,
    manifest_summary,
    materialize,
    require_external_cache,
    verify_materialized,
)


DEFAULT_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = DEFAULT_REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"


def _path(value: str) -> Path:
    return Path(value).expanduser()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate, materialize, and verify the BG Destroyer golden corpus."
    )
    parser.add_argument(
        "--repository-root",
        type=_path,
        default=DEFAULT_REPOSITORY_ROOT,
        help="repository root used for the no-media and external-cache guards",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate manifest structure and gates")
    validate.add_argument("--manifest", type=_path, default=DEFAULT_MANIFEST)
    validate.add_argument(
        "--mode", choices=("development", "release"), default="development"
    )

    materialize_parser = subparsers.add_parser(
        "materialize", help="generate and fetch hash-pinned artifacts"
    )
    materialize_parser.add_argument("--manifest", type=_path, default=DEFAULT_MANIFEST)
    materialize_parser.add_argument("--cache-root", type=_path, required=True)
    materialize_parser.add_argument(
        "--contact",
        help="maintainer mailto: address or HTTPS URL required by rate-limited hosts",
    )
    materialize_parser.add_argument(
        "--offline", action="store_true", help="forbid network access and require a warm cache"
    )

    verify = subparsers.add_parser("verify", help="verify a complete materialized corpus")
    verify.add_argument("--manifest", type=_path, default=DEFAULT_MANIFEST)
    verify.add_argument("--cache-root", type=_path, required=True)
    verify.add_argument(
        "--mode", choices=("development", "release"), default="development"
    )

    subparsers.add_parser(
        "audit-repository", help="fail if corpus media was placed in the repository"
    )
    return parser


def _print(report: dict[str, Any]) -> None:
    print(json.dumps(report, indent=2, sort_keys=True))


def _repository_audit(repository_root: Path) -> dict[str, Any]:
    forbidden = audit_repository_media(repository_root.resolve())
    return {
        "passed": not forbidden,
        "forbidden_media": forbidden,
    }


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    repository_root = arguments.repository_root.resolve()
    try:
        if arguments.command == "audit-repository":
            report = _repository_audit(repository_root)
            _print(report)
            return 0 if report["passed"] else 1

        manifest = load_manifest(arguments.manifest.resolve())
        if arguments.command == "validate":
            report = manifest_summary(manifest, mode=arguments.mode)
            report["repository_media"] = _repository_audit(repository_root)
            report["passed"] = report["passed"] and report["repository_media"]["passed"]
            _print(report)
            return 0 if report["passed"] else 1

        cache_root, _ = require_external_cache(arguments.cache_root, repository_root)
        if arguments.command == "materialize":
            summary = materialize(
                manifest,
                cache_root,
                repository_root,
                offline=arguments.offline,
                contact=arguments.contact,
            )
            _print(
                {
                    "corpus_id": manifest["corpus_id"],
                    "offline": arguments.offline,
                    "passed": True,
                    **summary.as_dict(),
                }
            )
            return 0

        verified = verify_materialized(manifest, cache_root)
        report = manifest_summary(manifest, mode=arguments.mode)
        report["verified_artifacts"] = verified
        report["repository_media"] = _repository_audit(repository_root)
        report["passed"] = report["passed"] and report["repository_media"]["passed"]
        _print(report)
        return 0 if report["passed"] else 1
    except CorpusError as error:
        print(f"golden corpus error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
