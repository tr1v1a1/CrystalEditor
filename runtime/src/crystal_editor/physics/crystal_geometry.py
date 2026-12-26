"""Structural admissibility, symmetry, filling and anonymous framework accounting."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import spglib
from pymatgen.analysis.molecule_structure_comparator import CovalentRadius
from pymatgen.analysis.structure_matcher import ElementComparator, StructureMatcher
from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


# ===========================================================
#                Symmetry & Matching Parameters
# ===========================================================
def analyzer(cell):
    """Use a common symmetry tolerance for cell transformations."""
    return SpacegroupAnalyzer(cell, symprec=0.1, angle_tolerance=5)


def make_matcher():
    """Build the species-aware matcher used for admission."""
    return StructureMatcher(
        **{
            "ltol": 0.2,
            "stol": 0.3,
            "angle_tol": 5.0,
            "primitive_cell": True,
            "scale": True,
            "attempt_supercell": False,
            "allow_subset": False,
        },
        comparator=ElementComparator(),
    )


# ===========================================================
#                 Geometry Limits & Validation
# ===========================================================
TOLERANCES = (0.10, 0.01, 0.20)
MAX_VOLUME = 38.0  # Å³/atom, before scaling.


LIMITS = {
    "max_atoms": 32,
    "min_volume_per_atom": 5.0,
    "max_volume_per_atom": 30.0,
    "min_distance_A": 1.4,
}
GEOMETRY = {"covalent_radius_factor": 0.65}


def validate(structure, limits):
    """Check input limits and periodic geometry before physical evaluation."""
    reasons = []
    if not 1 <= len(structure) <= limits["max_atoms"]:
        return {"valid": False, "reasons": ["atom_count"]}
    if not structure.is_ordered:
        return {"valid": False, "reasons": ["disordered_sites"]}
    if not all(structure.lattice.pbc):
        reasons.append("not_3d_periodic")
    elements = {site.specie.symbol for site in structure}
    if not elements <= set(limits["allowed_elements"]):
        reasons.append("element_not_allowed")
    matrix = structure.lattice.matrix  # (3, 3), lattice rows in angstroms
    coords = structure.frac_coords  # (N, 3), fractional coordinates
    if not np.isfinite(matrix).all() or not np.isfinite(coords).all():
        return {"valid": False, "reasons": reasons + ["non_finite_geometry"]}
    volume = float(structure.volume)
    if (
        not limits["min_volume_per_atom"]
        <= volume / len(structure)
        <= limits["max_volume_per_atom"]
    ):
        reasons.append("volume_per_atom")
    if abs(np.linalg.det(matrix)) < 1e-8 or np.linalg.cond(matrix) > 100:
        return {"valid": False, "reasons": reasons + ["degenerate_lattice"]}
    if np.any(coords < 0) or np.any(coords >= 1):
        reasons.append("fractional_coordinates_outside_cell")
    # 跨边界原子对和同一原子的非零周期镜像都可能构成过近接触。
    centers, points, images, distances = structure.get_neighbor_list(
        r=limits["min_distance_A"], exclude_self=False
    )
    central_self = (centers == points) & np.all(images == 0, axis=1)
    too_close = (~central_self) & (distances < limits["min_distance_A"])
    if np.any(too_close):
        reasons.append("periodic_atoms_too_close")
    return {
        "valid": not reasons,
        "reasons": reasons,
        "n_atoms": len(structure),
        "elements": sorted(elements),
        "volume_A3": volume,
        "volume_per_atom_A3": volume / len(structure),
        "too_close_directed_pairs": int(too_close.sum()),
    }


def validate_geometry(structure, base_limits, config):
    """Check periodic geometry and element-dependent collision radii."""
    check = validate(structure, base_limits)
    if not check["valid"]:
        return check
    radii = np.array([CovalentRadius.radius[s.specie.symbol] for s in structure])
    factor = config["covalent_radius_factor"]
    # 最短周期距离须纳入自身镜像，小晶胞中它可能比胞内原子间距更短。
    radius = max(
        float(min(structure.lattice.abc)) + 1e-6, float(2 * radii.max() * factor)
    )
    centers, points, images, distances = structure.get_neighbor_list(
        radius, exclude_self=False
    )
    mask = ~((centers == points) & np.all(images == 0, axis=1))
    centers, points, distances = centers[mask], points[mask], distances[mask]
    bounds = factor * (radii[centers] + radii[points])
    collisions = distances < bounds
    if collisions.any():
        check["reasons"].append("element_dependent_periodic_collision")
        check["valid"] = False
    check.update(
        {
            "min_periodic_distance_A": float(distances.min()),
            "covalent_radius_factor": factor,
            "covalent_radii_A": {
                s.specie.symbol: float(r) for s, r in zip(structure, radii)
            },
            "collision_directed_pairs": int(collisions.sum()),
        }
    )
    return check


def check_edit(cell, allowed_elements):
    """Validate a full-library edit without changing the registered delivery rules."""

    limits = dict(
        LIMITS, allowed_elements=allowed_elements, max_volume_per_atom=MAX_VOLUME
    )
    return validate_geometry(cell, limits, GEOMETRY)


# ===========================================================
#               Editable Cells & Symmetry Orbits
# ===========================================================
def editing_copy(cell):
    """Copy a structure without inheriting site magnetic moments."""
    clean = cell.copy()
    if "magmom" in clean.site_properties:
        clean.remove_site_property("magmom")
    return clean


def dataset(cell, tol):
    """Resolve the symmetry dataset at the requested positional tolerance."""
    return spglib.get_symmetry_dataset(
        (cell.lattice.matrix, cell.frac_coords, cell.atomic_numbers),
        symprec=tol,
        angle_tolerance=5,
    )


def resolve(cell, *, tolerances=TOLERANCES, lookup=dataset):
    """Find consistent same-species orbits or fall back to individual sites."""
    for tol in tolerances:
        try:
            ds = lookup(cell, tol)
        except (RuntimeError, ValueError, spglib.SpglibError):
            continue
        if ds is None or len(ds.equivalent_atoms) != len(cell):
            continue
        groups = defaultdict(list)
        for i, rep in enumerate(ds.equivalent_atoms):
            groups[int(rep)].append(i)
        if all(
            k in g and len({cell[i].specie.symbol for i in g}) == 1
            for k, g in groups.items()
        ):
            return [tuple(g) for g in groups.values()], tol, ds
    return [(i,) for i in range(len(cell))], None, None


def groups_for(cell, *, lookup=dataset):
    """Return site groups, the accepted tolerance and space group number."""
    groups, tol, ds = resolve(cell, lookup=lookup)
    return groups, tol, None if ds is None else int(ds.number)


# ===========================================================
#                Connectivity & Electron Parity
# ===========================================================
def condensed(cell):
    """Check the volume range and periodic neighbor graph connectivity."""
    if not 5.0 <= cell.volume / len(cell) <= 50.0:
        return False
    a, b, _, dist = cell.get_neighbor_list(6.0, numerical_tol=0.0)
    if not np.all(np.bincount(a, minlength=len(cell)) > 0):
        return False
    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(len(cell), len(cell)))
    return connected_components(graph, directed=False, return_labels=False) == 1


def odd(cell):
    """Test atomic-number parity in the standardized primitive cell."""
    return bool(
        sum(s.specie.Z for s in analyzer(cell).get_primitive_standard_structure()) % 2
    )


# ===========================================================
#                Space Group Filling Multiples
# ===========================================================
WATANABE_MULT = dict.fromkeys(range(1, 231), 2)
WATANABE_MULT.update(
    dict.fromkeys(
        (
            4,
            7,
            9,
            11,
            13,
            14,
            15,
            17,
            18,
            20,
            24,
            26,
            27,
            28,
            30,
            31,
            32,
            34,
            36,
            37,
            39,
            40,
            41,
            43,
            45,
            46,
            48,
            49,
            50,
            51,
            53,
            55,
            58,
            59,
            63,
            64,
            66,
            67,
            68,
            70,
            72,
            74,
            77,
            80,
            84,
            85,
            86,
            88,
            90,
            93,
            94,
            98,
            100,
            101,
            102,
            103,
            104,
            105,
            108,
            109,
            112,
            113,
            114,
            116,
            117,
            118,
            120,
            122,
            124,
            125,
            126,
            127,
            128,
            129,
            131,
            132,
            134,
            136,
            137,
            140,
            141,
            158,
            159,
            161,
            163,
            165,
            167,
            173,
            176,
            182,
            184,
            185,
            186,
            188,
            190,
            192,
            193,
            194,
            199,
            201,
            203,
            208,
            210,
            214,
            218,
            219,
            220,
            222,
            223,
            224,
            226,
            227,
        ),
        4,
    )
)
WATANABE_MULT.update(
    dict.fromkeys(
        (
            19,
            29,
            33,
            52,
            54,
            56,
            57,
            60,
            61,
            62,
            73,
            76,
            78,
            91,
            92,
            95,
            96,
            106,
            110,
            130,
            133,
            135,
            138,
            142,
            198,
            205,
            206,
            212,
            213,
            228,
            230,
        ),
        8,
    )
)
WATANABE_MULT.update(
    dict.fromkeys((144, 145, 151, 152, 153, 154, 171, 172, 180, 181), 6)
)
WATANABE_MULT.update(dict.fromkeys((169, 170, 178, 179), 12))


# ===========================================================
#                Primitive Filling Diagnostics
# ===========================================================
def _primitive_filling(cell, tol):
    """Count one atom per primitive index, invariant to the standard basis."""
    z = np.array([s.specie.Z for s in cell], dtype=int)
    data = spglib.get_symmetry_dataset(
        (cell.lattice.matrix, cell.frac_coords, z), symprec=tol, angle_tolerance=5
    )
    if data is None:
        raise ValueError("No space group for the proposed structure")
    # 每个原胞位点只取一次原子序数，中性原胞的总电子数不随扩胞倍数改变。
    _, first = np.unique(data.mapping_to_primitive, return_index=True)
    return int(data.number), int(z[first].sum())


def diagnostic_filling(cell: Structure) -> dict:
    """Necessary insulating fillings on the saved chemical primitive at each tolerance."""
    checks = {}
    for tol in (0.10, 0.01):
        try:
            group, z = _primitive_filling(cell, tol)
            mult = WATANABE_MULT[group]
            exception = group == 220 and z == 4
            checks[f"{tol:.2f}"] = dict(
                sg=group,
                primitive_Z=z,
                even=z % 2 == 0,
                multiple=mult,
                sg220_exception=exception,
                passed=z % 2 == 0 and z % mult == 0 and not exception,
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            ArithmeticError,
            spglib.SpglibError,
        ) as exc:
            checks[f"{tol:.2f}"] = dict(passed=None, error=type(exc).__name__)
    flags = [row["passed"] for row in checks.values()]
    status = "failed" if False in flags else "unknown" if None in flags else "passed"
    return dict(status=status, symprec_A=checks)


def ti_filling_consistent(cell: Structure) -> bool:
    """Necessary condition for the insulating channel, never a topology label."""
    permitted = False
    for tol in (0.10, 0.01):
        group, electrons = _primitive_filling(cell, tol)
        if electrons % 2:
            return False
        if electrons % WATANABE_MULT[group] == 0 and not (
            group == 220 and electrons == 4
        ):
            permitted = True
    return permitted


# ===========================================================
#                  Anonymous Framework Quotas
# ===========================================================
FRAMEWORK_CAP = 5


class AnonymousFrameworkTracker:
    """First-fit in insertion order, exact number of anonymous primitive sites per bucket."""

    def __init__(self):
        """Start with empty framework buckets and counts."""
        self.matcher = StructureMatcher(
            ltol=0.15,
            stol=0.20,
            angle_tol=5.0,
            primitive_cell=False,
            scale=True,
            attempt_supercell=False,
        )
        self.reps = defaultdict(list)
        self.counts = Counter()
        self.structures = {}
        self.membership = {}

    def full(self, cell):
        """Check whether the matched framework has reached its cap."""
        if max(self.counts.values(), default=0) < FRAMEWORK_CAP:
            return False
        return self.counts[self.identify(cell)] >= FRAMEWORK_CAP

    def add(self, cell):
        """Register another use of the matched framework."""
        ident = self.identify(cell, True)
        self.counts[ident] += 1
        return ident


# ===========================================================
#              Structure Keys & Indexed Matching
# ===========================================================
def composition_key(cell):
    """Represent a composition by sorted elemental fractions."""
    return tuple(
        sorted(
            (s, round(float(v), 12))
            for s, v in cell.composition.fractional_composition.get_el_amt_dict().items()
        )
    )


def geometry_key(cell):
    """Build a cache key for the ordered crystal geometry."""
    return (
        cell.lattice.matrix.astype("<f8").tobytes(),
        np.mod(cell.frac_coords, 1).astype("<f8").tobytes(),
    )


class IndexedTracker(AnonymousFrameworkTracker):
    """Cache anonymous primitives and track first-fit representatives."""

    def __init__(self, primitives):
        """Use the supplied primitive cache with fresh framework counts."""
        super().__init__()
        self.structures = primitives
        self.checked = {}

    def primitive(self, key, cell):
        """Reuse the reduced anonymous structure for a known geometry."""
        if key not in self.structures:
            erased = Structure(
                cell.lattice, ["Si"] * len(cell), cell.frac_coords, to_unit_cell=True
            )
            prim = analyzer(erased).get_primitive_standard_structure()
            try:
                prim = prim.get_reduced_structure("niggli")
            except (ValueError, RuntimeError, np.linalg.LinAlgError):
                prim = prim.copy()
            self.structures[key] = prim
        return self.structures[key]

    def lookup(self, key, prim, insert=False):
        """Find the first matching representative and optionally insert a new one."""
        if key in self.membership:
            return self.membership[key]
        bucket = self.reps[len(prim)]
        for ident, other in bucket[self.checked.get(key, 0) :]:
            if self.matcher.fit(prim, other):
                self.membership[key] = ident
                return ident
        self.checked[key] = len(bucket)
        if insert:
            bucket.append((key, prim))
            self.membership[key] = key
            return key

    def identify(self, cell, insert=False):
        """Resolve the framework identifier for an ordered cell."""
        key = geometry_key(cell)
        return self.lookup(key, self.primitive(key, cell), insert)

    def fork(self):
        """Copy reservations for a tentative allocation."""
        copy = IndexedTracker(self.structures)
        copy.reps = defaultdict(list, {n: rows.copy() for n, rows in self.reps.items()})
        copy.membership = self.membership.copy()
        copy.checked = self.checked.copy()
        copy.counts = self.counts.copy()
        return copy
