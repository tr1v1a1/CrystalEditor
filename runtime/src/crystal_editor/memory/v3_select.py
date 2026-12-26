"""Deterministic, one-arm, quota-aware general selector and adaptive frontier."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from pymatgen.core import Structure

from crystal_editor.memory.editor_select import choose
from crystal_editor.physics.crystal_geometry import IndexedTracker


# ===========================================================
#                      Track Identifiers
# ===========================================================
ARMS = ("editor_clean", "editor_rewrite", "editor_tools")


# ===========================================================
#                  Static Utility & Penalties
# ===========================================================
def confidence(s):
    """Compute the conventional nontrivial probability."""
    return 1 - s["conventional"]["p"]["trivial"]


def cost(s, known):
    """Energy first with bounded, symmetric nontrivial rewards, in eV per atom."""
    p = confidence(s)
    return (
        s["ed"]
        + 0.060 * (1 - p)
        + 0.025 * (s["conventional"]["label"] == "trivial")
        + 0.038 * (max(map(abs, s["mu"])) >= 0.1)
        + 0.053 * known
        + 0.012 * (s["conventional"]["label"] == "TI_or_TCI" and not s["filling"])
    )


def corridor(s):
    """Check the low-energy, low-moment confidence window."""
    return s["ed"] <= 0.005 and max(map(abs, s["mu"])) < 0.1 and confidence(s) >= 0.8


def penalty(n):
    """Penalize approaching the anonymous framework cap."""
    return 0.30 if n >= 5 else 0.055 if n == 4 else 0.012 if n == 3 else 0.0


# ===========================================================
#                    Framework Reservations
# ===========================================================
class Quota:
    """Count all raw dispatches with the same first-fit geometry rule as admission."""

    def __init__(self):
        """Create an empty framework reservation tracker."""
        self.tracker = IndexedTracker({})

    def used(self, xyz):
        """Look up the current usage of a packed cell."""
        key = self.tracker.identify(Structure(*xyz))
        return self.tracker.counts[key] if key is not None else 0

    def add(self, xyz):
        """Reserve one use of the proposed framework."""
        self.tracker.add(Structure(*xyz))

    def pick(self, proposals, *, full=False, objective="general"):
        """Reserve rank one before rescoring rank two, even within a single batch."""
        result = choose(proposals, objective, False, k=2)
        remaining = {i for i, r in enumerate(proposals) if "ed" in r["static"]}
        picks, loads = [], []
        for _ in range(2):
            occupancy = {i: self.used(proposals[i]["xyz"]) for i in remaining}
            safe = any(corridor(proposals[i]["static"]) for i in remaining)

            reserve_second = (
                full
                and loads == [4]
                and any(
                    occupancy[i] < 5 and proposals[i]["static"]["ed"] <= 0.025
                    for i in remaining
                )
            )

            def key(i, occupancy=occupancy, safe=safe, reserve_second=reserve_second):
                """Rank an eligible slot under the current occupancy."""
                r = proposals[i]
                s = r["static"]
                # 稳定且置信度高的候选优先，防止能量较高的提案挤占其席位。
                return (
                    reserve_second and (occupancy[i] >= 5 or s["ed"] > 0.025),
                    safe and s["ed"] > 0.025,
                    occupancy[i] >= 5,
                    cost(s, r["mp_known"])
                    + penalty(occupancy[i])
                    - (
                        0.035
                        if objective == "ti_focused" and result["scores"][i]["ready"]
                        else 0
                    ),
                    i,
                )

            idx = min(remaining, key=key)
            picks.append(idx)
            loads.append(occupancy[idx])
            self.add(proposals[idx]["xyz"])
            remaining.remove(idx)
        result.update(choice=picks[0], choices=picks, prior_counts=loads)
        result["selectors"]["corridor"] = picks[0]
        return result


# ===========================================================
#                        Child Ranking
# ===========================================================
def children(batch):
    """Flatten without modifying original batch identities or dispatch order."""
    for j, (slot, val) in enumerate(
        zip(batch["choices"], batch["formals"], strict=True)
    ):
        yield dict(
            batch,
            id=val["id"],
            rank=j + 1,
            result=val,
            choice=slot,
            seq=2 * batch["seq"] + j,
        )


def merit(state, known):
    """Select the best valid relaxed child of a visit independent of its static rank."""
    if not state["valid"]:
        return 1000.0
    return (
        cost(state, known)
        + 0.035 * (state["saved"]["label"] == "trivial")
        + 0.020 * (state["primitive"]["label"] == "trivial")
        + 0.020 * (state["fmax"] > 0.1)
    )


def best(batch):
    """Select the highest-ranked available child for continuation."""
    rows = list(children(batch))
    return min(
        rows, key=lambda r: merit(r["result"], r["proposals"][r["choice"]]["mp_known"])
    )
