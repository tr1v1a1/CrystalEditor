"""Fusion tests use synthetic physics and the actual ledger request validator."""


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

from crystal_editor.agent.v6_engine import FusionTrack
from crystal_editor.agent.v6_policy import (
    DEFAULT_RULE,
    Lineage,
    lineage,
    review,
    signals,
)
from crystal_editor.baselines.v6_sim import choose, estimate
from crystal_editor.llm import editor_protocol
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v5_cost import spec
from crystal_editor.llm.v5_protocol import FUSION_HEADER
from crystal_editor.llm.v6_meter import exposed
from crystal_editor.physics.v5_scope import AREA, STAGES, boundary
from test_editor import install_fixture
from test_editor_v5 import PROFILE, item


# ===========================================================
#                   Panel & Service Fixtures
# ===========================================================
ROOT = "p40001"
PANEL = [{"id": ROOT, "scene": "A"}]


def slot(ed, **kw):
    """Build a measured draft slot at the specified energy."""
    return {
        "mp_known": False,
        "repeated": False,
        "redispatch": False,
        "static": dict(PROFILE, ed=ed),
        **kw,
    }


class Author:
    """Record synthetic requests with real prefix validation."""

    audit = False

    def __init__(self):
        """Start an empty history of model requests."""
        self.calls = []

    async def ask(self, owner, wave, kind, prompt, fmt, parent):
        """Validate the request and return a synthetic model response."""
        request = spec(owner, wave, kind, prompt, fmt, parent)
        if self.calls:
            assert parent is self.calls[-1]
            expected = parent["prompt"] + [
                {"role": "assistant", "content": parent["response"]["text"]}
            ]
            assert dump(prompt[:-1]).encode() == dump(expected).encode()
        else:
            assert parent is None
        symbols = (
            "Sr Ca Zn Pb Ti Te Ba Mg Ge Bi",
            "Li K Y Sc Sn Si Fe La Zr Pd",
            "Cs In Tl Sb Ir Cu Au Ag Co Ga",
        )[wave - 1]
        edits = (
            [item("R set 0 " + s) for s in symbols.split()]
            if kind == "draft"
            else [item("0 R set 0 Rb"), item("1 R set 0 Cd")]
        )
        request.update(
            key=str(len(self.calls)),
            response={"text": dump({"edits": edits})},
            bill={"input": 100},
        )
        self.calls.append(request)
        return request


class Tape:
    """Replay fast and slow physics observations."""

    host = "mock"
    vm = True

    def __init__(self, slow):
        """Configure the measurement sequence for this policy."""
        self.slow = slow
        self.statics = []

    def run(self, folder, kind, items):
        """Deliver static or relaxed observations in packet order."""
        if kind == "parents":
            ids = [x["id"] for x in items]
            self.statics.append(ids)
            return [
                dict(
                    PROFILE,
                    id=k,
                    ed=0.04
                    if any(f"_{w}_draft_" in k for w in self.slow)
                    else (-0.024 if k.endswith("_draft_0") else 0.012),
                )
                for k in ids
            ]
        assert kind == "v3_formal"
        return [
            dict(
                PROFILE,
                id=x["id"],
                valid=True,
                quality={"force": True},
                fmax=0.02,
                final=Structure(*x["xyz"]).as_dict(),
                mixture=[],
            )
            for x in items
        ]


# ===========================================================
#                 Review Policy & Timing Tests
# ===========================================================
class Fusion(unittest.TestCase):
    """Check fusion policy decisions and counterfactual accounting."""

    @classmethod
    def setUpClass(cls):
        """Install the synthetic MP index."""
        install_fixture()

    def test_rules_and_boundaries(self):
        """Exercise every review policy at its thresholds."""
        bad = [
            {"error": "failed"},
            slot(-0.1, repeated=True),
            slot(-0.1, mp_known=True),
            slot(-0.1, redispatch=True),
        ]
        self.assertEqual(signals(bad), (0, 0))
        good = Lineage(True, False)
        rich = [slot(0.005), *bad]
        self.assertFalse(review("A", 2, 2, good, rich))
        self.assertTrue(review("A", 2, 3, good, rich))
        self.assertFalse(review("A", 1, 0, good, [slot(0.025)] * 2))
        self.assertTrue(review("A", 1, 0, good, [slot(0.00501)]))
        self.assertFalse(review("B", 1, 0, Lineage(), rich))
        self.assertFalse(review("B", 2, 2, good, rich))
        for state in (Lineage(), Lineage(True, True)):
            self.assertTrue(review("B", 2, 2, state, rich))
        self.assertFalse(review("C", 2, 3, good, [slot(0.025)]))
        self.assertTrue(review("C", 2, 4, good, rich))
        self.assertTrue(review("C", 2, 0, good, bad))
        self.assertTrue(review("deep_react", 1, 0, good, rich))
        self.assertFalse(review("deep_react", 1, 0, good, [slot(0.005)] * 10))
        self.assertFalse(review("fast_only", 1, 0, good, bad))

    def test_search_boundary_and_previous_wave_only(self):
        """Exclude post-search labels and current-wave outcomes."""
        child = dict(PROFILE, valid=True, ed=-0.020)
        b = {"wave": 1, "root": ROOT, "formals": [child]}
        self.assertEqual(lineage(2, [b]), Lineage(True, False))
        self.assertFalse(lineage(3, [b]).deep)
        with self.assertRaises(ValueError):
            lineage(1, [b])
        with self.assertRaises(ValueError):
            lineage(2, [b, dict(b, root="another")])
        check = boundary(AREA / "editor_v6_test")
        for path in (
            STAGES[3] / "cost.json",
            STAGES[2] / "sealed.json",
            AREA / "editor_v6_test/blind/settled.json.gz",
        ):
            with self.assertRaises(PermissionError):
                check("open", [path])
        with tempfile.TemporaryDirectory() as temp:
            for forbidden in ("G_eval", "label_5000", "T_fresh", "gap"):
                with self.assertRaises(ValueError):
                    FusionTrack(
                        Path(temp) / "editor_v6_tmp",
                        PANEL,
                        {ROOT: {forbidden: 0}},
                        Author(),
                        Tape([]),
                    )

    def exercise(self, slow, policy="adaptive", waves=2, rich=False):
        """Run a synthetic sequence of policy decisions."""
        api = Author()
        tape = Tape([] if rich else slow)

        async def run(track):
            """Drive the requested number of synthetic waves."""
            for w in range(1, waves + 1):
                await track.wave(w, 2 if w <= 2 else 1, active=1)

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(editor_protocol.MP, "inspect", return_value={"entries": 0}),
        ):
            root = Path(temp) / "editor_v6_tmp"
            track = FusionTrack(
                root,
                PANEL,
                {ROOT: PROFILE},
                api,
                tape,
                gear_policy=policy,
                guidance=True,
            )
            track.window_s = 0
            asyncio.run(run(track))
            self.assertEqual(len(track.history), waves)
            for r in api.calls:
                self.assertEqual(r["prompt"][0]["content"][0]["text"], FUSION_HEADER)
                for msg in r["prompt"]:
                    if msg["role"] != "assistant":
                        self.assertEqual(
                            msg["content"][-1]["prompt_cache_breakpoint"],
                            {"mode": "explicit"},
                        )
            for b in track.history:
                self.assertEqual(b["k"], 2 if b["wave"] <= 2 else 1)
                self.assertTrue(all(n < 5 for n in b["prior_counts"]))
                self.assertEqual(b["reviewed"], b["wave"] in slow)
                if b["wave"] not in slow:
                    self.assertFalse(b["patch"])
                    self.assertFalse(
                        any(
                            f"_{b['wave']}_patch_" in k
                            for ids in tape.statics
                            for k in ids
                        )
                    )
            return track, api, tape

    def test_fast_to_slow_slow_to_fast_fast_to_fast(self):
        """Cover switches between fast and slow review."""
        for seq in ([2], [1], []):
            with self.subTest(seq=seq):
                track, api, tape = self.exercise(seq)
                self.assertEqual(track.rule, DEFAULT_RULE)
                self.assertEqual(len(api.calls), 2 + len(seq))
                self.assertEqual(len(tape.statics), 2 + len(seq))
                req = next(
                    r for r in api.calls if r["kind"] == "draft" and r["wave"] == 2
                )
                payload = json.loads(req["prompt"][-1]["content"][0]["text"])[-1]
                self.assertEqual(set(payload["used"]), {"R", "F1", "F2"})
                self.assertEqual(len(payload["static"]), 2)
                if 1 not in seq:
                    self.assertTrue(
                        all(len(card) == 5 for _, card in payload["static"])
                    )
                    self.assertEqual(
                        {c[0] for c in payload["static"]},
                        {c[1] for c in payload["children"]},
                    )
                self.assertIn("focus", payload)

    def test_saturation_lock_and_fast_override(self):
        """Check saturation, locked slots and explicit fast mode."""
        track, api, tape = self.exercise([3], waves=3, rich=True)
        self.assertEqual(track.history[-1]["root_load"], 4)
        self.assertEqual(len(api.calls), 4)
        self.assertEqual(len(tape.statics), 4)
        row = track.history[-1]
        self.assertEqual(row["locked"], [0])
        self.assertEqual(row["patch"][0]["error"], "protected slot")
        self.assertEqual(row["proposals"][0]["origin"], "draft")
        self.assertEqual(row["prior_counts"], [4])
        self.assertEqual(row["order"], [0])
        _, _, fast = self.exercise([], policy="fast_only", waves=3)
        self.assertEqual(len(fast.statics), 3)
        full, _, _ = self.exercise([1], policy="A", waves=1)
        self.assertFalse(full.history[0]["locked"])

    def test_wave_policy_is_uniform_even_for_failed_or_saturated_drafts(self):
        """Apply wave presets even to failed and saturated drafts."""
        for name, slow in (("wave_w23", (2, 3)), ("wave_w2", (2,)), ("wave_w3", (3,))):
            for wave in (1, 2, 3):
                for used, original in (
                    (0, [slot(-0.03)] * 10),
                    (5, [{"error": "bad"}] * 10),
                ):
                    self.assertEqual(
                        review(name, wave, used, None, original), wave in slow
                    )

    def test_wave_presets_preserve_first_draft_and_skip_first_patch_rpc(self):
        """Keep the initial draft and skip the first review request."""
        for name, slow in (("wave_w23", [2, 3]), ("wave_w2", [2]), ("wave_w3", [3])):
            with self.subTest(name=name):
                track, api, tape = self.exercise(slow, name, waves=3, rich=True)
                self.assertEqual([b["gear_policy"] for b in track.history], [name] * 3)
                self.assertEqual(
                    [r["wave"] for r in api.calls if r["kind"] == "review"], slow
                )
                first, second = api.calls[:2]
                self.assertEqual(
                    [r["kind"] for r in (first, second)], ["draft", "draft"]
                )
                self.assertEqual(second["parent"], first["key"])
                prefix = [
                    *first["prompt"],
                    {"role": "assistant", "content": first["response"]["text"]},
                ]
                self.assertEqual(
                    dump(second["prompt"][:-1]).encode(), dump(prefix).encode()
                )
                w1 = [ids for ids in tape.statics if any("_1_draft_" in k for k in ids)]
                self.assertEqual(len(w1), 1)
                self.assertFalse(
                    any("_1_patch_" in k for ids in tape.statics for k in ids)
                )
                self.assertTrue(
                    any(f"_{slow[0]}_patch_" in k for ids in tape.statics for k in ids)
                )

    def test_gate_ignores_post_search_data(self):
        """Ignore post-search outcomes when selecting a gear."""
        prior = Lineage(True, False)
        data = [slot(0.02), slot(0.1)]
        for rule in ("A", "B", "C"):
            expected = review(rule, 2, 1, prior, data)
            for x in data:
                x.update(T=True, G_eval=0.999, ed=-0.99, formals=[{"ed": -0.99}])
            self.assertEqual(review(rule, 2, 1, prior, data), expected)

    def test_no_invented_hits(self):
        """Exclude unsupported outcomes from measured counts."""
        rows = [
            {"candidate": "a", "origin": "draft", "scene": "C", "tier": "H"},
            {"candidate": "b", "origin": "patch", "scene": "B", "tier": "H"},
        ]
        truth = {
            "hit": {
                "T": True,
                "I": True,
                "ed": -0.03,
                "Qrob": False,
                "TI_fill": False,
                "K": False,
            }
        }
        from crystal_editor.baselines.v6_sim import flags

        bins = {
            ("B", "H"): [],
            ("*", "H"): [flags(truth["hit"]), dict.fromkeys(flags(truth["hit"]), 0)],
        }
        result = estimate(
            rows, {"b": {"xyz": []}}, truth, ({"a": "hit"}, {"[]": []}, bins)
        )
        self.assertEqual(result["measured"], 1)
        self.assertEqual(
            result["outcomes"]["T"],
            {
                "hits": 1,
                "rate": 1,
                "discount": 1.25,
                "lower": 1,
                "point": 1.5,
                "upper": 2,
            },
        )
        self.assertIsNone(rows[1]["receipt"])
        with self.assertRaises(ValueError):
            choose({"pool3": {}})

    def test_overlapping_service_is_not_wall_time(self):
        """Avoid double-counting overlapping service intervals."""
        self.assertEqual(exposed([(0, 8, 1), (2, 6, 0), (6, 10, 0.5)]), 4)
