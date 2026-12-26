"""Check fixed-budget inference, paired resampling and historical overlap."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pymatgen.core import Lattice, Structure

from crystal_editor.baselines.nollm_results import inference
from crystal_editor.memory.v5_fresh import scan
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.physics.v5_blind import collect
from crystal_editor.physics.v5_final_results import (
    ARMS,
    BOOT_SEED,
    FIELDS,
    POOLS,
    SIZE,
    concentration,
    counts,
    history_flags,
    paired,
    root_table,
    static_stats,
)
from crystal_editor.tools.edits import pack
from editor_data import EXP, table
from test_editor import XYZ


# ===========================================================
#               Paired Inference & History Tests
# ===========================================================
class FinalResults(unittest.TestCase):
    """Check paired inference and historical matching."""

    def test_missing_geometries_stay_separate_from_historical_hits(self):
        """Keep missing geometries separate from verified matches."""
        rows = [
            {"id": "a", "T": True, "T_fresh": True},
            {"id": "b", "T": True, "T_fresh": False},
            {"id": "c", "T": False, "T_fresh": False},
        ]
        decisions = {
            "a": {"match": None, "same_ratio": False, "ratio_only_possible": True},
            "b": {"match": "frozen", "same_ratio": True, "ratio_only_possible": False},
        }
        history_flags(rows, decisions)
        self.assertTrue(rows[0]["T_fresh"] and rows[0]["ratio_only_possible"])
        self.assertEqual(rows[1]["historical_match"], "frozen")
        self.assertIsNone(rows[2]["same_ratio"])
        with self.assertRaises(AssertionError):
            history_flags(rows, {"a": decisions["a"]})

    def test_keep_unseated_roots_and_fixed_denominator(self):
        """Keep all roots and the planned budget denominator."""
        strata = counts(3)
        scenes = [s for s, n in strata.items() for _ in range(n)]
        panel = [{"id": str(i), "scene": scenes[i % SIZE]} for i in range(SIZE * 5)]
        paired_keys = POOLS[1:3]
        groups = {key: ARMS if key in paired_keys else ARMS[1:] for key in POOLS}
        rows = []
        for i, key in enumerate(POOLS):
            for a in groups[key]:
                for j in range(200):
                    # 40 roots get 5 seats. Keep the 8 zero-seat roots in each pool.
                    k = i * SIZE + j % 40
                    hit = (j % 40) < (4 if a == ARMS[1] else 2)
                    rows.append(
                        {
                            "id": len(rows),
                            "pool": key,
                            "root": str(k),
                            "scene": scenes[k % SIZE],
                            "arm": a,
                            "F": 1,
                            **dict.fromkeys(FIELDS, hit),
                        }
                    )
        roots = root_table(groups, panel, rows)
        self.assertEqual(len(roots), 336)
        self.assertEqual(sum(not r["F"] for r in roots), 56)
        result = paired(roots, paired_keys, strata, BOOT_SEED)
        self.assertEqual(result["roots"], 96)
        x = result["endpoints"]["T"]
        self.assertEqual(
            (x["control"], x["react"], x["control_F"], x["react_F"]), (20, 40, 400, 400)
        )
        self.assertEqual(x["delta_pp"], 5)
        self.assertEqual(x["p_two_sided"], 0.125)
        self.assertEqual(x["ties"], 92)
        self.assertEqual(result, paired(roots, paired_keys, strata, BOOT_SEED))
        y = paired(roots, [paired_keys[0]], strata, BOOT_SEED)["endpoints"]["T"]
        self.assertEqual((y["delta_pp"], y["p_two_sided"]), (5, 0.5))
        with self.assertRaises(AssertionError):
            paired(roots, paired_keys, counts(4), BOOT_SEED)

    def test_concentration_requires_fill_and_includes_boundary_values(self):
        """Apply inclusive probability thresholds only to TI_fill."""
        rows = [
            {"root": k, "G_eval": g, "TI_fill": True, "I": False}
            for k, g in [("a", 0.2), ("a", 0.5), ("a", 0.501), ("b", 0.3), ("c", 0.01)]
        ]
        summary = concentration([*rows, {"root": "c", "G_eval": 1, "TI_fill": False}])
        self.assertEqual(summary["n"], 5)
        self.assertEqual(summary["roots"], 3)
        self.assertEqual(summary["0.2"]["top_share"], 0.75)
        self.assertEqual(summary["0.5"]["by_root"], {"a": 2})
        self.assertIsNone(concentration([])["0.5"]["top_share"])

    def test_static_time_normalized_by_rows(self):
        """Normalize static timing by measured row counts."""
        a = {"static_rows": 50, "static_s": 3, "static_packets": 5, "overlap_s": 1}
        b = {"static_rows": 150, "static_s": 7, "static_packets": 5, "overlap_s": 4}
        s = static_stats([{"pipeline": [a, b]}])
        self.assertEqual(s["wire_s_per_1000"], 50)
        self.assertEqual(s["nonoverlap_s_per_1000"], 25)
        self.assertEqual(s["rows_per_packet"], 20)

    def test_inference_includes_zero_seat_roots(self):
        """Preserve roots with zero assigned seats during resampling."""
        rows = [
            {
                "pool": "pool3",
                "root": i,
                "scene": "A" if i < 22 else "B" if i < 25 else "C",
                "arm": arm,
                "F": 5 if i < 40 else 0,
                "T": int(i < 3 and arm == ARMS[1]),
            }
            for i in range(48)
            for arm in ARMS
        ]
        result = paired(
            rows,
            ["pool3"],
            {"A": 22, "B": 3, "C": 23},
            123,
            arms=ARMS,
            fields_to_test=("T",),
        )
        self.assertEqual(result["roots"], 48)
        values = result["endpoints"]["T"]
        self.assertEqual(values["ties"], 45)
        self.assertEqual(values["delta_pp"], 1.5)
        self.assertEqual(values["p_two_sided"], 0.25)

    def test_unfilled_budgets_and_measured_rates_stay_separate(self):
        """Separate planned and dispatched denominators."""
        from crystal_editor.baselines.nollm_results import METRICS, measured_contrast

        rows = [
            {
                "pool": "pool3",
                "root": i,
                "scene": "A" if i < 22 else "B" if i < 25 else "C",
                "arm": arm,
                "F": int(i < 40) * 5 - int(i == 0 and arm == ARMS[0]),
                **{key: int(i < 3) for key in METRICS},
            }
            for i in range(48)
            for arm in ARMS
        ]
        strata = {"A": 22, "B": 3, "C": 23}
        with self.assertRaises(AssertionError):
            paired(rows, ["pool3"], strata, 111, arms=ARMS, fields_to_test=METRICS)
        fixed = paired(
            rows,
            ["pool3"],
            strata,
            111,
            arms=ARMS,
            fields_to_test=METRICS,
            allow_empty=True,
        )
        self.assertEqual(fixed["endpoints"]["T"]["delta_pp"], 0)
        observed = measured_contrast(
            rows, ["pool3"], {"strata": strata, "bootstrap_seed": 111}, ARMS, fixed
        )
        self.assertAlmostEqual(
            observed["T"]["actual_delta_pp"], 100 * (3 / 200 - 3 / 199)
        )
        self.assertEqual(observed["T"]["actual_p"], 0.25)

    def test_species_sensitive_geometric_overlap_and_missing_geometry(self):
        """Match historical geometry with species information."""
        rocksalt = pack(
            Structure(
                Lattice.cubic(5.6),
                ["Na"] * 4 + ["Cl"] * 4,
                [
                    [0, 0, 0],
                    [0.5, 0.5, 0],
                    [0.5, 0, 0.5],
                    [0, 0.5, 0.5],
                    [0.5, 0.5, 0.5],
                    [0, 0, 0.5],
                    [0, 0.5, 0],
                    [0.5, 0, 0],
                ],
            )
        )
        other = [XYZ[0], ["K", "Cl"], XYZ[2]]
        permuted = [XYZ[0], XYZ[1][::-1], XYZ[2][::-1]]
        rows = [{"T": True, "id": i} for i in range(3)]
        records = {i: {"final": x} for i, x in enumerate((XYZ, rocksalt, other))}
        with patch("crystal_editor.memory.v5_fresh.note"):
            out = scan(
                rows, records, [("old", [permuted, permuted])], {ratio(other[1])}
            )
        self.assertEqual(out["species_matches"], 1)
        self.assertEqual(out["unique_cells_in_relevant_ratios"], 1)
        self.assertEqual(out["decisions"][0]["match"], "old")
        self.assertTrue(
            out["decisions"][1]["same_ratio"] and out["decisions"][1]["T_fresh"]
        )
        self.assertTrue(
            out["decisions"][2]["T_fresh"]
            and out["decisions"][2]["ratio_only_possible"]
        )

    def test_reject_unsealed_tracks(self):
        """Require a search seal before evaluation."""
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(RuntimeError):
            collect([Path(tmp)])

    def test_public_bootstraps(self):
        """Reproduce the published bootstrap results."""
        run = EXP / "editor_v5_nollm_1000f"
        rates, pairs = inference(
            table("roots", run),
            table("summary", run),
            dict(bootstrap_seed=BOOT_SEED, strata=counts(3)),
        )
        for actual, name in [(rates, "dispersion"), (pairs, "paired")]:
            for computed, expected in zip(actual, table(name, run), strict=True):
                self.assertEqual(
                    computed, {k: v for k, v in expected.items() if v is not None}
                )
