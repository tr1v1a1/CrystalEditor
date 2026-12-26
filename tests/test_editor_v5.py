"""Synthetic structures, mock API and static profiles. No search archives or live calls."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from crystal_editor.agent.editor_engine import read
from crystal_editor.llm.editor_budget import invoice
from crystal_editor.llm.editor_protocol import dump, open_cells
from crystal_editor.llm.v5_cost import MODEL, Ledger, breaker, spec
from crystal_editor.llm.v5_protocol import Thread, extend, initial, start
from crystal_editor.memory.v3_select import Quota
from crystal_editor.physics.v5_metrics import decision
from crystal_editor.physics.v5_scope import RUN, STAGES, boundary, budget, verify
from crystal_editor.tools.v5_program import (
    FORMAT,
    execute,
    measure,
    new_cell,
    parse,
    pool,
    problem,
    row_card,
    skip_review,
)
from test_editor import CELL, PRED, PROF, XYZ, install_fixture


# ===========================================================
#                 Draft & Measurement Fixtures
# ===========================================================
N = "N lat 3.55,3.55,3.55,90,90,90;site Na 0,0,0;site Cl .5,.5,.5"
PROFILE = dict(PROF, saved=PRED, xyz=XYZ)
OWNER = "p00000_general_low"
TASK = {
    "owner": OWNER,
    "root_load": 0,
    "scene": "C",
    "wave": 1,
    "max_new": 3,
    "objective": "general",
    "id": "t",
}


def item(p):
    """Attach a short prediction to an edit program."""
    return {"p": p, "why": "Larger ion relieves compression"}


def fake(
    prompt, route, limit, timeout, *, idempotency, expected, text_format, paired_effort
):
    """Return a synthetic response with usage details."""
    assert (
        route == "responses" and timeout == 180 and expected == (MODEL, paired_effort)
    )
    assert idempotency and limit >= 2048
    before = prompt[-1]["content"][0]["text"]
    if text_format == FORMAT:
        edits = (
            [item("1 R set 0 Rb")]
            if json.loads(before)[0] == "REVIEW"
            else [item("R set 0 K")] + [item("R no 0")] * 9
        )
    else:
        edits = ["R set 0 K"] + ["R no 0"] * 9
    total = 2050 + 200 * (len(prompt) - 2)
    cached = total - 400
    details = {
        "cached_tokens": cached,
        "cache_write_tokens": 400,
        "cache_write_tokens_details": {"ttl_30m_tokens": 400, "ttl_12h_tokens": 0},
    }
    return {
        "usage": {
            "input_tokens": total,
            "output_tokens": 220,
            "total_tokens": total + 220,
            "input_tokens_details": details,
            "output_tokens_details": {"reasoning_tokens": 20},
        },
        "time": time.time(),
        "seconds": 1,
        "effort": paired_effort,
        "http": 200,
        "served": MODEL,
        "status": "completed",
        "text": dump({"edits": edits}),
        "incomplete": False,
    }


def fake_row():
    """Build a ledger row from a mock response."""
    args = {
        "idempotency": "test",
        "expected": (MODEL, "low"),
        "text_format": FORMAT,
        "paired_effort": "low",
    }
    r = fake(extend(start(), ["DRAFT"]), "responses", 3200, 180, **args)
    return {"bill": invoice(r), "parent_tokens": 1900, "interval": 1, "kind": "draft"}


class Packets:
    """Provide static observations for synthetic cells."""

    used = frozenset()

    def run(self, folder, kind, rows):
        """Return one observation per submitted identifier."""
        assert kind == "parents" and len(rows) <= 80
        return [dict(PROF, saved=PRED, id=r["id"]) for r in rows]


# ===========================================================
#                    Program & Review Tests
# ===========================================================
class Programs(unittest.TestCase):
    """Check cell literals, revision cards and conversation history."""

    @classmethod
    def setUpClass(cls):
        """Install the synthetic MP index."""
        install_fixture()

    def test_full_cell_geometry(self):
        """Validate explicitly authored lattice and site geometry."""
        c, code, trace = execute(N, open_cells({"R": XYZ}))
        self.assertEqual(code, ["N", N[2:]])
        self.assertEqual(c.composition.reduced_formula, "NaCl")
        self.assertEqual(trace["origins"], [None, None])
        for bad in (
            N.replace(".5,.5,.5", "0,0,0"),
            N.replace("90,90,90", "10,15,160"),
            N.replace("site Cl", "site Xx"),
            N + ";vac 0",
            N.replace(".5,.5,.5", "1,0,0"),
            N.replace("3.55", "nan"),
            N.replace("Cl", "Na"),
            N + ";site K 0,0,0" * 31,
            N.replace("3.55", "55.5"),
            N.replace("3.55", "3/5"),
        ):
            with self.assertRaises(ValueError):
                new_cell(bad[2:])

    def test_n_quota_and_instruments(self):
        """Enforce the new-cell quota and inspect accepted programs."""

        def batch(objective="general", **kwargs):
            """Measure the fixture under a chosen objective."""
            return measure(
                {i: item(N) for i in range(4)},
                {"R": XYZ},
                dict(TASK, objective=objective),
                Quota(),
                **kwargs,
            )

        p = batch()
        self.assertEqual(sum("xyz" in x for x in p), 3)
        self.assertEqual(p[3]["error"], "new-cell quota")
        self.assertEqual(len(p[0]["card"]), 6)
        self.assertGreater(p[0]["mp_count"], 0)
        self.assertTrue(p[0]["mp_known"])
        self.assertGreater(len(batch("ti_focused")[0]["card"]), 6)
        self.assertTrue(all("error" in x for x in batch(origin="reserve")))
        patch_rows = batch(origin="patch", protected=[0, 1, 4])
        self.assertEqual(sum("xyz" in x for x in patch_rows), 2)
        self.assertTrue(
            "why length"
            in measure({0: {"p": N, "why": "x " * 16}}, {"R": XYZ}, TASK, Quota())[0][
                "error"
            ]
        )

    def test_schema(self):
        """Reject malformed edit objects and slot indices."""
        self.assertEqual(parse('{"edits":[]}', True), {})
        self.assertEqual(parse(dump({"edits": [item("3 " + N)]}), True), {3: item(N)})
        for x in ([], [N] * 10, [{"p": N}] * 10, [dict(item(N), gap=1)] * 10):
            with self.assertRaises(ValueError):
                parse(dump({"edits": x}))
        with self.assertRaises(ValueError):
            parse(dump({"edits": [item("3 " + N)] * 2}), True)

    def test_review_observations_and_no_invention(self):
        """Expose measured feedback without fabricating edits."""
        batch = measure(
            {0: item("R set 0 K"), 1: item("F1 set 0 Rb")}, {"R": XYZ}, TASK, Quota()
        )
        p = batch[0]
        p.update(static=PROFILE, mp_known=False, mp_count=0)
        self.assertEqual(row_card(p)[:8], ["KCl", -50, 1, "III", 94, 1, 0, ""])
        self.assertEqual(row_card(batch[1]), [None, "unknown handle"])
        self.assertEqual(pool(batch, [dict(batch[1], slot=0)]), batch)
        self.assertTrue(skip_review([p] * 10))
        self.assertFalse(skip_review([p] * 9 + batch[1:]))
        p["mp_known"] = True
        self.assertEqual(problem(p), "MP")
        self.assertFalse(skip_review([p] * 10))

    def test_complete_lineage_and_failures(self):
        """Keep sibling handles and failed results in dispatch order."""
        thread = Thread(OWNER, PROFILE)
        good = dict(
            PROFILE,
            valid=True,
            final=CELL.as_dict(),
            fmax=0.04,
            mixture=[{"phase": "NaCl", "weight": 1}],
            quality={"force": True},
        )
        p = {"slot": 2, "xyz": XYZ, "static": dict(PROFILE, ed=0.025)}
        b = dict(
            TASK,
            choices=[0, 1, 2],
            formals=[good, {"valid": False, "failure": "unstable"}, good],
            proposals=[p] * 3,
            reviewed=True,
            original=[],
            patch=[],
        )
        thread.complete(b)
        self.assertEqual(set(thread.cells), {"R", "F1", "F3"})
        payload = thread.draft(dict(TASK, wave=2), Quota())[-1]
        self.assertEqual(payload["children"][0][3:6], [-75, 40, [["NaCl", 1000]]])
        self.assertEqual(payload["children"][1][-1], "unstable")
        self.assertEqual(len(payload["used"]), 3)
        self.assertEqual(execute("F3 set 0 K", open_cells(thread.cells))[1][0], "F3")
        with self.assertRaises(ValueError):
            thread.draft(dict(TASK, owner="other", wave=2), Quota())
        thread.complete(dict(b, wave=2, choices=[0], formals=[good]))
        self.assertEqual(set(thread.cells), {"R", "F1", "F3", "F4"})


# ===========================================================
#                   Ledger & Isolation Tests
# ===========================================================
class Controls(unittest.TestCase):
    """Check cost limits, cache integrity and isolation."""

    def test_ledger_caps_and_holds(self):
        """Account for unsettled reservations at the spending limit."""
        self.assertEqual(budget(3, [1500000, 5000000, 5000000]), 16500000)
        self.assertEqual(budget(3, [1000000, 3000000, 3000000]), 18000000)
        with self.assertRaises(ValueError):
            budget(1, [1500001])
        with self.assertRaises(ValueError):
            budget(2, [1])

        def missing(*args, **kwargs):
            """Return a response missing required receipt information."""
            row = fake(*args, **kwargs)
            del row["usage"]
            return row

        prompt = extend(start(), initial(PROFILE, TASK))
        for cap, provider, expected in [
            (1, None, "dollar cap"),
            (1500000, missing, "missing or invalid billing"),
        ]:
            with tempfile.TemporaryDirectory() as d, patch("crystal_editor.llm.v5_cost.note"):
                root = Path(d)
                meter = Ledger(root, cap, provider=provider)
                with self.assertRaisesRegex(RuntimeError, expected):
                    asyncio.run(meter.ask(OWNER, 1, "draft", prompt, FORMAT))
                cost = read(root / "cost.json")
                self.assertEqual(cost["failure"], expected)
                self.assertEqual(bool(cost["held_micro_usd"]), cap > 1)
                with self.assertRaises(RuntimeError):
                    Ledger(root, cap, provider=fake)

    def test_prefix_exactness_and_ownership(self):
        """Detect modified prefixes and cross-thread reuse."""
        prompt = extend(start(), initial(PROFILE, TASK))
        parent = dict(
            spec(OWNER, 1, "draft", prompt, FORMAT, None),
            key="prior",
            response={"text": "  exact\n"},
            bill={"input": 2300},
        )
        extended = extend(
            prompt + [{"role": "assistant", "content": "  exact\n"}], ["REVIEW", []]
        )
        self.assertEqual(
            spec(OWNER, 1, "review", extended, FORMAT, parent)["parent_tokens"], 2300
        )
        bad = copy.deepcopy(extended)
        bad[2]["content"] = "exact"
        for owner, msg in (
            (OWNER, bad),
            (OWNER.replace("low", "medium"), extended),
            (OWNER.replace("p00000", "p00001"), extended),
        ):
            with self.assertRaises(ValueError):
                spec(owner, 1, "review", msg, FORMAT, parent)
        with self.assertRaises(ValueError):
            spec(OWNER, 2, "draft", prompt, FORMAT, None)

    def test_firewall(self):
        """Block access to post-search data."""
        root = RUN.parent / "runs" / "editor_v5_test"
        hook = boundary(root)
        rules = RUN / "src/crystal_editor/baselines/rules.py"
        self.assertTrue(rules.is_file())
        hook("open", [root / "search/profiles/p30000.json.gz"])
        for p in (
            STAGES[1] / "search/x",
            root / "blind/x",
            root / "tables/seats.csv",
            rules,
            "data/baseline.json",
            "data/crystals.js",
            "gap_model_v2.pkl",
            "excluded_formulas.json",
            "band_gap_processed_5000.csv",
            "experiments/old/search/x",
        ):
            with self.assertRaises(PermissionError):
                hook("open", [p])
        for k in (
            "hit",
            "invest",
            "novelty",
            "possible_strict",
            "sun",
            "G_eval",
            "T_fresh",
            "source_id",
        ):
            with self.assertRaises(ValueError):
                verify({"formals": [{"nested": {k: 1}}]})

    def test_cache_circuit_and_effort(self):
        """Check cache stop conditions and effort identity."""
        bad = fake_row()
        self.assertIsNone(breaker([bad] * 4))
        self.assertIn("five", breaker([bad] * 5))
        cold = dict(bad, parent_tokens=0, bill=dict(bad["bill"], cached=0))
        self.assertIsNone(breaker([cold] * 50))
        self.assertIn("rolling", breaker([cold] * 51))
        good = dict(bad, parent_tokens=1800)
        self.assertIsNone(breaker([bad] * 4 + [good] + [bad] * 4))
        low = {"avg_usd": 1, "H": 2, "truncations": 0, "p95": 5}
        self.assertTrue(
            all(decision(low, dict(low, p95=10, avg_usd=1.6), 1.6).values())
        )
        self.assertFalse(all(decision(low, low, 1.61).values()))
        self.assertFalse(all(decision(low, dict(low, H=1), 1).values()))
