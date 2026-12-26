"""Identical deterministic, proposal-only selection policy in every arm."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from math import isfinite


# ===========================================================
#                       Topology Labels
# ===========================================================
TI = "TI_or_TCI"


# ===========================================================
#                       Proposal Utility
# ===========================================================
def frozen(xyz, s):
    """Frozen proposal formula, including confidence and core-pair penalties."""
    pred = s["conventional"]
    # 沿用历史效用函数的运算顺序，已知集合为空且无辅助分数，避免阈值附近排序漂移。
    p = 1 - pred["p"]["trivial"]
    ed = float(s["ed"])
    base = ed
    if ed <= -0.020 and p >= 0.80:
        base -= 0.010
    if ed <= -0.030:
        base -= 0.006
    base -= 0.004
    syms = set(xyz[1])
    pair = any(g <= syms for g in ({"Zr", "Hf"}, {"Pd", "Pt"}, {"Rh", "Ir"}))
    if pair:
        base += 0.012
    base += 0.045 * max(0.0, 0.90 - p)
    base += 0.016 * (p < 0.8)
    base += 0.010 * pair
    return (
        base
        + 0.17 * (pred["label"] == "trivial")
        + 0.08 * (max(map(abs, s["mu"])) >= 0.1)
        + 0.06 * (pred["label"] == TI and not s["filling"])
    )


# ===========================================================
#                Selection & Dispatch Identity
# ===========================================================
def choose(proposals, objective, explore, *, k=None):
    """Keep the historical winner and optionally return the first k usable slots."""
    if len(proposals) != 8 or objective not in {"general", "ti_focused"}:
        raise ValueError("bad seat")
    scores = []
    for p in proposals:
        s = p["static"]
        if "ed" not in s:
            scores.append({"usable": False, "ready": False})
            continue
        pred = s["conventional"]
        ready = bool(pred["label"] == TI and s["filling"])
        m = max(map(abs, s["mu"]))
        known = p["mp_known"]
        old = frozen(p["xyz"], s)
        general = old + 0.024 * known
        # 优先保留能量合理的绝缘体类候选。若其能量过高，则保留较稳定的中间结构。
        target = (
            s["ed"]
            + 0.055 * (1 - pred["p"][TI])
            + 0.105 * (m >= 0.1)
            + 0.032 * known
            + 0.026 * (not s["filling"])
            + 0.048 * (pred["label"] == "trivial")
            - 0.138 * ready
            - 0.008 * p["common"]
        )
        assert all(map(isfinite, (old, general, target)))
        scores.append(
            {
                "usable": True,
                "ready": ready,
                "old": old,
                "general": general,
                "ti_focused": target,
            }
        )
    valid = [i for i, s in enumerate(scores) if s["usable"]]
    if not valid:
        raise RuntimeError("all eight static evaluations failed")
    picks = {
        k: min(valid, key=lambda i: scores[i][k])
        for k in ("old", "general", "ti_focused")
    }
    key = "general" if explore else objective
    result = {
        "choice": picks[key],
        "selectors": picks,
        "explore": bool(explore),
        "scores": scores,
    }
    if k is not None:
        if type(k) is not int or not 1 <= k <= len(valid):
            raise ValueError("Insufficient usable static slots")
        # 组成已去重，同分时按原槽号决定顺序。
        result["choices"] = sorted(valid, key=lambda i: (scores[i][key], i))[:k]
        assert result["choices"][0] == result["choice"]
    return result


def formal_id(batch_id, rank):
    """Use a distinct physical dispatch ID for every 1-based rank."""
    return f"{batch_id}_f{rank}"
