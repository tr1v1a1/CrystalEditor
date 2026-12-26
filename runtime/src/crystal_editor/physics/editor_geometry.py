"""Anonymous geometry. The only positive decision comes from StructureMatcher.fit."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter, defaultdict
from math import gcd

import numpy as np
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer


# ===========================================================
#                      Matcher Tolerances
# ===========================================================
NARROW = StructureMatcher(
    ltol=0.15,
    stol=0.20,
    angle_tol=5,
    primitive_cell=False,
    scale=True,
    attempt_supercell=False,
)
WIDE = StructureMatcher(
    ltol=0.20,
    stol=0.30,
    angle_tol=5,
    primitive_cell=False,
    scale=True,
    attempt_supercell=False,
)


# ===========================================================
#              Composition & Anonymous Primitives
# ===========================================================
def ratio(symbols):
    """Reduce element counts to a canonical integer ratio."""
    c = Counter(symbols)
    d = gcd(*c.values())
    return tuple(sorted((k, v // d) for k, v in c.items()))


def erase(cell):
    """Replace species and reduce the cell to an anonymous primitive."""
    anon = Structure(
        cell.lattice, ["Si"] * len(cell), cell.frac_coords, to_unit_cell=True
    )
    sym = SpacegroupAnalyzer(anon, symprec=0.1, angle_tolerance=5)
    primitive = sym.get_primitive_standard_structure()
    if primitive is None:
        raise ValueError("unresolved anonymous primitive")
    return primitive.get_reduced_structure("niggli")


def same(a, b, matcher=WIDE):
    """Require equal primitive sizes and a successful structure match."""
    return len(a) == len(b) and bool(matcher.fit(a, b))


def both(a, b):
    """Report nominal and wide framework matches separately."""
    return {"nominal": same(a, b, NARROW), "wide": same(a, b)}


def normalized(p):
    """Scale a primitive lattice to unit volume for comparison."""
    # 按匹配器的流程先做 Niggli 约化，再统一体积，以免预筛误删可匹配晶格。
    a = WIDE._get_reduced_structure(p, False, True)
    v = a.volume ** (1 / 3)
    return a.lattice.matrix / v, np.array(
        [*(np.array(a.lattice.abc) / v), *a.lattice.angles]
    )


# ===========================================================
#                      Lattice Prefilter
# ===========================================================
class LatticeIndex:
    """Conservative prefilter for directed fit(query,target), never a match by itself.

    A positive fit at fu=1 requires three vectors of query's lattice whose lengths
    and pair angles can form the target basis. Ignore independence and determinant,
    enlarge tolerances outwards, and test each survivor with the original matcher.
    """

    def __init__(self, cells):
        """Index primitive cells by size and lattice geometry."""
        self.cells = cells
        self.by_n = defaultdict(list)
        entries = defaultdict(list)
        for k, p in cells.items():
            self.by_n[len(p)].append(k)
            entries[len(p)].append(normalized(p)[1])
        self.params = {n: np.array(v) for n, v in entries.items()}

    def candidates(self, p):
        """Return possible matches for subsequent structure fitting."""
        n = len(p)
        if n not in self.params:
            return []
        ids = self.by_n[n]
        t = self.params[n]
        if len(t) < 8:
            return ids
        lat = Lattice(normalized(p)[0])
        possible = np.zeros(len(t), dtype=bool)
        # 将高度各向异性的目标单独处理，限制候选晶格矢量的枚举量。
        for lower, upper in ((0, 1.45), (1.45, 2.25), (2.25, 3.5), (3.5, np.inf)):
            idx = np.flatnonzero(
                (t[:, :3].max(axis=1) > lower) & (t[:, :3].max(axis=1) <= upper)
            )
            if not len(idx):
                continue
            y = t[idx]
            radius = 1.20001 * y[:, :3].max() + 1e-6
            if radius > 5 or min(lat.abc) < 0.23 or len(idx) < 6:
                possible[idx] = True
                continue
            frac, r, _, _ = lat.get_points_in_sphere(
                [[0, 0, 0]], [0, 0, 0], radius, zip_results=False
            )
            ok = (r > 1.0e-8) & (r >= y[:, :3].min() / 1.20002)
            r = r[ok]
            if not len(r):
                continue
            unit = lat.get_cartesian_coords(frac[ok]) / r[:, None]
            angles = np.degrees(np.arccos(np.clip(unit @ unit.T, -1, 1)))
            matches = np.abs(np.log(y[:, :3, None] / r[None, None, :])) < np.log(
                1.20002
            )
            alive = matches.any(axis=2).all(axis=1)
            # 每个晶角都应至少有一对夹角相容的晶格矢量。
            for j, (a, b) in enumerate(((1, 2), (0, 2), (0, 1))):
                picks = np.flatnonzero(alive)
                if not len(picks):
                    break
                # 按连续长度区间分组，避免为所有候选同时存储两两矢量组合。
                order = np.argsort(r)
                rr = r[order]
                bins = np.column_stack(
                    [
                        np.searchsorted(rr, y[picks, k] / 1.20003)
                        if direction == 0
                        else np.searchsorted(rr, y[picks, k] * 1.20003, side="right")
                        for k in (a, b)
                        for direction in (0, 1)
                    ]
                )
                keys, inv = np.unique(bins, axis=0, return_inverse=True)
                for group, (a0, a1, b0, b1) in enumerate(keys):
                    rows = picks[inv.ravel() == group]
                    allowed = np.unique(
                        np.round(angles[np.ix_(order[a0:a1], order[b0:b1])], 5)
                    )
                    if not len(allowed):
                        alive[rows] = False
                    else:
                        targets = y[rows, 3 + j]
                        nearest = np.searchsorted(allowed, targets - 5.01)
                        valid = (nearest < len(allowed)) & (
                            allowed[np.minimum(nearest, len(allowed) - 1)]
                            <= targets + 5.01
                        )
                        alive[rows] = valid
            possible[idx[alive]] = True
        return [ids[i] for i in np.flatnonzero(possible)]

    def first(self, p, matcher=WIDE):
        """Return the first candidate that passes the full matcher."""
        for k in self.candidates(p):
            if same(p, self.cells[k], matcher):
                return k
        return None


# ===========================================================
#                   Transitive Family Groups
# ===========================================================
class Groups:
    """Track transitive families with deterministic representatives."""

    def __init__(self, keys):
        """Start with one component per key."""
        self.parent = {i: i for i in keys}

    def find(self, k):
        """Find a representative and shorten the path to it."""
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def join(self, k, other):
        """Merge two components under the smaller representative."""
        a, b = self.find(k), self.find(other)
        if a != b:
            self.parent[max(a, b)] = min(a, b)

    def connect(self, labels):
        """Connect all keys that share a label."""
        seen = {}
        for k, v in labels.items():
            self.join(k, seen.setdefault(v, k))

    def mapping(self):
        """Resolve the current representative of each key."""
        return {k: self.find(k) for k in self.parent}
