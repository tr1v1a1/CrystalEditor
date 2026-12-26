"""Verify local prerequisites without initializing a model or deserializing the phase diagram."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import importlib
import json
import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime/src"))
from crystal_editor.physics.editor_mp import validate
from setup_resources import MANIFEST, RES, ROOT, digest, verify_installed


# ===========================================================
#                  Package & Resource Checks
# ===========================================================
def check():
    """Verify installed package versions, checkpoints and the derived MP index."""
    packages = []
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        version = metadata.version(req.name)
        if version not in req.specifier:
            raise RuntimeError(f"{req.name} {version} does not satisfy {req}")
        module = {
            "pymatgen": "pymatgen.core",
            "scikit-learn": "sklearn",
            "chgnet": "chgnet.model",
        }.get(req.name, req.name)
        importlib.import_module(module)
        packages.append(f"{req.name} {version}")
    print("Dependencies OK:", ", ".join(packages))
    spec = json.loads(MANIFEST.read_bytes())["run"]
    path = (
        Path(importlib.import_module("chgnet").__file__).parent
        / spec["checkpoint_relative"]
    )
    if digest(path) != spec["checkpoint_sha256"]:
        raise ValueError("CHGNet checkpoint mismatch")
    print("CHGNet 0.3.0 checkpoint OK")
    print(
        f"Verified {len(verify_installed())} external assets including XBERT, Kaggle V5 and MP phase."
    )
    validate(RES / "mp_full.json.gz")


if __name__ == "__main__":
    check()
