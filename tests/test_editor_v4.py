"""Offline tests using explicit programs and synthetic cells only."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from unittest.mock import patch

from crystal_editor.llm.editor_protocol import dump, select_valid
from crystal_editor.llm.v4_protocol import clean_pool, evidence, merge, propose
from crystal_editor.memory.v3_select import Quota
from crystal_editor.memory.v4_select import allocate, schedule, score
from test_editor import PROF, XYZ, install_fixture


# ===========================================================
#                Synthetic Proposals & Requests
# ===========================================================
def proposition(i, kind="set", mp=False):
    """Build a proposal with a chosen edit and MP status."""
    return {
        "slot": i,
        "xyz": [XYZ[0], [str(i), "Cl"], XYZ[2]],
        "mp_known": mp,
        "origin": "submitted",
        "program": ["R", [[kind]]],
    }


class Mock:
    """Supply deterministic draft and revision responses."""

    def __init__(self):
        """Start an empty request log."""
        self.prompts = {}

    async def ask(self, path, msg, kind, *_):
        """Record the request and return a synthetic edit batch."""
        assert self.prompts.setdefault(path, msg) == msg
        edits = (
            []
            if kind == "R2_tools"
            else [
                "R sub Na " + e
                for e in ["K", "Li", "Rb", "Cs", "Cu", "Ag", "Au", "Al", "Ga", "In"]
            ]
        )
        return {"attempts": [{"text": dump({"edits": edits})}], "bill": {"input": 1600}}


# ===========================================================
#                 Frontier & Allocation Tests
# ===========================================================
class V4Test(unittest.TestCase):
    """Check revision merging and cross-root allocation."""

    @classmethod
    def setUpClass(cls):
        """Install the synthetic MP index."""
        install_fixture()

    def test_merge(self):
        """Check protected and replaceable proposal slots."""
        raw = [proposition(i) for i in range(10)]
        updated = proposition(11)
        updated.update(slot=3, origin="patch")
        self.assertEqual(merge(raw, [updated], {3, 8, 9}, {3}), raw)
        raw[9]["program"][1].append(["tile", 1])
        combo = merge(raw, [updated], {3}, {3})
        self.assertIn(raw[3], combo)
        self.assertIn(updated, combo)
        self.assertNotIn(raw[9], combo)
        raw[3]["mp_known"] = True
        combo = merge(raw, [updated], {3}, {3})
        self.assertNotIn(raw[3], combo)
        self.assertIn(raw[9], combo)

    def test_history(self):
        """Validate which prior observations are visible."""
        cells = {"R": XYZ}
        program = ["R", [["sub", "Na", "K"]]]
        p = select_valid(cells, [("submitted", [program])])[0][0]
        blocked = {dump(p["xyz"])}
        for origin in ("submitted", "reserves/0", "patch"):
            result, stats = clean_pool(cells, [(origin, [program])], blocked)
            self.assertFalse(result)
            self.assertEqual(stats["redispatch"], 1)

    def test_score(self):
        """Check static scores for known and new proposals."""
        b = {"scene": "A", "root_load": 4}
        trivial = dict(
            PROF,
            ed=0.026,
            saved=PROF["primitive"],
            conventional={"label": "trivial", "p": {"trivial": 1}},
        )
        v = score(b, {"mp_known": False}, trivial, False)
        self.assertFalse(v["main"])
        self.assertTrue(v["explore"])
        u = dict(PROF, saved=PROF["primitive"])
        self.assertTrue(score(b, {"mp_known": False}, u, True)["explore"])
        self.assertFalse(score(b, {"mp_known": False}, u, False)["explore"])

    def test_quota(self):
        """Enforce root and framework caps."""
        q = Quota()
        for _ in range(4):
            q.add(XYZ)
        b = {
            "seq": 0,
            "root": "one",
            "scores": [
                {"utility": [i], "explore": False, "main": True} for i in range(6)
            ],
            "proposals": [
                {"xyz": [XYZ[0], [k, "Cl"], XYZ[2]]}
                for k in ("K", "Na", "Li", "Rb", "Au", "Ag")
            ],
        }
        self.assertIsNone(allocate([b], [], q, 2))
        self.assertEqual(q.used(XYZ), 4)
        self.assertEqual(allocate([b], [], q, 1)[0]["prior_counts"], [4])
        self.assertEqual(q.used(XYZ), 5)
        self.assertIsNone(allocate([b], [], Quota(), 5))
        self.assertEqual(allocate([b], [], Quota(), 4)[0]["k"], 4)

    def test_sharing(self):
        """Check that the arms share the expected draft."""
        profile = dict(PROF, id="r00000", xyz=XYZ, saved=PROF["primitive"])
        panel = [{"id": profile["id"], "scene": "A"}]
        meter = Mock()
        q = Quota()

        def run(arm):
            """Request a synthetic proposal for one arm."""
            t = schedule(panel, {profile["id"]: profile}, [], q, arm, 1)[0]
            return asyncio.run(propose(t, profile, [], meter, Path("a"), q))

        a = run("v4_clean")
        b = run("v4_tools")
        self.assertEqual(a["versions"][0], b["versions"][0])
        self.assertEqual(len(a["proposals"]), 10)
        self.assertEqual(b["proposals"], a["proposals"])
        self.assertIn("framework_escaped", b["reports"][0]["records"][0])
        self.assertEqual(len(meter.prompts), 2)
        with patch("crystal_editor.llm.v4_protocol.evidence", return_value=([], {1, 2})):
            self.assertEqual(len(run("v4_tools")["versions"]), 1)
        rec = b["reports"][0]
        cards, risk = evidence(rec, {"load": 4, "root_load": 0}, {})
        self.assertEqual(len(risk), 10)
        self.assertEqual(len(cards[0]), 6)

    def test_frontier(self):
        """Verify frontier selection from prior waves."""
        profile = dict(PROF, id="r00000", xyz=XYZ, saved=PROF["primitive"])
        panel = [{"id": profile["id"], "scene": "C"}]
        profiles = {profile["id"]: profile}
        q = Quota()
        arm = "v4_clean"
        b = schedule(panel, profiles, [], q, arm, 1)[0]
        for _ in range(4):
            q.add(XYZ)
        s = dict(profile, quality={"ok": True}, valid=True, fmax=0.01)
        b.update(choices=[0], formals=[s], proposals=[{"xyz": XYZ, "mp_known": False}])
        self.assertTrue(schedule(panel, profiles, [b], q, arm, 2)[0]["unlocked"])
        with self.assertRaises(AssertionError):
            schedule(panel, profiles, [b], q, "v4_tools", 2)
