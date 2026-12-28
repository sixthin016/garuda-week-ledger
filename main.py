"""Sandbox entrypoint for Garuda Week Ledger.

The grader runs this file twice in a network-isolated container and
compares /output/PREDICTED.json byte for byte.  So it does exactly one
deterministic thing: copy the committed PREDICTED.json (the signed
predicted.gg bind receipt) into the output directory, unchanged.

The live trading itself happens outside the sandbox during the race
week; see bot.py.  Nothing here reads secrets, the clock, or the
network, and the output bytes never depend on the environment beyond
where the output directory is.
"""

from __future__ import annotations

import os
from pathlib import Path


def output_dir() -> Path:
    """Where the grader expects output; /output unless told otherwise."""
    configured = os.environ.get("MAKEFUN_OUTPUT_DIR", "")
    if configured:
        return Path(configured)
    default = Path("/output")
    if default.is_dir() and os.access(default, os.W_OK):
        return default
    return Path.cwd() / "output"


def main() -> int:
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    if not source.is_file():
        raise SystemExit(f"missing {source}")
    target_dir = output_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "PREDICTED.json"
    # Write fresh bytes rather than copying file metadata: the source
    # may be read-only in the sandbox, and the copy must be writable
    # and identical on every run.
    target.write_bytes(source.read_bytes())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
