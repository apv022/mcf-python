from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC_REPOSITORY = ROOT / "tests" / "spec"
"""The vendored corpus; `scripts/vendor_spec.py` refreshes it, `SOURCE` names its commit."""

NODE_REPOSITORY = Path(os.environ.get("MCF_NPM_REPOSITORY", ROOT.parent / "mcf-npm"))
"""An optional mcf-npm 1.1.0 checkout. Tests that compare with it are skipped without one."""


def _node_repository_is_built() -> bool:
    try:
        package = json.loads((NODE_REPOSITORY / "package.json").read_text(encoding="utf-8"))
    except OSError:
        return False
    built = (NODE_REPOSITORY / "dist/reader/player.js").is_file()
    return package.get("version") == "1.1.0" and built and shutil.which("node") is not None


needs_node_repository = pytest.mark.skipif(
    not _node_repository_is_built(),
    reason="needs a built mcf-npm 1.1.0 checkout; set MCF_NPM_REPOSITORY",
)


@pytest.fixture
def minimal_course(tmp_path: Path) -> Path:
    target = tmp_path / "minimal"
    shutil.copytree(ROOT / "examples/minimal", target)
    return target
