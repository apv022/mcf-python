"""Copy the interactive figure runtime into the package data.

The runtime (figures.js, which defines MCFFigures, and figures.css) is built elsewhere. Without
it, compiled courses show the static form of every figure.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

TARGET = Path(__file__).parents[1] / "src/mcf_compiler/assets/figures"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory with figures.js and figures.css")
    source = parser.parse_args().source
    for name in ("figures.js", "figures.css"):
        shutil.copyfile(source / name, TARGET / name)
        print(f"{name}: {(TARGET / name).stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
