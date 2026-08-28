#!/usr/bin/env python3
import json
import sys

REQUIRED = {
    "schemaVersion",
    "portraitOutput",
    "landscapeOutput",
    "modelVerified",
    "cancellationConfirmed",
}


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print("usage: validate-report.py REPORT.json [--require-golden]", file=sys.stderr)
        return 2
    require_golden = len(sys.argv) == 3 and sys.argv[2] == "--require-golden"
    if len(sys.argv) == 3 and not require_golden:
        print("usage: validate-report.py REPORT.json [--require-golden]", file=sys.stderr)
        return 2
    report = json.loads(open(sys.argv[1], encoding="utf-8").read())
    missing = REQUIRED.difference(report)
    if missing:
        print(f"missing report fields: {sorted(missing)}", file=sys.stderr)
        return 1
    if not report["modelVerified"]:
        print("model was not verified", file=sys.stderr)
        return 1
    if not report["cancellationConfirmed"]:
        print("inference cancellation was not confirmed", file=sys.stderr)
        return 1
    if require_golden or report.get("portraitFixtureId") is not None:
        if report.get("portraitFixtureId") != "orientation-2":
            print("unexpected portraitFixtureId", file=sys.stderr)
            return 1
        if report.get("landscapeFixtureId") != "orientation-3":
            print("unexpected landscapeFixtureId", file=sys.stderr)
            return 1
    print("packaged smoke report accepted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
