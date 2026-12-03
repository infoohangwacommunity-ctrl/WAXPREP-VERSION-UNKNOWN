#!/usr/bin/env python3
"""Atheris entrypoint for the Phase 8 allowlisted targets and exact replay."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import atheris
from fuzzing_targets import TARGETS, target_for


def main() -> None:
    target_name = os.environ.get("WAXPREP_FUZZ_TARGET", "")
    if target_name not in TARGETS:
        raise SystemExit("WAXPREP_FUZZ_TARGET must name a reviewed target")

    if len(sys.argv) == 3 and sys.argv[1] == "--replay":
        callback, max_len = target_for(target_name)
        case_path = Path(sys.argv[2]).resolve(strict=True)
        data = case_path.read_bytes()
        if len(data) > max_len:
            raise SystemExit(f"replay input exceeds target limit ({max_len} bytes)")
        callback(data)
        return

    if len(sys.argv) > 1 and sys.argv[1] == "--replay":
        raise SystemExit("usage: fuzz_target.py --replay CASE_PATH")

    with atheris.instrument_imports(
        include=["waxprep"],
        enable_loader_override=False,
    ):
        callback, max_len = target_for(target_name)

    atheris.Setup(sys.argv, callback)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
