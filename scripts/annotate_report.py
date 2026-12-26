#!/usr/bin/env python3
"""Turn a JSON report into a single-line GitHub Actions error annotation.

    python3 scripts/annotate_report.py report.json "Session structure"
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: annotate_report.py <report.json> [title]", file=sys.stderr)
        return 2
    title = sys.argv[2] if len(sys.argv) > 2 else "Report"
    with open(sys.argv[1], encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        summary = "; ".join(f"{key}={value}" for key, value in data.items())
    else:
        summary = json.dumps(data)
    # GitHub annotations are single line
    summary = summary.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error title={title}::{summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
