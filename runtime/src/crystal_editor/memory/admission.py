"""Post-seal export replay, using the reference HealthyGate and three framework caps."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
import tempfile
from collections import defaultdict
from pathlib import Path

from pymatgen.core import Structure

from crystal_editor.physics.crystal_geometry import (
    FRAMEWORK_CAP,
    IndexedTracker,
    condensed,
    make_matcher,
)


# ===========================================================
#                      Admission Records
# ===========================================================
def read(path):
    """Read a candidate structure from its JSON record."""
    return json.loads(path.read_text())


# ===========================================================
#                        Health Checks
# ===========================================================
class HealthyGate:
    """Check input and final geometries against both versions of every accepted structure."""

    def __init__(self, previous=()):
        """Index previously accepted structures by reduced formula."""
        self.seen = defaultdict(list)
        self.matcher = make_matcher()
        for row in previous:
            self.register(row)

    def register(self, item):
        """Record both input and relaxed geometries under the same candidate ID."""
        for path in (item["input_path"], item["final_path"]):
            cell = Structure.from_dict(read(Path(path)))
            self.seen[cell.composition.reduced_formula].append((item["id"], cell))

    def decide(self, outcome, item, remaining):
        """Apply validity, duplicate and remaining capacity checks in order."""
        if outcome.get("official_timeout"):
            return "official_timeout"
        if (
            outcome["status"] not in ("pass", "physical_miss")
            or (outcome.get("entry") or {}).get("official_valid") is not True
        ):
            return outcome["status"]
        for path in (item["input_path"], item["final_path"]):
            cell = Structure.from_dict(read(Path(path)))
            for accepted, other in self.seen[cell.composition.reduced_formula]:
                if self.matcher.fit(cell, other):
                    return "duplicate:" + accepted
        if remaining <= 0:
            return "healthy_over_quota"
        self.register(item)
        return "accepted"


# ===========================================================
#                        Export Replay
# ===========================================================
def decisions(candidates, pooled=False):
    """Use only the original valid/connected decision and geometric identity, no labels."""
    unique, committed = HealthyGate(), HealthyGate()
    geometries, names = {}, {}
    trackers = [IndexedTracker(geometries) for _ in range(3)]
    rows = []
    assert FRAMEWORK_CAP == 5
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "input.json", Path(tmp) / "final.json"
        for row in candidates:
            ident = row["id"]
            status = row["status"]
            data = dict(
                id=ident, connected=False, unique=status, export=status, framework=None
            )
            rows.append(data)
            if "final" not in row:
                assert status not in {"pass", "physical_miss"}
                continue
            assert status in {"pass", "physical_miss"}
            cells = [Structure(*row[key]) for key in ("input", "final")]
            if not all(condensed(c) for c in cells):
                data.update(
                    unique="reject_exploded_cell", export="reject_exploded_cell"
                )
                continue
            data["connected"] = True
            for path, cell in zip((a, b), cells, strict=True):
                path.write_text(json.dumps(cell.as_dict()))
            result = dict(entry=dict(official_valid=True), status=status)
            item = dict(id=ident, input_path=str(a), final_path=str(b))
            data["unique"] = unique.decide(result, item, len(candidates))
            if pooled:
                # 各轨已独立执行骨架配额，合并盲评时若再限五席会改变各轨的实际交付。
                data["export"] = data["unique"]
                continue
            versions = [Structure(*row["raw"]), *cells]
            blocked = [
                key
                for key, t, c in zip(
                    ("raw", "input", "final"), trackers, versions, strict=True
                )
                if t.full(c)
            ]
            if blocked:
                data.update(export="reject_framework_cap", blocked=blocked)
                continue
            data["export"] = committed.decide(result, item, len(candidates))
            if data["export"] != "accepted":
                continue
            for t, c in zip(trackers, versions, strict=True):
                key = t.add(c)
                assert t.counts[key] <= FRAMEWORK_CAP
            data["framework"] = names.setdefault(key, ident)
    return rows
