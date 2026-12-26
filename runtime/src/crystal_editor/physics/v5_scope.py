"""V5 isolation is installed before imports of model clients or physics drivers."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import os
from importlib.machinery import PathFinder
from importlib.util import cache_from_source
from pathlib import Path

from crystal_editor import REPO_ROOT
from crystal_editor.physics.editor_boundary import HIDDEN, firewall, validate_public


# ===========================================================
#                Run Paths & Restricted Fields
# ===========================================================
AREA = REPO_ROOT / "runs"
RUN = REPO_ROOT / "runtime"
STAGES = tuple(AREA / stage for stage in ("probe", "small", "stage2", "final"))
LIMITS = (1_500_000, 5_000_000, 5_000_000, 18_000_000)
TOTAL = 28_000_000
FORBIDDEN = HIDDEN | {
    "possible_strict",
    "T_fresh",
    "T_unique",
    "G_eval",
    "g_eval",
    "label_5000",
    "composition_novel",
    "structure_novel",
}


# ===========================================================
#                 Input & Filesystem Isolation
# ===========================================================
def verify(data):
    """Reject post-search fields anywhere in the submitted object."""
    validate_public(data)

    def check(x):
        """Inspect nested collections for evaluation-only fields."""
        if isinstance(x, dict):
            if set(x) & FORBIDDEN:
                raise ValueError("forbidden label in Editor input")
            for v in x.values():
                check(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                check(v)

    check(data)


def _numpy_rule_paths():
    """Locate NumPy's f2py rules without importing any scientific modules."""
    spec = PathFinder.find_spec("numpy")
    if not spec or not spec.origin or not spec.submodule_search_locations:
        return frozenset()
    # f2py 与化学替位模块同名，只允许当前 NumPy 的源码及本解释器对应的字节码。
    source = Path(spec.origin).resolve().parent / "f2py/rules.py"
    return frozenset((source, Path(cache_from_source(str(source)))))


def boundary(root, *, control=False):
    """Restrict each new search to neutral inputs and its own run directory.

    Args:
        root: Dedicated directory under runs.
        control: Isolate a control from API settings or an editor from rule
            generators.

    Returns:
        An audit hook that checks resolved paths before file access.

    Raises:
        ValueError: The directory is outside the run area or names a reserved stage.
    """
    root = root.resolve()
    if root.parent != AREA or root.name in {x.name for x in STAGES}:
        raise ValueError("expected a fresh run directory")
    numpy_rules = frozenset() if control else _numpy_rule_paths()

    def restriction(event, args):
        """Apply access rules to both literal and resolved paths."""
        # 先查传入路径，再查软链指向的实际文件，避免用别名读到封存数据。
        firewall(event, args)
        if (
            event not in {"open", "os.listdir", "os.scandir"}
            or not args
            or not isinstance(args[0], (str, bytes, Path))
        ):
            return
        p = Path(os.fsdecode(args[0])).resolve()
        firewall("open", (p,))
        module = p.name.partition(".")[0]
        if (
            module.startswith("blind_")
            or module in {"v5_blind", "v5_fresh", "nollm_results", "v5_final_results"}
            or p.is_relative_to(AREA)
            and not p.is_relative_to(root)
            or p.is_relative_to(REPO_ROOT / "experiments")
            or p.is_relative_to(REPO_ROOT / "docs")
            or p.is_relative_to(REPO_ROOT / "data")
            and p != REPO_ROOT / "data/roots.json"
            or (
                not control
                and (
                    module in {"nollm_policy", "nollm"}
                    or (module == "rules" and p not in numpy_rules)
                )
            )
            or (control and p.name == ".api.env")
        ):
            raise PermissionError("Forbidden input during search")

    return restriction


# ===========================================================
#                 Stage Budget Reconciliation
# ===========================================================
def budget(stage, prior):
    """Reconcile earlier charges and return the available stage budget."""
    if (
        not 0 <= stage < len(STAGES)
        or len(prior) != stage
        or any(
            type(n) is not int or n < 0 or n > LIMITS[i] for i, n in enumerate(prior)
        )
    ):
        raise ValueError("previous stage spend does not reconcile")
    available = min(LIMITS[stage], TOTAL - sum(prior))
    if available <= 0:
        raise ValueError("aggregate cap")
    return available
