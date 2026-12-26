"""Synthetic pipeline, replay, budget and unequal-denominator tests. No API or cloud."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pymatgen.core import Structure

from crystal_editor.agent.editor_engine import read
from crystal_editor.agent.v5_pipeline import (
    PipelinePackets,
    PipelineTrack,
    Screens,
    WaveAPI,
)
from crystal_editor.llm import editor_protocol, v4_protocol
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v5_cost import Ledger, ceiling, throttled
from crystal_editor.llm.v5_protocol import extend, start
from crystal_editor.memory.v3_select import Quota
from crystal_editor.tools.v5_program import FORMAT, deep_slots, measure, pool
from test_editor import install_fixture
from test_editor_v5 import PROFILE, TASK, XYZ, fake, item


# ===========================================================
#                      Pipeline Fixtures
# ===========================================================
ARMS = ("v4_clean", "v5_react")
OWNER = "p20000_general_low"


def draft():
    """Construct a synthetic draft for pipeline tests."""
    return [
        "R set 0 " + s
        for s in ("Sr", "Ca", "Zn", "Pb", "Ti", "Te", "Ba", "Mg", "Ge", "Bi")
    ]


# ===========================================================
#                 Scheduling & Recovery Tests
# ===========================================================
class Controller(unittest.TestCase):
    """Check request ordering, retries and replay accounting."""

    @classmethod
    def setUpClass(cls):
        """Install the synthetic MP index."""
        install_fixture()

    def test_locked_slots_and_eight_words(self):
        """Enforce the slot locks and prediction word limit."""
        strong = {
            "slot": 0,
            "formula": "AB",
            "mp_known": False,
            "redispatch": False,
            "repeated": False,
            "static": dict(
                PROFILE,
                ed=-0.020,
                mu=[-0.0999],
                conventional={"label": "TSM", "p": {"trivial": 0.20}},
            ),
        }
        self.assertEqual(deep_slots([strong]), [0])
        for change in (
            {"ed": -0.0199999},
            {"mu": [-0.10]},
            {"conventional": {"label": "TSM", "p": {"trivial": 0.201}}},
        ):
            self.assertFalse(
                deep_slots([dict(strong, static={**strong["static"], **change})])
            )
        for flag in ["mp_known", "repeated", "redispatch"]:
            self.assertFalse(deep_slots([dict(strong, **{flag: True})]))
        other = dict(strong, formula="CD")
        self.assertIs(pool([strong], [other], locked=[0])[0], strong)
        t = dict(TASK, why_max=8, locked=[0], owner=OWNER)
        edits = {
            i: {"p": "R set 0 Sr", "why": "x " * n} for i, n in enumerate([2, 8, 9])
        }
        rows = measure(edits, {"R": XYZ}, t, Quota(), origin="patch")
        self.assertEqual(rows[0]["error"], "protected slot")
        self.assertIn("xyz", rows[1])
        self.assertEqual(rows[2]["error"], "why length")

    def test_cold_write_once_and_early_review_with_replay(self):
        """Warm the prefix once and replay early reviews."""

        class VM:
            """Return static measurements for pipeline requests."""

            name = "mock"
            counter = 0

            def call(self, kind, items):
                """Measure the submitted synthetic structures."""
                self.counter += 1
                if kind == "parents":
                    return [
                        dict(
                            PROFILE,
                            id=x["id"],
                            ed=-0.021 if x["id"].endswith("draft_0") else 0.02,
                        )
                        for x in items
                    ]
                assert kind == "v3_formal"
                return [
                    dict(
                        PROFILE,
                        id=x["id"],
                        valid=True,
                        final=Structure(*x["xyz"]).as_dict(),
                        fmax=0.02,
                        quality={"force": True},
                        mixture=[{"phase": "NaCl", "weight": 1}],
                    )
                    for x in items
                ]

        class Author:
            """Record the order of model calls."""

            def __init__(self, audit):
                """Select live simulation or receipt replay."""
                self.audit = audit
                self.warmed = False
                self.calls = []
                self.review = asyncio.Event()

            async def ask(self, owner, wave, kind, prompt, fmt, parent):
                """Record the request and provide a matching draft or review."""
                self.calls.append((owner, kind))
                if len(self.calls) == 1:
                    assert owner == OWNER and kind == "draft"
                    await asyncio.sleep(0.005)
                    self.warmed = True
                else:
                    assert self.warmed
                if kind == "draft":
                    if owner != OWNER and not self.audit:
                        await asyncio.wait_for(self.review.wait(), timeout=20)
                    edits = list(map(item, draft()))
                else:
                    assert parent and parent["owner"] == owner
                    assert json.loads(prompt[-1]["content"][0]["text"])[-1] == {
                        "locked": [0]
                    }
                    assert len(prompt) == 4
                    self.review.set()
                    edits = [item("0 R set 0 Y"), item("1 R set 0 Sn")]
                return {"owner": owner, "response": {"text": dump({"edits": edits})}}

        panel = [{"id": f"p2{i:04}", "scene": "C"} for i in range(2)]
        profiles = {p["id"]: dict(PROFILE, id=p["id"]) for p in panel}

        async def run(root, vm):
            """Drive one pipeline pass with the selected worker."""
            tape = PipelinePackets(vm, root, ARMS)
            author = Author(vm is None)
            t = PipelineTrack(
                "v5_react", "low", root, panel, profiles, author, tape, max_new=1
            )
            waves = await t.wave(1, 2, active=2)
            self.assertEqual(len(author.calls), 4)
            self.assertEqual([b["root"] for b in waves], list(profiles))
            for b in waves:
                self.assertEqual(b["locked"], [0])
                self.assertEqual(b["patch"][0]["error"], "protected slot")
                self.assertEqual(b["proposals"][0]["origin"], "draft")
                self.assertEqual(b["proposals"][1]["origin"], "patch")
            tape.finish()
            return waves

        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(editor_protocol.MP, "inspect", return_value={"entries": 0}),
        ):
            root = Path(d)
            live = asyncio.run(run(root, VM()))
            rebuilt = asyncio.run(run(root, None))
            self.assertEqual(dump(live), dump(rebuilt))
            replay = PipelinePackets(None, root, ARMS)
            first = live[0]["original"][0]
            with self.assertRaises(AssertionError):
                replay.run(
                    root / "search/v5_react",
                    "parents",
                    [{"id": first["id"], "xyz": None}],
                )

    def test_waiting_roots_fail_together(self):
        """Propagate a failed batch to waiting roots."""

        class Broken:
            """Fail the queue to exercise error propagation."""

            def run(self, *args):
                """Inject a screening failure."""
                raise OSError("fault")

            async def ask(self, *args):
                """Inject an API failure."""
                raise ValueError("failure")

        async def run():
            """Run the failure propagation check."""
            queue = Screens(Broken(), None)
            out = await asyncio.gather(
                *(queue.submit([{"id": i}]) for i in range(12)), return_exceptions=True
            )
            self.assertTrue(all(isinstance(v, (OSError, RuntimeError)) for v in out))
            async with WaveAPI(Broken(), OWNER) as group:
                vals = await asyncio.gather(
                    group.ask(OWNER, 1, "draft", [], {}),
                    group.ask("other", 1, "draft", [], {}),
                    return_exceptions=True,
                )
                self.assertIsInstance(vals[0], ValueError)
                self.assertIsInstance(vals[1], RuntimeError)

        asyncio.run(asyncio.wait_for(run(), timeout=10))

    def test_reference_reserve_limit_and_reuse(self):
        """Limit reference reserves and reuse existing receipts."""
        panel = [{"id": "p20030", "scene": "C"}]
        profiles = {"p20030": dict(PROFILE, id="p20030")}
        with tempfile.TemporaryDirectory() as d, patch("crystal_editor.llm.v5_cost.note"):
            root = Path(d)
            live = Ledger(root, 5000000, provider=fake)
            t = PipelineTrack(
                ARMS[0], "low", root, panel, profiles, live, None, max_new=1
            )
            task = t.plan(1, frontier=1)[0]
            b = asyncio.run(t.reference_draft(task, live))
            self.assertEqual(b["exhausted_reserves"], 6)
            self.assertEqual(len(b["proposals"]), 1)
            self.assertEqual(live.finish()["requests"], 7)
            m = Ledger(root, 5000000, audit=True, provider=None)
            old = PipelineTrack(
                ARMS[0], "low", root, panel, profiles, m, None, max_new=1
            )
            self.assertEqual(asyncio.run(old.reference_draft(task, m)), b)
            self.assertEqual(m.finish(), live.summary())
            self.assertEqual(m.spent, live.spent)
            old.restored = {task["id"]: dict(b, static=[PROFILE])}
            m.audit = False
            row = asyncio.run(old.reference(task, None, None))
            self.assertEqual(row["static"], [PROFILE])
            self.assertFalse(old.restored)
            self.assertEqual(m.finish(), live.summary())
            # Earlier experiments still fail closed on a short batch.
            from crystal_editor.agent.v5_control import Reference

            audit = Ledger(root, 5000000, audit=True, provider=None)
            with self.assertRaisesRegex(RuntimeError, "drafts exhausted"):
                asyncio.run(
                    v4_protocol.propose(
                        task,
                        profiles["p20030"],
                        [],
                        Reference(audit, task, {}),
                        t.folder,
                        t.quota,
                    )
                )

    def test_429_retries_reserved_once_and_replays(self):
        """Keep a single reservation across rate-limit retries."""
        calls = []

        def provider(*args, **kw):
            """Emulate a rate-limited request."""
            calls.append(kw["idempotency"])
            if len(calls) == 1:
                return {"http": 429, "text": "", "code": "rate_limit_exceeded"}
            return fake(*args, **kw)

        prompt = extend(start(OWNER), ["DRAFT"])
        cap, _ = ceiling(prompt, FORMAT, 3200)
        with tempfile.TemporaryDirectory() as d, patch("crystal_editor.llm.v5_cost.note"):
            root = Path(d)
            ledger = Ledger(root, cap, provider=provider)
            x = asyncio.run(ledger.ask(OWNER, 1, "draft", prompt, FORMAT))
            self.assertEqual(calls, [x["key"], x["key"]])
            self.assertEqual(len(x["throttles"]), 1)
            self.assertEqual(ledger.finish()["requests"], 1)
            self.assertEqual(ledger.summary()["held_micro_usd"], 0)
            replay = Ledger(root, cap, audit=True, provider=None)
            asyncio.run(replay.ask(OWNER, 1, "draft", prompt, FORMAT))
            self.assertEqual(replay.finish(), ledger.summary())
        for r in (
            {"http": 503},
            {"http": 429, "usage": {"charged": True}},
            {"http": 429, "code": "insufficient_quota"},
        ):
            self.assertFalse(throttled(r))

    def test_reservations_put_backpressure_on_parallel_calls(self):
        """Wait for outstanding charges before authorizing another request."""
        keys = []
        prompt = extend(start(OWNER), ["DRAFT"])
        reserve, _ = ceiling(prompt, FORMAT, 3200)

        def provider(*args, **kw):
            """Hold responses until the spending cap is tested."""
            current = read(root / "cost.json")
            assert current["held_micro_usd"] == reserve
            keys.append(kw["idempotency"])
            return fake(*args, **kw)

        async def run():
            """Exercise concurrent reservations."""
            m = Ledger(root, reserve + 30000, parallel=12, provider=provider)
            await asyncio.gather(
                *(
                    m.ask(owner, 1, "draft", prompt, FORMAT)
                    for owner in (OWNER, "p20001_general_low")
                )
            )
            self.assertEqual(m.finish()["held_micro_usd"], 0)

        with tempfile.TemporaryDirectory() as d, patch("crystal_editor.llm.v5_cost.note"):
            root = Path(d)
            asyncio.run(run())
            self.assertEqual(len(set(keys)), 2)
