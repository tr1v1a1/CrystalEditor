"""Synthetic tests only. No reference labels and no learned weights."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import unittest
from unittest.mock import patch

from crystal_editor.physics import blind_physics
from crystal_editor.physics.blind_audit import audit_groups
from crystal_editor.physics.blind_groups import purge
from crystal_editor.physics.blind_outcomes import FUNNEL, score, settle, thresholds
from crystal_editor.physics.blind_physics import strain_values
from crystal_editor.physics.editor_geometry import erase
from crystal_editor.tools.edits import pack
from test_editor import CELL, PRED, PROF


# ===========================================================
#                      Synthetic Records
# ===========================================================
def record(k="a", seq=0):
    """Build a valid synthetic dispatch with a stable identifier."""
    return dict(
        id=k,
        seq=seq,
        **PROF,
        valid=True,
        quality={"yes": True},
        arm="editor_tools",
        pool="fixed",
        wave=1,
        root="r00002",
        scene="B",
        objective="ti_focused",
        raw_formula="NaCl",
        mp_known=False,
        possible_strict=True,
        odd=False,
        condensed=True,
        saved=PRED,
        fmax=0.03,
    )


def measure():
    """Supply a synthetic physical outcome."""
    return {
        "export": "accepted",
        "framework": "a",
        "duplicate": None,
        "formula": "NaCl",
        "common_charge": True,
        "wide_charge": True,
        "common_dQ": 0,
        "wide_dQ": 0,
        "strict_both": True,
        "own_shift": 0.0,
        "pooled": 0.0,
        "pooled_shift": 0.0,
        "cross_objective_shift": 0.0,
        "global_shift": 0.0,
        "pooled_10": 0.0,
        "pooled_40": 0.0,
        "at_wave": {"1": 0.0},
    }


def geometry(matches=()):
    """Build synthetic geometry observations."""
    criterion = {
        "root": False,
        "panel": None,
        "reference": None,
        "previous": list(matches),
    }
    return {
        "anonymous_n": 2,
        "nominal": criterion.copy(),
        "wide": criterion.copy(),
        "composition_novel": True,
        "structure_novel": True,
    }


# ===========================================================
#                 Blind Scoring & Purge Tests
# ===========================================================
class Scoring(unittest.TestCase):
    """Check blind outcomes using only synthetic structures."""

    def test_exact_and_reduced_composition_deduplication(self):
        """Collapse equivalent compositions at both resolutions."""
        same = CELL.copy()
        same.make_supercell([2, 1, 1])
        rows = [
            {"id": name, "eligible": True, "final": pack(c)}
            for name, c in (("unit", CELL), ("double", same), ("copy", CELL))
        ]
        self.assertEqual(blind_physics.witness(rows), {"copy": "unit"})
        self.assertEqual(
            blind_physics.witness(rows, reduced=True),
            {"copy": "unit", "double": "unit"},
        )

    def test_joint_purge_rebuilds_closure_and_counts_each_view_once(self):
        """Rebuild the union of removed families across views."""
        split = {
            "membership": {
                "a": "training",
                "b": "training",
                "c": "calibration",
                "d": "validation",
                "e": "blocked",
                "f": "training",
            },
            "groups": {
                "a": "g1",
                "b": "g1",
                "c": "g2",
                "d": "g3",
                "e": "g4",
                "f": "g5",
            },
            "families": {k: k for k in "abcdef"},
        }
        shards = [
            {
                "active": 5,
                "exact_ratio": ["a"],
                "forward": [],
                "reverse": [],
                "removed": ["g1"],
                "retained": 3,
            },
            {
                "active": 5,
                "exact_ratio": [],
                "forward": ["a"],
                "reverse": ["c"],
                "removed": ["g1", "g2"],
                "retained": 2,
            },
        ]
        sizes = {
            "training": (1, 1),
            "calibration": (0, 0),
            "validation": (1, 1),
            "blocked": (4, 3),
        }
        fitting = {k: {"rows": n, "components": m} for k, (n, m) in sizes.items()}
        args = [split, shards, ["d", "f"], ["g1", "g2"], {"e"}, fitting]
        ledger, summary = audit_groups(*args)
        self.assertEqual(ledger["b"]["after"], "blocked")
        self.assertEqual(ledger["b"]["direct"], [])
        self.assertEqual(ledger["a"]["direct"], ["exact_ratio", "forward"])
        self.assertEqual(summary["direct_hits"], 2)
        self.assertEqual(summary["indirect_rows"], 1)
        self.assertEqual(summary["retained_touched_components"], 0)
        for idx, bad in [(2, ["d", "e"]), (2, ["b", "f"]), (3, ["g1"]), (4, {"f"})]:
            with self.subTest(idx=idx), self.assertRaises(AssertionError):
                audit_groups(*args[:idx], bad, *args[idx + 1 :])

    def test_funnel_nested_and_mp(self):
        """Check nested outcome counts and MP exclusions."""
        r = record()
        phy = measure()
        geo = geometry()
        high = score(r, phy, geo, 0.5)
        self.assertTrue(all(high[k] for k in ("Q", "Qrob", "E", "I", "I0", "TI_G50")))
        self.assertFalse(high["TI_G80"])
        self.assertTrue(score(r, phy, geo, 0.8)["TI_G80"])
        no = score(dict(r, filling=False), dict(phy, strict_both=False), geo, 0.99)
        self.assertTrue(no["TI"])
        self.assertFalse(no["TI_fill"] or no["TI_three"] or no["Q"] or no["Qrob"])
        known = score(dict(r, mp_known=True), phy, geo, 0.99)
        self.assertTrue(known["Q_before_MP"])
        self.assertFalse(known["Q"] or known["Qrob"])
        shift = score(r, dict(phy, pooled_shift=0.001, pooled_40=0.03), geo, 0.99)
        self.assertTrue(shift["Q"])
        self.assertFalse(shift["Qrob"])
        missed = score(r, dict(phy, export="reject_framework_cap"), geo, 0.99)
        self.assertTrue(missed["I0"] and missed["Q"])
        self.assertFalse(missed["E"] or missed["T"] or missed["I"] or missed["Qrob"])
        duplicate = score(
            r, dict(phy, duplicate="earlier", export="duplicate:earlier"), geo, 0.8
        )
        self.assertFalse(duplicate["T0"] or duplicate["T"])
        self.assertTrue(duplicate["eligible"])

    def test_different_views_and_boundary(self):
        """Check view disagreement and boundary conditions."""
        x = record()
        self.assertEqual(thresholds(dict(x, ed=0.0)), (False, False))
        self.assertEqual(thresholds(dict(x, ed=-0.025, fmax=0.05)), (True, True))
        self.assertEqual(thresholds(dict(x, fmax=0.05001)), (True, False))
        semi = {"label": "TSM", "p": {"TI_or_TCI": 0.02, "TSM": 0.93, "trivial": 0.05}}
        mixed = score(dict(x, primitive=semi), measure(), geometry(), 0.91)
        self.assertTrue(mixed["I"] and mixed["TI_fill"])
        self.assertFalse(mixed["TI_I"] or mixed["Q"])
        miss = score(
            dict(x, valid=False),
            {"export": "official_invalid", "framework": None, "duplicate": None},
            None,
            None,
        )
        self.assertEqual(miss["F"], 1)
        self.assertFalse(any(miss[k] for k in FUNNEL))

    def test_first_fit_uses_representatives(self):
        """Match against the original representative in insertion order."""
        ids = ("a", "b", "c")
        data = {k: record(k, i) for i, k in enumerate(ids)}
        phy = {k: measure() for k in ids}
        geom = {"a": geometry(), "b": geometry(["a"]), "c": geometry(["b"])}
        geom["c"]["wide"]["panel"] = "other"
        result = settle(data, phy, geom, {k: 0.4 for k in ids})
        self.assertEqual([r["K0"] for r in result], [True, False, True])
        self.assertEqual([r["K_B"] for r in result], [True, False, True])
        self.assertEqual([r["K_wide"] for r in result], [True, False, False])
        self.assertTrue(result[2]["K0_wide_root"])

    def test_pressure_competitors_include_misses(self):
        """Keep missed candidates in the pressure comparison."""
        pure = {(("Na", 1.0),): 0.0, (("Cl", 1.0),): 0.0}
        key = (("Cl", 0.5), ("Na", 0.5))
        first = {"id": "1", "energy": -0.02, "key": key, "eligible": True}
        second = {"id": "2", "energy": -0.08, "key": key, "eligible": False}
        with patch.object(blind_physics, "MINIMA", pure, create=True):

            def distance(rows, shift):
                """Mock the energy distance for a specified shift."""
                [(k, v, delta)] = list(strain_values(rows, shift))
                self.assertEqual(k, "1")
                self.assertLess(delta, 1e-7)
                return v

            self.assertAlmostEqual(distance([first], 0.0), 0.0)
            self.assertAlmostEqual(distance([first], 0.025), 0.005)
            self.assertAlmostEqual(distance([first, second], 0.025), 0.06)
            target = {**first, "valid": True, "pool": "fixed"}
            across = {
                "1": ("fixed", key, -0.02),
                "2": ("fixed", key, -0.08),
                "3": ("dynamic_1", key, -0.12),
                "4": ("smoke", key, -3.5),
            }
            large = blind_physics.broader([target], across)["1"]
            self.assertAlmostEqual(large["cross_objective_shift"], 0.06)
            self.assertAlmostEqual(large["global_shift"], 0.10)

    def test_purge_by_whole_family_both_directions(self):
        """Remove entire families for either match direction."""
        same = erase(CELL)
        cells = {"a": same, "b": same, "c": same, "d": same, "e": same}
        split = {
            "groups": {"a": "g1", "b": "g1", "c": "g2", "d": "g3", "e": "g4"},
            "membership": {
                "a": "training",
                "b": "training",
                "c": "calibration",
                "d": "validation",
                "e": "blocked",
            },
        }
        with patch("crystal_editor.physics.blind_groups.exclude", side_effect=[{"c"}, {"d"}]) as check:
            v = purge(cells, split, {"x": same}, {"a"})
            self.assertEqual(v["removed"], ["g1", "g2", "g3"])
            self.assertEqual(v["retained"], 0)
            self.assertEqual(set(check.call_args_list[0].args[0]), {"c", "d"})
            self.assertEqual(set(check.call_args_list[1].args[1]), {"d"})
            self.assertEqual(check.call_args_list[1].args[2], True)


if __name__ == "__main__":
    unittest.main()
