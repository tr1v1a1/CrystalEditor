"""Boundary and leakage tests. No training data, API calls, CHGNet or XBERT runs."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import copy
import unittest
from importlib.util import cache_from_source
from pathlib import Path

import numpy as np
from pymatgen.core import Lattice, Structure

from crystal_editor.llm import editor_protocol as editor
from crystal_editor.memory.editor_select import TI, choose
from crystal_editor.physics.crystal_geometry import ti_filling_consistent
from crystal_editor.physics.editor_boundary import RESTRICTED, firewall
from crystal_editor.physics.editor_geometry import Groups, LatticeIndex, erase, same
from crystal_editor.tools.editor_tools import (
    ALLOWED,
    check_physics_priors,
    compile_program,
    dry_run_edit_program,
    fill_record,
    formal,
    inspect_crystal_anatomy,
    inspect_hull_subsystem,
    periodic_constants,
)
from crystal_editor.tools.edits import build, pack


# ===========================================================
#                   Crystal & Phase Fixtures
# ===========================================================
ROOT = Path(__file__).resolve().parents[1]
XYZ = [
    [[3.55, 0, 0], [0, 3.55, 0], [0, 0, 3.55]],
    ["Na", "Cl"],
    [[0, 0, 0], [0.5, 0.5, 0.5]],
]
CELL = Structure(*XYZ)
PRED = {"label": TI, "p": {TI: 0.73, "TSM": 0.21, "trivial": 0.06}}
PROF = {
    "ed": -0.05,
    "mu": [0.001, -0.001],
    "sg": 221,
    "filling": True,
    "conventional": PRED,
    "primitive": PRED,
}


def install_fixture():
    """Tiny elemental LP with one known binary phase. No downloaded assets."""
    from crystal_editor.tools.editor_tools import FrozenMP
    from crystal_editor.tools.edits import ALLOWED

    rows = [[[[s, 1.0]], -1.0, s, s] for s in ALLOWED]
    rows.append([[["Cl", 0.5], ["Na", 0.5]], -2.0, "salt", "NaCl"])
    index = FrozenMP.__new__(FrozenMP)
    index._load({"meta": {"entries": len(rows)}, "rows": rows})
    editor.MP = index


# ===========================================================
#                   Editor Instrument Tests
# ===========================================================
class Instruments(unittest.TestCase):
    """Check literal edits, physical diagnostics and isolation."""

    @classmethod
    def setUpClass(cls):
        """Install the synthetic MP index."""
        install_fixture()

    def test_exact_execution_and_removal(self):
        """Preserve site provenance through tiling and removal."""
        ops = [["tile", 0], ["vac", [1]], ["set", [1], "K"]]
        trial, meta = compile_program(CELL, ops)
        self.assertTrue(meta["ok"], meta)
        self.assertEqual(meta["origins"], [0, 0, 1])
        self.assertEqual(pack(trial)[1], ["Na", "K", "Cl"])
        self.assertEqual(pack(trial), pack(build(CELL, ops)))
        error = dry_run_edit_program(
            CELL, CELL, [["tile", 0], ["vac", [1]], ["set", [3], "K"]]
        )
        self.assertFalse(error["ok"])
        self.assertEqual(error["step"], 3)
        self.assertEqual(error["conflict_sites"], [3])
        self.assertEqual(error["origins"], [0, 0, 1])
        collision = dry_run_edit_program(CELL, CELL, [["add", "K", [0, 0, 0]]])
        self.assertFalse(collision["ok"])
        self.assertEqual(set(collision["contact"]["sites"]), {0, 2})
        self.assertEqual(collision["step"], 1)
        self.assertEqual(pack(CELL), XYZ)

    def test_odd_tile_and_multiple(self):
        """Distinguish primitive parity from supercell parity."""
        odd = Structure(CELL.lattice, ["Na", "O"], CELL.frac_coords)
        tiled = build(odd, [["tile", 0]])
        prior = check_physics_priors(tiled)
        self.assertTrue(prior["false_even"])
        self.assertFalse(prior["ti_filling_consistent"])
        self.assertFalse(ti_filling_consistent(tiled))
        for v in prior["tolerances"].values():
            self.assertEqual((v["Z"], v["n_prim"]), (19, 2))
        self.assertFalse(fill_record(220, 4, 2)["permitted"])
        self.assertTrue(fill_record(220, 8, 2)["permitted"])
        self.assertFalse(fill_record(59, 278, 8)["permitted"])

    def test_shift_and_anatomy(self):
        """Check shifted sites and anatomy observations."""
        r = dry_run_edit_program(CELL, CELL, [["shift", [1], [0.002, 0, 0]]])
        self.assertTrue(r["shift_still_matches"])
        self.assertTrue(all(r["root_match"].values()))
        self.assertEqual(r["n"], 2)
        a = inspect_crystal_anatomy(build(CELL, [["tile", 2]]), elements=ALLOWED)
        self.assertEqual(len(a["elements"]), 62)
        self.assertEqual(
            sorted(i for row in a["orbits"] for i in row["sites"]), list(range(4))
        )
        self.assertEqual({r["multiplicity"] for r in a["orbits"]}, {2})
        for row in a["orbits"]:
            self.assertEqual(len(row["cn"]), 2)
            self.assertEqual(len(row["nearest_A"]), 2)
        self.assertEqual(
            {s for s, y in a["elements"].items() if y["magnetic_risk"]},
            {"V", "Fe", "Co", "Ni"},
        )
        with self.assertRaises(ValueError):
            periodic_constants(["Mn"])
        self.assertNotIn('"ops"', editor.dump(a))

    def test_assignment_and_lp(self):
        """Check charge assignments and the phase mixture."""
        charges = formal(CELL)
        self.assertEqual(charges["common"]["delta_Q"], 0)
        self.assertEqual(charges["common"]["witness"], {"Na": 1, "Cl": -1})
        odd = Structure(CELL.lattice, ["Na", "O"], CELL.frac_coords)
        self.assertEqual(formal(odd)["common"]["delta_Q"], -1)
        x = inspect_hull_subsystem(CELL, editor.MP)
        self.assertTrue(x["mp_known"])
        self.assertGreaterEqual(x["entries"], 1)
        self.assertLessEqual(x["floor_eV_atom"], x["lowest_eV_atom"] + 1.0e-7)
        self.assertAlmostEqual(
            sum(r["atomic_fraction"] for r in x["phases"]) + x["other_fraction"], 1.0, 6
        )
        self.assertLessEqual(x["residual"], 1e-7)

    def test_no_invention(self):
        """Reject edits that would require fabricated information."""
        bad = [["F3", [["sub", "Na", "K"]]], ["R", [["tile", 0]]]]
        p, skipped = editor.select_valid({"R": XYZ}, [("v0", bad)])
        self.assertFalse(p)
        self.assertEqual(skipped, {"duplicate": 1, "invalid": 1})
        valid = [
            ["R", [["sub", "Na", s]]]
            for s in ("K", "Li", "Rb", "Cs", "Mg", "Be", "Ca", "Al", "Sc", "Y")
        ]
        p, _ = editor.select_valid(
            {"R": XYZ}, [("last", valid[:3]), ("reserve", valid[3:])]
        )
        self.assertEqual(len(p), 8)
        self.assertEqual([r["program"] for r in p], valid[:8])
        self.assertEqual(sum(r["origin"] == "reserve" for r in p), 5)
        self.assertEqual(len({r["formula"] for r in p}), 8)
        test = editor.inspect_batch(
            {"R": XYZ},
            valid[:2],
            "A",
            "ti_focused",
            {"elements": ["Mn", "Li"], "anatomy": ["F3", 0]},
        )
        self.assertEqual(set(test["anatomy"]), {"0", "R"})
        self.assertEqual(set(test["constants"]), {"Li"})
        self.assertEqual(set(test["calls"]), set(editor.TOOL_NAMES))

    def test_access_and_mask(self):
        """Enforce file and field restrictions."""
        seed = {"xyz": XYZ, "id": "root"}
        profile = dict(
            PROF, novelty=False, hit=False, sun=False, status="trap", gapped_prob=123
        )
        other = dict(
            PROF, novelty=True, hit=True, sun=True, status="other", gapped_prob=0
        )
        a = editor.inputs(seed, profile, [], "editor_clean", "general")
        b = editor.inputs(seed, other, [], "editor_tools", "general")
        self.assertEqual(a, b)
        with self.assertRaises(ValueError):
            editor.inputs(
                seed,
                PROF,
                [{"root": "root", "arm": "other", "objective": "general"}],
                "editor_tools",
                "general",
            )
        for path in (
            *RESTRICTED,
            "experiments/runner/private/new_signal.json",
            "experiments/old/archive/sample.json",
            "tables/leak.csv",
        ):
            with self.assertRaises(PermissionError):
                firewall("open", [path])
        for name in ("blind_gap.py", "blind_fit.py"):
            path = ROOT / "runtime/src/crystal_editor/physics" / name
            self.assertTrue(path.is_file())
            for source in (path, path.relative_to(ROOT), cache_from_source(str(path))):
                with self.assertRaises(PermissionError):
                    firewall("open", [source])
        hard = editor.revision(
            "initial",
            [],
            "editor_hard",
            {"records": [{"reject": True, "priors": 7789}]},
            1,
            1,
            set(),
        )
        self.assertNotIn("7789", hard)
        self.assertNotIn("priors", hard)
        rewrite = editor.revision(
            "initial",
            [],
            "editor_rewrite",
            {"records": [{"reject": True, "priors": 7789}]},
            1,
            1,
            set(),
        )
        self.assertNotIn("7789", rewrite)
        self.assertNotIn("reject", rewrite)

    def test_selector(self):
        """Check deterministic proposal selection."""
        ps = [
            {
                "xyz": XYZ,
                "mp_known": False,
                "common": True,
                "static": copy.deepcopy(PROF),
            }
            for _ in range(8)
        ]
        ps[0]["static"].update(
            ed=-0.085,
            conventional={
                "label": "TSM",
                "p": {TI: 0.02, "TSM": 0.92, "trivial": 0.06},
            },
        )
        out = choose(ps, "ti_focused", False)
        self.assertEqual(out["choice"], 1)
        self.assertEqual(choose(ps, "general", False)["choice"], 0)
        self.assertEqual(choose(ps, "ti_focused", True)["choice"], 0)
        for p in ps:
            p["static"].update(hit=True, invest=False, status="trap", gapped_prob=123)
        self.assertEqual(out, choose(ps, "ti_focused", False))
        with self.assertRaises(ValueError):
            choose(ps[:-1], "general", False)


# ===========================================================
#                     Geometry Index Tests
# ===========================================================
class IndexTests(unittest.TestCase):
    """Check the lattice prefilter and family grouping."""

    def test_prefilter_preserves_fit(self):
        """Retain all pairs accepted by the full matcher."""
        rng = np.random.default_rng(728)
        raw = [
            erase(
                Structure(
                    Lattice.from_parameters(
                        *rng.uniform(3, 6, 3), *rng.uniform(67, 113, 3)
                    ),
                    ["Na", "Cl", "K"],
                    [[0] * 3, [0.42, 0.5, 0.5], [0.24, 0.10, 0.3]],
                )
            )
            for _ in range(10)
        ]
        target = {j: p for j, p in enumerate(raw)}
        ix = LatticeIndex(target)
        for c in raw[:4]:
            cand = ix.candidates(c)
            for j, q in target.items():
                if same(c, q):
                    self.assertIn(j, cand)

    def test_group_transitivity(self):
        """Merge chained matches into one component."""
        mapping = Groups(range(4))
        mapping.connect({0: "same", 1: "same", 2: "different", 3: "x"})
        mapping.connect({1: "z", 2: "z", 0: "other", 3: "x"})
        self.assertEqual(len(set(mapping.mapping().values())), 2)
        self.assertEqual(mapping.find(0), mapping.find(2))


if __name__ == "__main__":
    unittest.main()
