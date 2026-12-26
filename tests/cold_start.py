"""Exercise real search imports and forbidden reads in a fresh interpreter."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import os
import sys
from importlib import import_module
from importlib.util import cache_from_source
from pathlib import Path

from crystal_editor import REPO_ROOT
from crystal_editor.physics.v5_scope import AREA, boundary


# ===========================================================
#                         Cold Imports
# ===========================================================
PACKAGE = REPO_ROOT / "runtime/src/crystal_editor"
SCIENCE = ("numpy", "scipy", "pymatgen", "spglib", "ase")


def load_search(control):
    """Install the real hook before importing numerical libraries or the controller."""
    sys.addaudithook(boundary(AREA / "cold_start", control=control))
    if any(name in sys.modules for name in SCIENCE):
        raise AssertionError("Scientific modules loaded before cold import")
    if control:
        import_module("crystal_editor.baselines.nollm")
    else:
        for name in (
            "crystal_editor.llm.editor_protocol",
            "crystal_editor.tools.editor_tools",
            "crystal_editor.agent.v5_react",
            "crystal_editor.agent.v6_engine",
            "crystal_editor.llm.v5_cost",
            *SCIENCE,
            "numpy.f2py.rules",
        ):
            import_module(name)


# ===========================================================
#                      Restricted Inputs
# ===========================================================
def denied(operation, path):
    """Require an explicit access denial even if a file does not exist."""
    try:
        operation(path)
    except PermissionError:
        return
    raise AssertionError(f"Unexpected search access to {path}")


def open_file(path):
    """Exercise Python's open event without consuming file contents."""
    with path.open("rb"):
        pass


def check_inputs(control):
    """Deny both source and bytecode reads, including modules cached too early."""
    modules = [
        "physics/blind_gap",
        "physics/blind_fit",
        "physics/v5_blind",
        "physics/v5_final_results",
        "memory/v5_fresh",
        "baselines/nollm_results",
    ]
    if control:
        denied(open_file, REPO_ROOT / ".api.env")
    else:
        modules.extend(("baselines/rules", "baselines/nollm", "baselines/nollm_policy"))
    for module in modules:
        name = "crystal_editor." + module.replace("/", ".")
        if name in sys.modules:
            raise AssertionError(f"Premature import of {name}")
        source = (PACKAGE / module).with_suffix(".py")
        if not source.is_file():
            raise AssertionError(f"Stale test path {source}")
        denied(open_file, source)
        denied(open_file, Path(cache_from_source(str(source))))
    for folder in ("experiments", "docs"):
        denied(os.listdir, REPO_ROOT / folder)
    denied(open_file, REPO_ROOT / "docs/EDITOR_V5_FINAL.md")
    denied(open_file, REPO_ROOT / "experiments/editor_v5_final_1000f/tables/seats.csv")
    open_file(REPO_ROOT / "data/roots.json")


# ===========================================================
#                      Probe Entry Point
# ===========================================================
if __name__ == "__main__":
    mode = sys.argv[1]
    if mode not in ("editor", "control"):
        raise ValueError("Expected editor or control")
    load_search(mode == "control")
    check_inputs(mode == "control")
