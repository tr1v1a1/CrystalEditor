"""Regenerate long-form outcome and cost tables from the two offline runs."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import csv
from collections import Counter

from crystal_editor.agent.editor_engine import read
from crystal_editor.agent.v6_policy import RULES
from crystal_editor.baselines.v6_replay import OUT
from crystal_editor.baselines.v6_sim import FIELDS


# ===========================================================
#                Outcome & Service Aggregation
# ===========================================================
def aggregate(name, pools, rule):
    """Aggregate service costs and scientific endpoints for one policy."""
    rows = [p["rules"][rule] for p in pools]
    n = sum(r["F"] for r in rows)
    measured = sum(r["measured"] for r in rows)
    cost = Counter()
    time = Counter()
    src = Counter()
    missed = Counter()
    for r in rows:
        cost.update(r["cost"])
        for wave in r["waves"]:
            time.update(wave)
        src.update(r["sources"])
        missed.update(r["missing"])
    reviews = sum(r["reviews"] for r in rows)
    actual = sum(r["actual"] for r in rows)
    visits = sum(r["visits"] for r in rows)
    discoveries = sum(r["outcomes"]["T"]["point"] for r in rows)
    # 原首稿账单保留，扣除省去的复审后再补计新增复审，压缩前缀费用另算。
    invoice = (cost["net"] + cost["extra_tenths"]) / 1e7
    assert time["requested"] == reviews and time["F"] == n
    assert abs(time["usd_net"] + time["usd_extra"] - invoice) < 1e-8
    common = {
        "scope": name,
        "rule": rule,
        "F": n,
        "measured": measured,
        "unmeasured": n - measured,
        "R1_missing": missed["draft"],
        "patch_missing": missed["patch"],
        "unmeasured_pct": 100 * (n - measured) / n,
        "same_slot": src["same_slot"],
        "same_xyz_v5": src["same_xyz_v5_react"],
        "same_xyz_v4": src["same_xyz_v4_clean"],
        "stratum": src["stratum"],
        "pool_bin": src["pool_bin"],
        "pool": src["pool"],
    }
    service = {
        **common,
        "visits": visits,
        "v5_reviews": actual,
        "requested": reviews,
        "deleted": sum(r["removed"] for r in rows),
        "new": sum(r["extra"] for r in rows),
        "cut_pct": 100 * (actual - reviews) / actual,
        "usd_deleted": cost["saved"] / 1e7,
        "usd_net": cost["net"] / 1e7,
        "net_per_k": cost["net"] / 1e4 / n,
        "net_with_extra_per_k": (cost["net"] + cost["extra_tenths"]) / 1e4 / n,
        "proxy_per_k": (cost["proxy"] + cost["extra_tenths"]) / 1e4 / n,
        "read_pct": 100 * cost["kept_cached"] / cost["kept_input"],
        "proxy_read_pct": 100
        * (cost["cached"] + cost["extra_cached"])
        / (cost["input"] + cost["extra_input"]),
        "cross_pct": 100 * cost["cross"] / cost["parent"],
        "compact_cross_pct": 100 * cost["compact_cross"] / cost["compact_parent"],
        "compact_per_k": (cost["compact_proxy"] + cost["extra_tenths"]) / 1e4 / n,
        "compact_read_pct": 100
        * (cost["compact_cached"] + cost["extra_cached"])
        / (cost["compact_input"] + cost["extra_input"]),
        "rebased": cost["rebased"],
        "v5_s": time["wall"],
        "formal_s": time["formal"],
        "wire_s": time["wire"],
        "llm_service_removed_s": time["cut_llm_service"],
        "wire_removed_s": time["cut_wire"],
        "exposed_s": time["exposed"],
        "extra_s": time["extra_s"],
        "estimate_s": time["estimate"],
        "F_min_delete": 60 * n / time["saved_only"],
        "F_min": 60 * n / time["estimate"],
        "F_min_floor_time": 60 * n / time["floor"],
        "net_per_k_T": cost["net"] / 1e4 / discoveries if discoveries else None,
        "net_with_extra_per_k_T": 1000 * invoice / discoveries if discoveries else None,
        "T_min": 60 * discoveries / time["estimate"],
        "net_with_extra_read_pct": 100
        * (cost["kept_cached"] + cost["extra_cached"])
        / (cost["kept_input"] + cost["extra_input"]),
        **{k: time[k] for k in time if k.startswith("review_")},
        "w12_fast": cost["w12_fast"],
        "w12_rebased": cost["w12_rebased"],
        "w12_read": cost["w12_read"],
        "w12_parent": cost["w12_parent"],
        "fast_wave_why_tokens": time["fast_wave_why_tokens"],
        "why_saving_per_k": time["fast_wave_why_tokens"] * 0.04 / n,
    }
    outcomes = []
    for k in FIELDS:
        totals = Counter()
        for r in rows:
            totals.update(r["outcomes"][k])
        outcomes.append(
            {
                **common,
                "field": k,
                "observed": totals["hits"],
                "observed_pct": 100 * totals["hits"] / measured,
                **{t: totals[t] for t in ("lower", "discount", "point", "upper")},
                "point_pct": 100 * totals["point"] / n,
            }
        )
    return service, outcomes


# ===========================================================
#                Table Export & Wave Summaries
# ===========================================================
def export(name, rows):
    """Write rows in the public long-form CSV layout."""
    rows = list(rows)
    with (OUT / name).open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def waves_by_scope(groups):
    """Combine wave statistics by reporting scope."""
    for key, pools in groups.items():
        for rule in RULES:
            for i in range(3):
                total = Counter()
                for p in pools:
                    wave = p["rules"][rule]["waves"][i]
                    assert wave["wave"] == i + 1
                    total.update(wave)
                total["wave"] = i + 1
                yield {"scope": key, "rule": rule, **total}


# ===========================================================
#                       Table Generation
# ===========================================================
def main():
    """Regenerate the three public simulation tables."""
    train = read(OUT / "select.json")
    test = read(OUT / "test.json")
    groups = {
        **{k: [v] for k, v in (train | test).items()},
        "train": list(train.values()),
        "final": list(test.values()),
    }
    for runtime in ("V5E1", "high-ram-cpu"):
        groups[runtime] = [x for x in test.values() if x["runtime"] == runtime]
    service = []
    science = []
    for key, pools in groups.items():
        for rule in RULES:
            a, b = aggregate(key, pools, rule)
            service.append(a)
            science.extend(b)
    export("resources.csv", service)
    export("science.csv", science)
    export("waves.csv", waves_by_scope(groups))


if __name__ == "__main__":
    main()
