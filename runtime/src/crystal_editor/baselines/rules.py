"""Independent local baselines. Neither consumes reserve labels or the reference pool."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from functools import lru_cache
from itertools import combinations, product

import numpy as np
from pymatgen.core import Element

from crystal_editor.physics.crystal_geometry import resolve
from crystal_editor.tools.edits import ALLOWED, groups_for, radius


# ===========================================================
#                    Substitution Families
# ===========================================================
MAIN_FAMILIES = (
    "Li Na K Rb Cs",
    "Be Mg Ca Sr Ba",
    "Sc Y La Lu",
    "Ti Zr Hf",
    "Zn Cd Hg",
    "B Al Ga In Tl",
    "C Si Ge Sn Pb",
    "N P As Sb Bi",
    "O S Se Te",
    "F Cl Br I",
    "Cu Ag Au",
)


TRANSITION_2 = (
    "V Nb Ta",
    "Cr Mo W",
    "Mn Re",
    "Fe Ru Os",
    "Co Rh Ir",
    "Ni Pd Pt",
    "La Ce Pr Nd Sm Eu Gd Tb Dy Ho Er Tm Yb Lu",
)


# ===========================================================
#                   Rule-Based Substitutions
# ===========================================================
@lru_cache(None)
def substitutions():
    """Build a symmetric map of allowed elemental replacements."""
    edges = {s: set() for s in ALLOWED}
    for family in MAIN_FAMILIES + TRANSITION_2:
        chain = [s for s in family.split() if s in edges]
        for i, old in enumerate(chain):
            for new in chain[i + 1 : i + 3]:
                edges[old].add(new)
                edges[new].add(old)
    return {s: sorted(v) for s, v in edges.items()}


def rule_catalog(parent):
    """Control only. Preserve stable orbit, pair and single-site order."""
    groups, _, symmetry = resolve(parent)
    if symmetry is None:
        raise ValueError("Unresolved parent symmetry")

    def edits(group):
        """Enumerate substitutions within an orbit."""
        old = parent[group[0]].specie.symbol
        return [
            {"sites": list(group), "from": old, "to": new}
            for new in substitutions()[old]
        ]

    for group in groups:
        for edit in edits(group):
            yield dict(operation="wyckoff_orbit", edits=[edit])
    for a, b in combinations(groups, 2):
        for x, y in product(edits(a), edits(b)):
            yield dict(operation="co_substitution", edits=[x, y])
    for group in sorted(groups, key=lambda g: -len(g)):
        for edit in edits(group[:1]):
            yield dict(operation="single_site", edits=[edit])


# ===========================================================
#                      Element Similarity
# ===========================================================
@lru_cache(None)
def value(old, new):
    """Measure the chemical and size cost of a substitution."""
    a, b = Element(old), Element(new)
    # 相对半径差和电负性差增大替位代价，原子序数增量与跨族惩罚分别计入。
    return (
        abs(radius(old) - radius(new)) / radius(old)
        + 0.12 * abs(a.X - b.X)
        - 0.00095 * (b.Z - a.Z)
        + 0.045 * (a.group != b.group)
    )


def score(action):
    """Rank a substitution action by its constituent changes."""
    return (
        sum(value(e["from"], e["to"]) for e in action["edits"]) / len(action["edits"])
        + 0.018 * (len(action["edits"]) - 1)
        + 0.06 * (action["operation"] == "single_site")
    )


@lru_cache(None)
def similar(old):
    """Order alternative elements by increasing substitution cost."""
    return sorted((s for s in ALLOWED if s != old), key=lambda s: value(old, s))


# ===========================================================
#                     Open Edit Generation
# ===========================================================
def broad(parent, rng, reconstruct):
    """Near-isosteric substitutions, coupled valence compensation and ordered defects."""
    groups, _, _ = groups_for(parent)

    def source(g):
        """Choose a source from the current group."""
        return parent[g[0]].specie.symbol

    for number in range(120):
        ops = []
        g = rng.choice(groups)
        old = source(g)
        candidates = similar(old)[:12]
        new = rng.choice(candidates)
        ops.append(["set", list(g), new])
        if len(groups) > 1 and rng.random() < 0.8:
            h = rng.choice([s for s in groups if s != g])
            other = source(h)
            delta = (Element(new).group - Element(old).group) * len(g)
            options = sorted(
                similar(other),
                key=lambda x: (
                    value(other, x)
                    + 0.12
                    * abs(delta + (Element(x).group - Element(other).group) * len(h))
                ),
            )
            ops.append(["set", list(h), rng.choice(options[:3])])
        if reconstruct or number % 4 == 1:
            mode = rng.randrange(5)
            if mode == 0 and len(parent) <= 16:
                ops += [
                    ["tile", rng.randrange(3)],
                    ["vac", [len(parent) + rng.randrange(len(parent))]],
                ]
            elif mode == 1:
                ops.append(
                    [
                        "shift",
                        list(g),
                        rng.choice(
                            [
                                [0.5, 0, 0],
                                [0, 0.5, 0],
                                [0, 0, 0.25],
                                [0, 0, 0.5],
                                [1 / 3, 1 / 3, 0],
                            ]
                        ),
                    ]
                )
            elif mode == 2 and len(parent) < 32:
                pts = np.array(
                    [[rng.random(), rng.random(), rng.random()] for _ in range(64)]
                )
                gap = parent.lattice.get_all_distances(pts, parent.frac_coords).min(
                    axis=1
                )
                ops.append(
                    [
                        "add",
                        rng.choice(["Li", "Na", "Cu", "Ag", "Mg"]),
                        pts[gap.argmax()].round(5).tolist(),
                    ]
                )
            elif mode == 3 and len(g) > 1 and len(parent) > 3:
                ops.append(["vac", [g[-1]]])
            else:
                ops.append(["vac", [rng.randrange(len(parent))]])
        yield ops
