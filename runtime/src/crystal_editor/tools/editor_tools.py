"""Read-only editor instruments. No proposal, ranking, energy or gap model lives here."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gzip
import json
import math
import warnings
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations

import numpy as np
from ase.data import covalent_radii
from pymatgen.analysis.molecule_structure_comparator import CovalentRadius
from pymatgen.core import Element
from scipy.optimize import linprog

from crystal_editor.physics.crystal_geometry import (
    WATANABE_MULT,
    composition_key,
    dataset,
)
from crystal_editor.physics.editor_geometry import both, erase, ratio
from crystal_editor.tools.edits import (
    ALLOWED,
    build,
    check_edit,
    clean,
    condensed,
    pack,
    radius,
    unpack,
)


# ===========================================================
#                       Instrument Scope
# ===========================================================
RISK = frozenset(["V", "Fe", "Co", "Ni"])
TOOL_NAMES = (
    "inspect_crystal_anatomy",
    "dry_run_edit_program",
    "check_physics_priors",
    "inspect_hull_subsystem",
)


# ===========================================================
#             Element Properties & Charge Balance
# ===========================================================
def periodic_constants(symbols):
    """Look up tabulated properties within the allowed element domain."""
    if not isinstance(symbols, (list, tuple)) or any(
        type(s) is not str or s not in ALLOWED for s in symbols
    ):
        raise ValueError("element outside the 62-element domain")
    result = {}
    for s in dict.fromkeys(symbols):
        e = Element(s)
        result[s] = {
            "common": list(e.common_oxidation_states),
            "wide": list(e.oxidation_states),
            "radius_A": float(radius(s)),
            "chi": float(e.X) if math.isfinite(e.X) else None,
            "magnetic_risk": s in RISK,
            "Z": e.Z,
        }
    return result


@lru_cache(maxsize=32768)
def assignment(stoich, wide=False):
    """One integer charge per species with a strict electronegativity split.

    Keep a witness for each reachable total, minimizing absolute signed residual.
    These are formal charges per reduced formula, not mobile carrier counts.
    """
    names = dict(stoich)
    constants = periodic_constants(list(names))
    if any(v["chi"] is None for v in constants.values()):
        return {
            "available": False,
            "balanced": None,
            "reason": "missing electronegativity",
        }
    order = sorted(names, key=lambda k: (constants[k]["chi"], k))
    best = None
    solutions = 0
    for cut in range(1, len(order)):
        if constants[order[cut - 1]]["chi"] >= constants[order[cut]]["chi"]:
            continue
        charges = {0: ((), 1)}
        for i, s in enumerate(order):
            states = constants[s]["wide" if wide else "common"]
            options = [int(v) for v in states if v and (v > 0) == (i < cut)]
            new = {}
            for value, (witness, count) in charges.items():
                for v in options:
                    charge = value + v * names[s]
                    previous = new.get(charge)
                    path = witness + (v,)
                    new[charge] = (
                        (min(path, previous[0]), previous[1] + count)
                        if previous
                        else (path, count)
                    )
            charges = new
        for q, (witness, count) in charges.items():
            if q == 0:
                solutions += count
            entry = (abs(q), q, witness)
            if best is None or entry < best:
                best = entry
    if best is None:
        return {
            "available": False,
            "balanced": None,
            "reason": "no admissible formal signs",
        }
    return {
        "available": True,
        "balanced": best[1] == 0,
        "delta_Q": best[1],
        "witness": dict(zip(order, best[2], strict=True)),
        "solutions": solutions,
    }


def formal(c):
    """Report common and expanded oxidation-state assignments."""
    stoich = ratio(s.specie.symbol for s in c)
    return {
        "reduced_counts": dict(stoich),
        "common": assignment(stoich),
        "wide": assignment(stoich, True),
    }


# ===========================================================
#                      Primitive Filling
# ===========================================================
def fill_record(sg, z, n):
    """Record the primitive filling and its space group remainder."""
    # 用空间群允许的填充倍数筛查绝缘体候选，并排除 220 号空间群的四电子例外。
    m = WATANABE_MULT[sg]
    return {
        "sg": sg,
        "n_prim": n,
        "Z": z,
        "odd": bool(z % 2),
        "multiple": m,
        "remainder": z % m,
        "permitted": (z % m == 0 and (sg, z) != (220, 4)),
    }


def filling(cell, tol, ds=None):
    """Compute filling at a specified symmetry tolerance."""
    ds = dataset(cell, tol) if ds is None else ds
    if ds is None:
        raise ValueError("unresolved symmetry")
    _, ids = np.unique(ds.mapping_to_primitive, return_index=True)
    return fill_record(
        int(ds.number), int(np.asarray(cell.atomic_numbers)[ids].sum()), len(ids)
    )


# ===========================================================
#                  Bonding & Orbit Coherence
# ===========================================================
def bonding(c):
    """Report elemental and first-shell contrasts, never a fitted band descriptor."""
    elements = [s.specie for s in c]
    chi = np.array([x.X for x in elements], float)
    i, j, _, d = c.get_neighbor_list(6.0)
    nearest = np.full(len(c), np.inf)
    np.minimum.at(nearest, i, d)
    keep = d <= 1.15 * nearest[i]
    if not keep.any() or not np.isfinite(chi).all():
        raise ValueError("missing electronegativity or neighbours")
    contrast = float(np.max(abs(chi[i[keep]] - chi[j[keep]])))
    return {
        "max_Z": max(c.atomic_numbers),
        "heavy_pd_frac": sum(x.Z >= 49 and x.block in ("p", "d") for x in elements)
        / len(c),
        "chi_span": float(np.ptp(chi)),
        "bond_chi_max": contrast,
        "ionic_wide_gap_risk": contrast > 1.35 + 1e-12,
    }


def coherence(parent, child, origins, copies=1):
    """Compare spglib operations and the fate of each parent orbit, including vacancies."""
    before, after = dataset(parent, 0.10), dataset(child, 0.10)
    if before is None or after is None:
        raise ValueError("missing symmetry")
    n0, n1 = len(before.rotations), len(after.rotations)
    sg0, sg1 = int(before.number), int(after.number)
    groups = Counter(before.equivalent_atoms)
    descendants = defaultdict(list)
    for i, j in enumerate(origins):
        if j is not None:
            descendants[before.equivalent_atoms[j]].append(after.equivalent_atoms[i])
    split = any(
        len(set(ids)) > 1 or len(ids) < copies * groups[g]
        for g, ids in descendants.items()
    )
    return {
        "sg_before": sg0,
        "sg_after": sg1,
        "ops_before": n0,
        "ops_after": n1,
        "sym_ops_ratio": n1 / n0,
        "partial_orbit_split": split,
        "symmetry_collapse_risk": n1 * 2 < n0 or (sg0 >= 75 and sg1 <= 15),
    }


# ===========================================================
#                    Physical Prior Checks
# ===========================================================
def check_physics_priors(c, parent=None, origins=None, *, compass=False, copies=1):
    """Measure primitive filling, charge balance and substitution risks.

    Args:
        c: Ordered candidate cell.
        parent: Optional structure before editing.
        origins: Parent indices in child order, with None for added sites.
        compass: Include bonding and symmetry diagnostics.
        copies: Number of parent copies represented after tiling.

    Returns:
        Filling tests, formal charge witnesses and local mismatch indicators.

    Raises:
        ValueError: Required symmetry or neighbor data cannot be resolved.
    """
    # 扩胞会掩盖原胞电子数的奇偶性，因此在两种对称容差下分别还原原胞。
    tests = {str(t): filling(c, t) for t in (0.10, 0.01)}
    values = list(tests.values())
    consistent = not any(v["odd"] for v in values) and any(
        v["permitted"] for v in values
    )
    changed = []
    if parent is not None:
        for i, j in enumerate(
            origins if origins is not None else range(min(len(c), len(parent)))
        ):
            if j is None:
                continue
            a, b = parent[j].specie.symbol, c[i].specie.symbol
            if a != b:
                changed.append(
                    {
                        "site": i,
                        "parent_site": j,
                        "radius_delta_A": round(float(radius(b) - radius(a)), 4),
                        "relative_radius_delta": round(
                            float(radius(b) / radius(a) - 1), 4
                        ),
                        "chi_delta": round(float(Element(b).X - Element(a).X), 4),
                    }
                )
    result = {
        "tolerances": tests,
        "ti_filling_consistent": consistent,
        "both_permitted": all(v["permitted"] for v in values),
        "false_even": sum(c.atomic_numbers) % 2 == 0 and any(v["odd"] for v in values),
        "formal": formal(c),
        "mismatch": changed,
        "risk_sites": [i for i, s in enumerate(c) if s.specie.symbol in RISK],
    }
    if compass:
        result.update(bonding(c))
        if parent is not None:
            indices = origins if origins is not None else list(range(len(c)))
            result.update(coherence(parent, c, indices, copies))
            delta = max(
                (
                    abs(
                        radius(c[i].specie.symbol) / radius(parent[j].specie.symbol) - 1
                    )
                    for i, j in enumerate(indices)
                    if j is not None
                ),
                default=0.0,
            )
            result.update(
                max_relative_radius_change=float(delta),
                steric_strain_risk=bool(delta > 0.18 + 1e-12),
            )
    return result


# ===========================================================
#                 Periodic Neighbors & Orbits
# ===========================================================
def near(c):
    """Find tight contacts and first-shell counts including periodic images."""
    i, j, images, d = c.get_neighbor_list(6.0, exclude_self=False)
    keep = (i != j) | np.any(images != 0, axis=1)
    i, j, images, d = i[keep], j[keep], images[keep], d[keep]
    if not len(d):
        raise ValueError("no periodic neighbour within 6 A")
    r = covalent_radii[np.asarray(c.atomic_numbers)]
    scaled = d / (r[i] + r[j])
    k = int(scaled.argmin())
    mins = np.full(len(c), np.inf)
    np.minimum.at(mins, i, d)
    cn = np.bincount(i[d <= 1.15 * mins[i]], minlength=len(c))

    def pair(p):
        """Report the contact corresponding to a neighbor pair."""
        a, b = int(i[p]), int(j[p])
        return {
            "sites": [a, b],
            "image": images[p].astype(int).tolist(),
            "d_A": round(float(d[p]), 6),
            "ratio": round(float(scaled[p]), 6),
        }

    tight = pair(k)
    if np.any(d < 1.4):
        tight["shortest"] = pair(int(d.argmin()))
    ionic = np.array([CovalentRadius.radius[s.specie.symbol] for s in c])
    fail = np.flatnonzero(d < 0.65 * (ionic[i] + ionic[j]))
    if len(fail):
        tight["radius_guard"] = pair(int(fail[0]))
    return tight, mins, cn


def orbit_table(c):
    """Group sites by orbit and describe representative neighbors."""
    ds = dataset(c, 0.10)
    if ds is None:
        raise ValueError("unresolved symmetry")
    _, mins, cn = near(c)
    groups = defaultdict(list)
    for i, k in enumerate(ds.equivalent_atoms):
        groups[int(k)].append(i)
    rows = []
    for sites in groups.values():
        i = sites[0]
        assert len({c[j].specie.symbol for j in sites}) == 1
        rows.append(
            {
                "wyckoff": str(ds.wyckoffs[i]),
                "multiplicity": len(sites),
                "sites": sites,
                "element": c[i].specie.symbol,
                "cn": [int(cn[j]) for j in sites],
                "nearest_A": [
                    round(float(mins[j]), 5) if np.isfinite(mins[j]) else None
                    for j in sites
                ],
            }
        )
    return ds, rows


# ===========================================================
#                       Crystal Anatomy
# ===========================================================
def inspect_crystal_anatomy(c=None, *, elements=(), compass=False):
    """Inspect element properties and optional ordered-cell geometry.

    Args:
        c: Optional structure to analyze.
        elements: Symbols for the tabulated property lookup.
        compass: Include bonding and symmetry operation counts.

    Returns:
        Element properties and, when supplied, the cell's orbits and filling.

    Raises:
        ValueError: A symbol is outside the domain or symmetry is unresolved.
    """
    result = {"elements": periodic_constants(elements)}
    if c is not None:
        ds, rows = orbit_table(c)
        if compass:
            result.update(**bonding(c), sym_ops=len(ds.rotations))
        result.update(
            sg=int(ds.number),
            international=str(ds.international),
            orbits=rows,
            n=len(c),
            filling=filling(c, 0.10, ds),
            formal=formal(c),
            definition="multiplicity and indices in this ordered cell, CN within 1.15 nearest distance, 6 A cutoff",
        )
    return result


# ===========================================================
#            Orbit Splitting & Anonymous Primitives
# ===========================================================
def split_orbits(parent, cell, origin):
    """Trace the fate of each parent orbit after editing."""
    before = dataset(parent, 0.10)
    after = dataset(cell, 0.10)
    if before is None or after is None:
        raise ValueError("unresolved orbit split")
    mapping = defaultdict(set)
    reversed_map = defaultdict(set)
    for i, j in enumerate(origin):
        if j is not None:
            a, b = int(before.equivalent_atoms[j]), int(after.equivalent_atoms[i])
            mapping[a].add(b)
            reversed_map[b].add(a)
    return {
        "prior_sg": int(before.number),
        "sg": int(after.number),
        "same_sg": bool(before.number == after.number),
        "one_to_one": {
            str(k): next(iter(v))
            for k, v in mapping.items()
            if len(v) == 1 and len(reversed_map[next(iter(v))]) == 1
        },
        "added_sites": [i for i, j in enumerate(origin) if j is None],
        "splits": {str(k): sorted(v) for k, v in mapping.items() if len(v) > 1},
        "merges": {str(k): sorted(v) for k, v in reversed_map.items() if len(v) > 1},
        "lost": sorted(set(map(int, before.equivalent_atoms)) - mapping.keys()),
    }


@lru_cache(maxsize=2048)
def primitive_cached(raw):
    """Cache the anonymous primitive of a serialized cell."""
    return erase(unpack(json.loads(raw)))


def primitive(c):
    """Return the anonymous primitive for an ordered cell."""
    return primitive_cached(json.dumps(pack(c), separators=(",", ":")))


# ===========================================================
#                 Edit Compilation & Dry Runs
# ===========================================================
def compile_program(parent, ops):
    """Compile one literal program and retain failure location and provenance."""
    trace = {}
    try:
        cell = build(parent, ops, trace=trace)
        return cell, {"ok": True, "origins": trace["origins"]}
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
        ArithmeticError,
        RuntimeError,
    ) as exc:
        cell = trace.pop("cell", None)
        data = dict(ok=False, error=str(exc)[:120], **trace)
        if trace.get("stage") == "operation":
            op = ops[trace["step"] - 1]
            if type(op) is list and op and isinstance(op[0], str):
                data["operator"] = op[0][:16]
                ids = (
                    op[1]
                    if len(op) > 1 and op[0] in {"set", "shift", "vac"}
                    else op[1:3]
                    if op[0] == "swap"
                    else []
                )
                if isinstance(ids, list):
                    data["conflict_sites"] = [
                        i
                        for pos, i in enumerate(ids[:64])
                        if type(i) is int
                        and (i < 0 or i >= trace["n"] or i in ids[:pos])
                    ]
        if cell is not None:
            data.update(
                vpa=round(cell.volume / len(cell), 5),
                reasons=check_edit(clean(cell), ALLOWED)["reasons"],
            )
            try:
                data.update(contact=near(cell)[0], condensed=bool(condensed(cell)))
                contact = data["contact"]
                pair = contact.get("shortest", contact.get("radius_guard", contact))
                if (
                    contact["ratio"] < 0.73
                    or "shortest" in contact
                    or "radius_guard" in contact
                ):
                    data["conflict_sites"] = pair["sites"]
                data["n_prim"] = filling(cell, 0.10)["n_prim"]
            except (ValueError, RuntimeError):
                pass
        return None, data


def dry_run_edit_program(root, parent, ops, *, compiled=None):
    """Inspect a literal edit against the root and its immediate parent.

    Args:
        root: Original structure for this thread.
        parent: Cell named by the program.
        ops: Ordered edit operations.
        compiled: Optional previously compiled cell and diagnostic record.

    Returns:
        A failure record or geometric measurements with framework comparisons.

    Raises:
        ValueError: The resulting structure has unresolved neighbors or symmetry.
    """
    c, card = compile_program(parent, ops) if compiled is None else compiled
    if c is None:
        return card
    child = primitive(c)
    r = both(child, primitive(root))
    previous = r if parent is root else both(child, primitive(parent))
    return dict(
        **card,
        n=len(c),
        n_prim=filling(c, 0.10)["n_prim"],
        reduced_formula=c.composition.reduced_formula,
        vpa=round(c.volume / len(c), 5),
        condensed=bool(condensed(c)),
        contact=near(c)[0],
        symmetry=split_orbits(parent, c, card["origins"]),
        root_match=r,
        parent_match=previous,
        shift_still_matches=any(op[0] == "shift" for op in ops) and r["wide"],
    )


# ===========================================================
#                    Frozen MP Phase Index
# ===========================================================
class FrozenMP:
    """Complete member index. Equal-composition polymorphs collapse only for LP minimization."""

    def __init__(self, path):
        """Load the complete MP phase inventory and verify its counts."""
        with gzip.open(path, "rt") as f:
            obj = json.load(f)
        self._load(obj)
        if len(self.best) != 105583 or sum(self.counts.values()) != 154718:
            raise ValueError("Incomplete MP phase file")

    def _load(self, obj):
        """Index composition multiplicities and minimum energies."""
        self.counts = Counter()
        self.best = {}
        self.systems = defaultdict(list)
        for raw, e, ref, formula in obj["rows"]:
            key = tuple(map(tuple, raw))
            self.counts[key] += 1
            value = (float(e), ref, formula)
            if key not in self.best or value < self.best[key]:
                self.best[key] = value
        for k, item in self.best.items():
            self.systems[tuple(s for s, _ in k)].append((dict(k), *item))
        self.meta = obj["meta"]

    @lru_cache(maxsize=16384)  # noqa: B019 - a single fixed MP index lives for the worker lifetime
    def inspect(self, key):
        """Report exact matches and solve the available subsystem hull."""
        count = self.counts[key]
        base = {
            "mp_known": bool(count),
            "entries": count,
            "lowest_eV_atom": self.best[key][0] if count else None,
        }
        names = tuple(s for s, f in key)
        phases = [
            row
            for n in range(1, len(names) + 1)
            for ss in combinations(names, n)
            for row in self.systems.get(ss, ())
        ]
        try:
            result = solve_floor(key, phases)
        except (RuntimeError, ValueError, ArithmeticError) as e:
            return dict(**base, lp="unknown", error=type(e).__name__)
        return dict(**base, lp="ok", **result)


# ===========================================================
#           Hull Minimization & Subsystem Inspection
# ===========================================================
def solve_phases(energies, A, rhs):
    """Solve the nonnegative phase mixture with elemental balance constraints."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unrecognized options detected.*")
        res = linprog(
            energies,
            A_eq=A,
            b_eq=rhs,
            bounds=(0, None),
            method="highs",
            options={"time_limit": 5.0, "threads": 1},
        )
    if not res.success or not math.isfinite(res.fun):
        raise ValueError("Unknown LP: " + str(res.message))
    return res


def solve_floor(key, phases):
    """Check mass balance and report the leading phases on the hull.

    Args:
        key: Element and atomic-fraction pairs.
        phases: Supporting phases with compositions, energies and identifiers.

    Returns:
        The hull energy in eV per atom, dominant phases and residual.

    Raises:
        ValueError: The subsystem has no feasible support.
        ArithmeticError: Phase weights fail the mass balance check.
    """
    if not phases:
        raise ValueError("No support")
    A = np.array([[p[0].get(k, 0.0) for p in phases] for k, _ in key])
    rhs = np.array([v for s, v in key])
    rhs /= rhs.sum()
    res = solve_phases([p[1] for p in phases], A, rhs)
    error = float(max(abs(A @ res.x - rhs)))
    # 逐元素检查配比守恒，避免把数值不可行的混合物当作凸包基准。
    if error > 1e-7 or abs(res.x.sum() - 1) > 1e-7:
        raise ArithmeticError("Unbalanced LP")
    parts = [
        {
            "ref": phases[i][2],
            "formula": phases[i][3],
            "atomic_fraction": float(res.x[i]),
            "self_composition": tuple(sorted(phases[i][0].items())) == key,
        }
        for i in np.argsort(-res.x)
        if res.x[i] > 1e-10
    ]
    return {
        "floor_eV_atom": float(res.fun),
        "phases": parts[:3],
        "residual": error,
        "other_fraction": max(0.0, 1.0 - sum(x["atomic_fraction"] for x in parts[:3])),
    }


def inspect_hull_subsystem(c, index, *, compass=False):
    """Inspect the frozen MP subsystem for a crystal composition.

    Args:
        c: Crystal whose fractional composition defines the subsystem.
        index: Frozen MP phase index.
        compass: Include competing formulas at other compositions.

    Returns:
        MP counts and a hull solution or an explicit unknown status.

    Raises:
        KeyError: The supplied phase index lacks required record fields.
    """
    result = index.inspect(composition_key(c))
    if compass:
        result["competitors"] = [
            p["formula"] for p in result.get("phases", []) if not p["self_composition"]
        ]
    return result
