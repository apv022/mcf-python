"""Copy the conformance corpus and schemas of a local mcf-spec checkout into this repository.

    python scripts/vendor_spec.py ../mcf-spec [REVISION]

Only committed files are copied. The commit is recorded in tests/spec/SOURCE.
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ("conformance", "fixtures", "courses")


def git(repository: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments], check=True, capture_output=True
    ).stdout


def extract(repository: Path, commit: str, paths: tuple[str, ...], target: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(git(repository, "archive", commit, *paths))) as archive:
        archive.extractall(target, filter="data")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("revision", nargs="?", default="HEAD")
    arguments = parser.parse_args()
    commit = git(arguments.repository, "rev-parse", arguments.revision).decode().strip()

    corpus = ROOT / "tests" / "spec"
    shutil.rmtree(corpus, ignore_errors=True)
    corpus.mkdir(parents=True)
    extract(arguments.repository, commit, CORPUS, corpus)
    (corpus / "SOURCE").write_text(
        f"https://github.com/apv022/mcf-spec\ncommit {commit}\n", encoding="utf-8"
    )

    package = ROOT / "src" / "mcf_compiler"
    for version in ("1.0", "1.1", "1.2"):
        shutil.rmtree(package / "schemas" / version, ignore_errors=True)
        extract(arguments.repository, commit, (f"schemas/{version}",), package)
    print(f"Vendored mcf-spec {commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
