"""Finite grammar over explicit, ordered crystal sites. No code execution."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from math import isfinite

import numpy as np
from ase.data import covalent_radii
from pymatgen.core import Element, Lattice, Structure

from crystal_editor.physics.crystal_geometry import check_edit, condensed, groups_for


# ===========================================================
#              Element Domain & Input Validation
# ===========================================================
ALLOWED = tuple(
    "Ag Al As Au B Ba Be Bi Br C Ca Cd Cl Co Cs Cu F Fe Ga Ge H Hf Hg I In Ir K La Li Lu Mg Mo N Na Nb Ni O Os P Pb Pd Pt Rb Re Rh Ru S Sb Sc Se Si Sn Sr Ta Te Ti Tl V W Y Zn Zr".split()
)


def clean(cell):
    """Rebuild the ordered structure without inherited site properties."""
    return Structure(
        cell.lattice,
        [s.specie.symbol for s in cell],
        cell.frac_coords,
        to_unit_cell=True,
    )


def radius(s):
    """Read the covalent radius in angstroms."""
    return covalent_radii[Element(s).Z]


def sites(ids, n):
    """Validate distinct indices against the current site count."""
    if (
        not isinstance(ids, list)
        or not ids
        or len(set(ids)) != len(ids)
        or any(type(i) is not int or not 0 <= i < n for i in ids)
    ):
        raise ValueError("bad site index")
    return ids


def element(symbol):
    """Require an element from the edit domain."""
    if not isinstance(symbol, str) or symbol not in ALLOWED:
        raise ValueError("outside domain")
    return symbol


def vector(raw, bound):
    """Parse a finite three-component vector within the operation bound."""
    if (
        not isinstance(raw, list)
        or len(raw) != 3
        or not all(
            type(a) in (float, int) and isfinite(a) and abs(a) <= bound for a in raw
        )
    ):
        raise ValueError("invalid vector")
    return np.array(raw, float)


# ===========================================================
#                 Ordered Operation Execution
# ===========================================================
def build(parent, ops, *, trace=None):
    """Apply a model program exactly once. The optional trace never drives edits.

    Args:
        parent: Ordered source structure.
        ops: One to ten literal operations in execution order.
        trace: Optional mapping updated with site origins and the current step.

    Returns:
        The validated child structure in its final site order.

    Raises:
        ValueError: An operand, intermediate cell or final geometry is invalid.
    """
    if not isinstance(ops, list) or not 1 <= len(ops) <= 10:
        raise ValueError("program length")
    cell = clean(parent)
    explicit = False
    retained = len(cell)
    alive = [True] * retained
    origins = list(range(len(cell)))
    for step, op in enumerate(ops, 1):
        if trace is not None:
            trace.update(
                step=step, stage="operation", n=len(cell), origins=origins.copy()
            )
        if not isinstance(op, list):
            raise ValueError("operations must be lists")
        match op:
            case ["sub", old, new]:
                ids = [i for i, s in enumerate(cell) if s.specie.symbol == old]
                for i in sites(ids, len(cell)):
                    cell.replace(i, element(new))
            case ["set", indices, new]:
                for i in sites(indices, len(cell)):
                    cell.replace(i, element(new))
            case ["tile", axis]:
                sites([axis], 3)
                if len(cell) * 2 > 32 or retained * 2 > 32:
                    raise ValueError("supercell cap")
                # 沿指定轴加倍晶格矢量并将分数坐标减半，第二份原子平移半个新周期。
                lattice = cell.lattice.matrix.copy()
                lattice[axis] *= 2
                f = cell.frac_coords.copy()
                f[:, axis] /= 2
                cell = Structure(
                    lattice, cell.species * 2, np.vstack([f, f + np.eye(3)[axis] * 0.5])
                )
                retained *= 2
                alive *= 2
                origins *= 2
            case ["strain", eps]:
                cell.lattice = Lattice(
                    np.diag(1 + vector(eps, 0.18)) @ cell.lattice.matrix
                )
                explicit = True
            case ["shear", i, j, x]:
                sites([i, j], 3)
                if type(x) not in (int, float) or not abs(x) <= 0.35:
                    raise ValueError("shear bound")
                matrix = cell.lattice.matrix.copy()
                matrix[i] += x * matrix[j]
                cell.lattice = Lattice(matrix)
                explicit = True
            case ["shift", indices, delta]:
                cell.translate_sites(
                    sites(indices, len(cell)),
                    vector(delta, 0.5),
                    frac_coords=True,
                    to_unit_cell=True,
                )
            case ["swap", i, j]:
                sites([i, j], len(cell))
                a, b = cell[i].specie, cell[j].specie
                cell.replace(i, b)
                cell.replace(j, a)
            case ["vac", indices]:
                remove = sites(indices, len(cell))
                alive = [v for i, v in enumerate(alive) if i not in remove]
                if sum(alive) * 2 < retained:
                    raise ValueError("lost parent")
                cell.remove_sites(remove)
                origins = [v for i, v in enumerate(origins) if i not in remove]
            case ["add", sym, frac]:
                if len(cell) >= 32:
                    raise ValueError("site cap")
                cell.append(element(sym), vector(frac, 1) % 1)
                alive.append(False)
                origins.append(None)
            case _:
                raise ValueError("unknown operation")
    if not explicit:
        cell = prescale(parent, cell)
    if trace is not None:
        trace.update(stage="guard", n=len(cell), origins=origins, cell=cell)
    return guard(cell)


# ===========================================================
#             Volume Adjustment & Geometry Guards
# ===========================================================
def prescale(parent, cell):
    """Adjust volume using the change in mean cubed covalent radius."""

    def mean_cube(c):
        """Estimate relative atomic volume from covalent radii."""
        return np.mean([radius(s.specie.symbol) ** 3 for s in c])

    # 用共价半径立方估算相对体积，取立方根后把线性缩放限制在原长的 ±6%。
    scale = np.clip((mean_cube(cell) / mean_cube(parent)) ** (1 / 3), 0.94, 1.06)
    return Structure(
        cell.lattice.matrix * scale, cell.species, cell.frac_coords, to_unit_cell=True
    )


def guard(cell):
    """Reject cells outside the chemical, size or contact limits."""
    cell = clean(cell)
    if not (2 <= len(cell) <= 32 and 2 <= len(cell.symbol_set) <= 5):
        raise ValueError("size or chemical domain")
    check = check_edit(cell, ALLOWED)
    if not check["valid"] or not condensed(cell):
        raise ValueError("geometry")
    i, j, _, d = cell.get_neighbor_list(6.0)
    r = covalent_radii[np.asarray(cell.atomic_numbers)]
    if min(d / (r[i] + r[j])) < 0.73:
        raise ValueError("short contact")
    return cell


# ===========================================================
#                  Cell Views & Serialization
# ===========================================================
def view(cell):
    """Summarize the ordered cell for inspection."""
    groups, _, sg = groups_for(cell)
    return dict(
        formula=cell.composition.reduced_formula,
        sg=sg,
        lattice_A=cell.lattice.matrix.round(4).tolist(),
        orbits=groups,
        sites=[
            [s.specie.symbol, *np.round(s.frac_coords % 1, 4).tolist()] for s in cell
        ],
    )


def pack(cell):
    """Serialize the lattice, species and fractional coordinates in order."""
    return [
        cell.lattice.matrix.tolist(),
        [s.specie.symbol for s in cell],
        cell.frac_coords.tolist(),
    ]


def unpack(data):
    """Reconstruct a structure from its packed representation."""
    return Structure(*data)
