"""The shared online and replay decision surface. No settlement imports."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from dataclasses import dataclass


# ===========================================================
#                       Review Policies
# ===========================================================
WAVE_REVIEWS = {"wave_w23": (2, 3), "wave_w2": (2,), "wave_w3": (3,)}
RULES = ("fast_only", "A", "B", "C", *WAVE_REVIEWS, "deep_react")
DEFAULT_RULE = "C"


# ===========================================================
#                Dispatched Feedback & Lineage
# ===========================================================
def dispatched_cards(cards, slots):
    """Keep the static measurements for every dispatched sibling."""
    return [[i, card[1:6]] for i, card in cards if i in slots]


@dataclass(frozen=True)
class Lineage:
    """Carry recent success and first-child status for one root."""

    deep: bool = False
    blocked: bool = False


def lineage(wave, prior):
    """Only previous visits of the same root, in dispatch rank order."""
    if not prior:
        return Lineage()
    if any(visit["wave"] >= wave for visit in prior):
        raise ValueError("current or future visit")
    if len({visit["root"] for visit in prior}) != 1:
        raise ValueError("mixed roots")

    def good(child):
        """Test the saved view and signed relaxed energy."""
        return (
            child["valid"]
            and child["ed"] <= -0.020
            and child["saved"]["label"] != "trivial"
        )

    recent = [r for b in prior if b["wave"] == wave - 1 for r in b["formals"]]
    first = next((r for b in prior for r in b["formals"]), None)
    return Lineage(any(map(good, recent)), first is None or not good(first))


# ===========================================================
#              Static Signals & Review Decisions
# ===========================================================
def signals(original):
    """A failed or ineligible tail slot contributes neither a hit nor a veto."""
    from crystal_editor.tools.v5_program import hot, problem

    eligible = [p["static"] for p in original if not problem(p)]
    return sum(map(hot, eligible)), sum(hot(r, 0.005) for r in eligible)


def review(rule, wave, used, prior, original):
    """Choose the review path using only search-time observations.

    Args:
        rule: Named review policy.
        wave: Current wave number.
        used: Number of previous framework reservations.
        prior: Earlier outcomes for the same root.
        original: Draft slots with their current static measurements.

    Returns:
        True when this visit should receive a review request.

    Raises:
        ValueError: The policy name is unknown.
    """
    # 整波策略对所有根一致生效，即使某个首稿没有可分配的槽位。
    if rule in WAVE_REVIEWS:
        return wave in WAVE_REVIEWS[rule]
    if rule == "fast_only":
        return False
    if rule == "deep_react":
        from crystal_editor.tools.v5_program import skip_review

        return not skip_review(original)
    h, h5 = signals(original)
    rich = h >= 2 or h5 >= 1
    if rule == "A":
        return used >= 3 or not rich
    if rule == "B":
        return not rich or (wave > 1 and (used >= 3 or not prior.deep or prior.blocked))
    if rule == "C":
        return used >= 4 or not h
    raise ValueError("unknown gear policy")


def tier(p, locked):
    """Classify a slot by its lock status and static energy window."""
    from crystal_editor.tools.v5_program import hot

    if p["origin"] == "draft" and p["slot"] in locked:
        return "lock"
    if hot(p["static"], 0.005):
        return "H5"
    return "H" if hot(p["static"]) else "other"
