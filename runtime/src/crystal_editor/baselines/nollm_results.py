"""Fixed-budget and dispatched estimates for jointly assessed controls."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from itertools import combinations
from math import lcm
from statistics import mean, stdev

from crystal_editor.physics.v5_final_results import FIELDS, POOLS, flip, paired


# ===========================================================
#                       Arms & Endpoints
# ===========================================================
OPEN, RULE = "no_llm_open", "no_llm_rule"
ARMS = (RULE, OPEN)
BASE, REACT = "v4_clean", "v5_react"
FULL = (OPEN, RULE, REACT)
FOUR = (OPEN, RULE, BASE, REACT)
METRICS = (*FIELDS, "G20", "G50")


# ===========================================================
#                       Group Summaries
# ===========================================================
def group_fields(row):
    """Derive depth, gap and robustness indicators after sealing."""
    p = row["G_eval"] if row["valid"] else None
    return {
        **row,
        "deep_T": bool(row["T"] and row["ed"] <= -0.025),
        "G20": bool(row["TI_fill"] and p >= 0.2),
        "G50": bool(row["TI_fill"] and p >= 0.5),
        "Qrob_pooled": row["Qrob"],
        "Qrob": row["Qown"],
    }


def summarize(rows):
    """Aggregate endpoint counts and rates by comparison group."""
    out = []
    for pool in (*POOLS, "all"):
        # 单轮轨只在池 3 实测，五池汇总不补造其余四池的结果。
        for arm in FOUR if pool == "pool3" else FULL:
            group = [
                r
                for r in rows
                if r["arm"] == arm and (pool == "all" or r["pool"] == pool)
            ]
            # 固定预算下空席计零命中，实际派发量另列，避免混用两个分母。
            budget = 1000 if pool == "all" else 200
            assert 0 < len(group) <= budget and (arm in ARMS or len(group) == budget)
            rec = {
                "pool": pool,
                "arm": arm,
                "F": len(group),
                "budget": budget,
                "empty": budget - len(group),
            }
            for key in (*METRICS, "Qrob_pooled"):
                rec[key] = sum(int(r[key]) for r in group)
            assert rec["G50"] <= rec["G20"] <= rec["TI_fill"] <= rec["T"] <= rec["E"]
            assert rec["Qrob"] <= rec["I"] <= rec["deep_T"] <= rec["T"]
            out.append(rec)
    return out


# ===========================================================
#                    Dispatched Comparisons
# ===========================================================
def measured_contrast(rows, pools, conf, arms, original):
    """Secondary, fixed realized denominators. Integer weights keep flips exact."""
    den = {
        a: sum(r["F"] for r in rows if r["pool"] in pools and r["arm"] == a)
        for a in arms
    }
    # 实派数不同时先取最小公倍数通分，使根级符号翻转保持整数精确性。
    unit = lcm(*den.values())
    if len(set(den.values())) == 1:
        ref = original
    else:
        scaled = [
            {**r, **{k: r[k] * (unit // den[r["arm"]]) for k in METRICS}}
            for r in rows
            if r["pool"] in pools
        ]
        ref = paired(
            scaled,
            pools,
            conf["strata"],
            conf["bootstrap_seed"],
            arms=arms,
            fields_to_test=METRICS,
            allow_empty=True,
        )
    factor = original["per_arm"] / unit
    return {
        k: {
            "actual_delta_pp": v["delta_pp"] * factor,
            "actual_lo": v["ci95_pp"][0] * factor,
            "actual_hi": v["ci95_pp"][1] * factor,
            "actual_p": v["p_two_sided"],
        }
        for k, v in ref["endpoints"].items()
    }


# ===========================================================
#                       Paired Inference
# ===========================================================
def inference(roots, summary, conf):
    """Compute paired fixed-budget effects and dispatched-only diagnostics."""
    rates = []
    pairs = []
    for arm in FULL:
        group = [r for r in summary if r["arm"] == arm and r["pool"] != "all"]
        assert len(group) == 5
        for metric in METRICS:
            sample = [100 * r[metric] / r["budget"] for r in group]
            actual = [100 * r[metric] / r["F"] for r in group]
            rates.append(
                {
                    "arm": arm,
                    "metric": metric,
                    "mean": mean(sample),
                    "sd": stdev(sample),
                    "min": min(sample),
                    "max": max(sample),
                    "actual_mean": mean(actual),
                    "actual_sd": stdev(actual),
                }
            )
    for scope in ("pool3", "all", "pool1", "pool2", "pool4", "pool5"):
        pools = list(POOLS) if scope == "all" else [scope]
        for a, b in combinations(FOUR if scope == "pool3" else FULL, 2):
            subset = [r for r in roots if r["arm"] in (a, b)]
            d = paired(
                subset,
                pools,
                conf["strata"],
                conf["bootstrap_seed"],
                arms=(a, b),
                fields_to_test=METRICS,
                allow_empty=True,
            )
            observed = measured_contrast(subset, pools, conf, (a, b), d)
            for k, v in d["endpoints"].items():
                per_pool = [
                    sum(x[k] for x in d["contributions"] if x["pool"] == p)
                    for p in pools
                ]
                left, right = [
                    next(r for r in summary if r["arm"] == arm and r["pool"] == scope)
                    for arm in (a, b)
                ]
                assert left[k] == v["control"] and right[k] == v["react"]
                assert sum(per_pool) == right[k] - left[k]
                rec = {
                    "scope": scope,
                    "left": a,
                    "right": b,
                    "field": k,
                    "roots": d["roots"],
                    "budget": d["per_arm"],
                    "left_F": left["F"],
                    "right_F": right["F"],
                    **observed[k],
                    "control": left[k],
                    "react": right[k],
                    "delta_pp": v["delta_pp"],
                    "lo": v["ci95_pp"][0],
                    "hi": v["ci95_pp"][1],
                    "p": v["p_two_sided"],
                    "wins": v["wins"],
                    "ties": v["ties"],
                    "losses": v["losses"],
                }
                assert (
                    abs(
                        rec["actual_delta_pp"]
                        - 100 * (right[k] / right["F"] - left[k] / left["F"])
                    )
                    < 1e-9
                )
                if scope == "all":
                    rec.update(
                        pool_sd=stdev(x / 2 for x in per_pool),
                        pool_p=flip(per_pool),
                        pools_won=sum(x > 0 for x in per_pool),
                    )
                pairs.append(rec)
    return rates, pairs
