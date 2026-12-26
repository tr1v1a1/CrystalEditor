"""Small integration tests for v4 and v5 allocation, with no model or physical workers."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from pymatgen.core import Structure

from crystal_editor.agent.v5_control import Reference, Track
from crystal_editor.llm.editor_protocol import dump
from test_editor import install_fixture
from test_editor_v5 import OWNER, PROFILE, TASK, Packets, item


# ===========================================================
#                    Request Replay Fixture
# ===========================================================
class MockLedger:
    """Replay requests through an in-memory ledger."""

    audit = False

    def __init__(self):
        """Initialize the synthetic request log."""
        self.calls = []

    async def ask(self, owner, wave, kind, prompt, fmt, parent=None):
        """Return a recorded response for the given request kind."""
        self.calls.append((owner, wave, kind))
        edits = ["R set 0 K"] * 10
        if kind.startswith("reserve"):
            edits = ["R set 0 Rb"] * 10
        return {
            "owner": owner,
            "prompt": prompt,
            "response": {"text": dump({"edits": edits})},
            "bill": {},
        }


# ===========================================================
#                    Wave Controller Tests
# ===========================================================
class Controllers(unittest.TestCase):
    """Test independent reconstruction and multiwave dispatch."""

    def test_independent_reconstruction_of_ordered_cell(self):
        """Reconstruct a submitted cell in its original site order."""
        from crystal_editor.physics.blind_physics import rebuild_new_cell
        from crystal_editor.tools.v5_program import new_cell
        from test_editor_v5 import N

        self.assertEqual(new_cell(N[2:]), rebuild_new_cell(N[2:]))
        with self.assertRaises(AssertionError):
            rebuild_new_cell(N[2:].replace("site", "vac"))

    def test_two_wave_dispatch_and_all_children(self):
        """Retain every dispatched child across both waves."""

        class Author:
            """Supply model replies for both waves."""

            audit = False

            async def ask(self, owner, wave, kind, prompt, fmt, parent=None):
                """Return edits tagged with their owning thread."""
                lines = [
                    "R set 0 " + s
                    for s in [
                        "Sr",
                        "Ca",
                        "Zn",
                        "Pb",
                        "Ti",
                        "Te",
                        "Ba",
                        "Mg",
                        "Ge",
                        "Bi",
                    ]
                ]
                if wave == 2:
                    source = "F1" if owner.endswith("v4") else "F2"
                    lines = [
                        source + " tile 0;set 0 " + s
                        for s in [
                            "Rb",
                            "Sn",
                            "Y",
                            "Br",
                            "Cu",
                            "Ag",
                            "Hg",
                            "Al",
                            "Se",
                            "Sb",
                        ]
                    ]
                if not owner.endswith("v4"):
                    lines = [item(x) for x in lines]
                    if kind == "review":
                        lines = []
                    elif wave == 2:
                        observation = json.loads(prompt[-1]["content"][0]["text"])[-1]
                        assert [p[0] for p in observation["children"]] == ["F1", "F2"]
                        assert set(observation["used"]) == {"R", "F1", "F2"}
                return {
                    "owner": owner,
                    "prompt": prompt,
                    "response": {"text": dump({"edits": lines})},
                    "bill": {},
                }

        class Physics:
            """Supply ordered measurement packets."""

            host = "mock"
            vm = True

            def run(self, folder, kind, items):
                """Return the expected synthetic observations."""
                if kind == "parents":
                    return [dict(PROFILE, id=p["id"], ed=0.010) for p in items]
                assert kind == "v3_formal"
                return [
                    dict(
                        PROFILE,
                        id=p["id"],
                        valid=True,
                        final=Structure(*p["xyz"]).as_dict(),
                        fmax=0.02,
                        mixture=[{"phase": "NaCl", "weight": 1}],
                        quality={"force": True},
                    )
                    for p in items
                ]

        install_fixture()
        panel = [{"id": "p00000", "scene": "C"}]
        profile = {"p00000": dict(PROFILE, id="p00000")}
        with tempfile.TemporaryDirectory() as d:
            for arm in ("v4_clean", "v5_react"):
                track = Track(arm, "low", Path(d), panel, profile, Author(), Physics())
                for wave in (1, 2):
                    group = asyncio.run(track.wave(wave, 2))
                    self.assertEqual(group[0]["k"], 2)
                    self.assertEqual(group[0]["order"], [0, 1])
                if not track.base:
                    self.assertEqual(track.threads[OWNER].count, 4)
                    self.assertEqual(
                        set(track.threads[OWNER].cells), {"R", "F1", "F2", "F3", "F4"}
                    )

    def test_reference_reserve_request_is_reused_within_owner(self):
        """Reuse a reserve only within its owner thread."""
        ledger = MockLedger()
        cache = {}
        for wave in (1, 2):
            task = dict(TASK, root="p00000", owner="p00000_general_v4", wave=wave)
            ref = Reference(ledger, task, cache)
            asyncio.run(
                ref.ask(Path("requests/reserves/p00000_0.json.gz"), ["same"], "reserve")
            )
        self.assertEqual(len(ledger.calls), 1)
        with self.assertRaises(AssertionError):
            asyncio.run(
                ref.ask(
                    Path("requests/reserves/p00000_0.json.gz"), ["mutated"], "reserve"
                )
            )
        with self.assertRaises(AssertionError):
            asyncio.run(
                ref.ask(Path("requests/reserves/p00001_0.json.gz"), ["same"], "reserve")
            )

    def test_no_colliding_threads(self):
        """Check that request owners stay distinct."""
        panel = [{"id": "p00000", "scene": "C"}]
        profiles = {"p00000": PROFILE}
        with tempfile.TemporaryDirectory() as d:
            base = Track(
                "v4_clean", "medium", Path(d), panel, profiles, MockLedger(), Packets()
            )
            test = Track(
                "v5_react", "low", Path(d), panel, profiles, MockLedger(), Packets()
            )
            self.assertNotEqual(base.plan(1)[0]["owner"], test.plan(1)[0]["owner"])
            self.assertEqual(list(test.threads), [OWNER])
            self.assertFalse(base.threads)
            self.assertIsNot(base.quota, test.quota)
            self.assertIsNot(base.cache, test.cache)
