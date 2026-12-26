"""Synthetic, offline boundary and accounting checks for matched controls."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import unittest
from collections import Counter
from types import SimpleNamespace

from pymatgen.core import Lattice, Structure

from crystal_editor.baselines.nollm_policy import ARMS, RULE, draft, parents
from crystal_editor.memory.v3_select import Quota
from crystal_editor.memory.v4_select import allocate
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.edits import build, pack


# ===========================================================
#                 Deterministic Control Tests
# ===========================================================
class Controls(unittest.TestCase):
    """Check proposal provenance and unfilled control seats."""

    def setUp(self):
        """Prepare an isolated control fixture."""
        self.cell = Structure(Lattice.cubic(3.7), ["Cs", "Cl"], [[0, 0, 0], [0.5] * 3])
        self.xyz = pack(self.cell)
        self.profile = {"id": "test", "xyz": self.xyz}
        self.mp = SimpleNamespace(counts=Counter())

    def test_deterministic_novel_substitutions(self):
        """Reproduce novel substitutions in the same order."""
        for arm in ARMS:
            previous = []
            ratios = {ratio(self.xyz[1])}
            for wave in (1, 2):
                t = {
                    "id": str(wave),
                    "arm": arm,
                    "wave": wave,
                    "root": "test",
                    "scene": "C",
                }
                row = draft(t, self.profile, previous, self.mp)
                self.assertEqual(row, draft(t, self.profile, previous, self.mp))
                self.assertEqual(len(row["proposals"]), 10)
                for p in row["proposals"]:
                    source, ops = p["program"]
                    self.assertEqual(source, "R")
                    if arm == RULE:
                        self.assertEqual({op[0] for op in ops}, {"set"})
                    self.assertEqual(pack(build(self.cell, ops)), p["xyz"])
                    key = ratio(p["xyz"][1])
                    self.assertNotIn(key, ratios)
                    ratios.add(key)
                previous.append(dict(row, formals=[]))

    def test_source_uses_public_relaxations_only(self):
        """Restrict parent choice to public relaxation results."""

        def child(ed, label):
            """Create a relaxed child with controlled energy and topology."""
            return {
                "ed": ed,
                "saved": {"label": label},
                "valid": True,
                "final": self.cell.as_dict(),
            }

        history = [
            {"formals": [{"valid": False}, child(-2, "trivial"), child(-1, "TSM")]},
            {"formals": [child(-1.5, "TSM"), child(-1.5, "TSM")]},
        ]
        self.assertEqual([k for k, _ in parents(self.profile, history)], ["F4", "R"])
        for banned in ("hit", "G_eval", "gap", "reference", "T_fresh", "label_5000"):
            with self.assertRaises(ValueError):
                verify([{"formals": [{banned: False}]}])

    def test_extension_only_uses_untried_substitutions(self):
        """Exclude tried substitutions from the extension."""
        for arm in ARMS:
            t = {"id": "x", "arm": arm, "wave": 3, "root": "test", "scene": "A"}
            first = draft(t, self.profile, [], self.mp)
            more = draft(
                dict(t, id="x_more"), self.profile, [], self.mp, previous=first
            )
            ratios = {
                ratio(p["xyz"][1]) for p in first["proposals"] + more["proposals"]
            }
            self.assertEqual(len(ratios), 20)
            self.assertEqual(
                {op[0] for p in more["proposals"] for op in p["program"][1]}, {"set"}
            )

    def test_unfilled_diagnostic_never_reserves_a_seat(self):
        """Keep diagnostic capacity checks free of reservations."""
        q = Quota()
        block = [
            {
                "root": "x",
                "seq": 0,
                "proposals": [{"xyz": self.xyz}],
                "scores": [
                    {"utility": [False, 1, 0.0], "main": True, "explore": False}
                ],
            }
        ]
        self.assertIsNone(allocate(block, [], q, 2))
        self.assertFalse(q.tracker.counts)
        for target in (1, 2):
            probe = allocate(block, [], q, target, inspect_partial=True)
            self.assertEqual(probe[0]["choices"], [0])
            self.assertFalse(q.tracker.counts)
        self.assertEqual(allocate(block, [], q, 1), probe)
        self.assertEqual(sum(q.tracker.counts.values()), 1)
