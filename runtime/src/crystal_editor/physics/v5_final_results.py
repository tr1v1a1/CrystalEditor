"""Post-seal, paired root-level inference for the 240-parent design."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter, defaultdict
from math import comb
from statistics import mean, median

import numpy as np


# ===========================================================
#                     Experimental Design
# ===========================================================
ARMS = ("v4_clean", "v5_react")
POOLS = tuple(f"pool{i}" for i in range(1, 6))
SIZE = 48
WAVES = (96, 52, 52)
REPEATS = 20000
BOOT_SEED = 513274
FIELDS = ("T", "T_fresh", "TI_fill", "I", "K", "E", "Qrob", "deep_T")


# ===========================================================
#                 Sign Tests & Outcome Counts
# ===========================================================
def flip(diffs):
    """Count all two-sided sign flips of the integer, root-level contributions."""
    # 按根级差值的绝对值合并相同项，用二项式系数精确计数双侧符号翻转。
    values = list(map(int, diffs))
    threshold = abs(sum(values))
    if not threshold:
        return 1.0
    magnitudes = Counter(abs(d) for d in values if d)
    scores = {0: 1}
    for d, n in magnitudes.most_common():
        nxt = defaultdict(int)
        for j in range(n + 1):
            shift, weight = (2 * j - n) * d, comb(n, j)
            for k, count in scores.items():
                nxt[k + shift] += count * weight
        scores = nxt
    return sum(v for k, v in scores.items() if abs(k) >= threshold) / (
        1 << sum(magnitudes.values())
    )


def counts(b):
    """Split the remaining roots between scenes A and C after fixing B."""
    assert type(b) is int and 0 <= b <= SIZE
    a = (SIZE - b) // 2
    return {"A": a, "B": b, "C": SIZE - b - a}


def distribution(rows):
    """Summarize gap probabilities among filling-compatible candidates."""
    scores = sorted(r["G_eval"] for r in rows if r["TI_fill"])
    if not scores:
        return {"n": 0, "median": None, "mean": None, "values": []}
    q1, middle, q3 = map(float, np.percentile(scores, [25, 50, 75]))
    return {
        "n": len(scores),
        "q1": q1,
        "median": middle,
        "q3": q3,
        "mean": mean(scores),
        "values": scores,
    }


def fraction(n, d):
    """Return a ratio or None for an empty denominator."""
    return n / d if d else None


# ===========================================================
#                 Concentration & Root Totals
# ===========================================================
def concentration(rows):
    """Measure concentration across all TI_fill roots at both gap thresholds."""
    out = distribution(rows)
    by_root = defaultdict(list)
    for r in rows:
        if r["TI_fill"]:
            by_root[r["root"]].append(r["G_eval"])
    assert sum(map(len, by_root.values())) == out["n"]
    out.update(
        roots=len(by_root),
        root_median=median(map(median, by_root.values())) if by_root else None,
    )
    for threshold in (0.2, 0.5):
        hits = Counter(
            r["root"] for r in rows if r["TI_fill"] and r["G_eval"] >= threshold
        )
        n = hits.total()
        top = max(hits.values(), default=0)
        out[str(threshold)] = {
            "n": n,
            "roots": len(hits),
            "largest": top,
            "top_roots": sorted(k for k, v in hits.items() if v == top),
            "top_share": fraction(top, n),
            "by_root": dict(hits.most_common()),
        }
    return out


def root_table(pools, panel, rows, *, fields_to_test=FIELDS):
    """Accumulate endpoints by root including roots with zero assignments."""
    table = defaultdict(Counter)
    panel_ids = {}
    for i, key in enumerate(POOLS):
        for p in panel[i * SIZE : (i + 1) * SIZE]:
            assert p["id"] not in panel_ids
            panel_ids[p["id"]] = (key, p["scene"])
    assert len(panel_ids) == SIZE * len(POOLS)
    assert len({r["id"] for r in rows}) == len(rows)
    for r in rows:
        k = r["root"]
        assert panel_ids[k] == (r["pool"], r["scene"])
        assert r["arm"] in pools[r["pool"]]
        table[k, r["arm"]].update({f: int(r[f]) for f in ("F", *fields_to_test)})
    return [
        {
            "pool": pool,
            "scene": scene,
            "root": k,
            "arm": arm,
            **{f: table[k, arm][f] for f in ("F", *fields_to_test)},
        }
        for k, (pool, scene) in panel_ids.items()
        for arm in pools[pool]
    ]


# ===========================================================
#                       Paired Inference
# ===========================================================
def paired(
    roots,
    paired_keys,
    strata,
    seed,
    *,
    arms=ARMS,
    fields_to_test=FIELDS,
    allow_empty=False,
):
    """Root totals are contributions to a fixed 200 F per pool, including every zero.

    Args:
        roots: Per-arm totals including roots with no dispatches.
        paired_keys: Pools represented in both arms.
        strata: Root counts for each scene within a pool.
        seed: Random seed for the stratified bootstrap.
        arms: Ordered control and treatment names.
        fields_to_test: Endpoints to compare.
        allow_empty: Permit unassigned seats while retaining the planned budget.

    Returns:
        Paired differences, intervals, sign-flip tests and root contributions.

    Raises:
        AssertionError: Pool composition, denominators or root identities disagree.
    """
    assert (
        REPEATS == 20000 and paired_keys and len(set(paired_keys)) == len(paired_keys)
    )
    rng = np.random.default_rng(seed)
    boot = np.zeros((REPEATS, len(fields_to_test)), dtype=np.int64)
    diffs = []
    contributions = []
    total = {a: Counter() for a in arms}
    seen = set()
    for pool in paired_keys:
        group = [r for r in roots if r["pool"] == pool]
        assert len(group) == 2 * SIZE
        for a in arms:
            measured = sum(r["F"] for r in group if r["arm"] == a)
            assert measured == sum(WAVES) or (allow_empty and 0 < measured < sum(WAVES))
        for scene in "ABC":
            subset = [r for r in group if r["scene"] == scene]
            ids = sorted({r["root"] for r in subset})
            n = len(ids)
            assert n == strata[scene] and len(subset) == 2 * n
            assert seen.isdisjoint(ids)
            seen.update(ids)
            if not n:
                continue
            keyed = {(r["root"], r["arm"]): r for r in subset}
            assert len(keyed) == len(subset)
            vectors = []
            for k in ids:
                c, t = (keyed[k, a] for a in arms)
                for a, r in zip(arms, (c, t), strict=True):
                    total[a].update({f: r[f] for f in ("F", *fields_to_test)})
                d = {f: t[f] - c[f] for f in ("F", *fields_to_test)}
                vectors.append([d[f] for f in fields_to_test])
                contributions.append({"pool": pool, "scene": scene, "root": k, **d})
            diffs.extend(vectors)
            # 在池和母体层内对整根配对做 bootstrap，同源子代随根一起重采样。
            boot += rng.multinomial(n, [1 / n] * n, size=REPEATS) @ np.asarray(
                vectors, dtype=np.int64
            )
    fields = {}
    # 固定预算包含未派发的空席，每个空席贡献零命中。
    den = len(paired_keys) * sum(WAVES)
    for j, f in enumerate(fields_to_test):
        c, t = (total[a][f] for a in arms)
        d = np.asarray(diffs, dtype=np.int64)[:, j]
        assert int(d.sum()) == t - c
        fields[f] = {
            "control": c,
            "react": t,
            "control_F": total[arms[0]]["F"],
            "react_F": total[arms[1]]["F"],
            "delta_pp": 100 * (t - c) / den,
            "ci95_pp": np.percentile(100 * boot[:, j] / den, [2.5, 97.5]).tolist(),
            "p_two_sided": flip(d),
            "wins": int((d > 0).sum()),
            "ties": int((d == 0).sum()),
            "losses": int((d < 0).sum()),
        }
    return {
        "roots": len(seen),
        "pools": paired_keys,
        "per_arm": den,
        "resamples": REPEATS,
        "seed": seed,
        "endpoints": fields,
        "contributions": contributions,
    }


# ===========================================================
#              Historical Overlap & Static Timing
# ===========================================================
def history_flags(rows, decisions):
    """Expose the limitations of historical geometry coverage, preserving registered T_fresh."""
    assert set(decisions) == {r["id"] for r in rows if r["T"]}
    for r in rows:
        d = decisions.get(r["id"], {})
        assert r["T_fresh"] == (r["T"] and d["match"] is None)
        r.update(
            historical_match=d.get("match"),
            same_ratio=d.get("same_ratio"),
            ratio_only_possible=d.get("ratio_only_possible"),
        )


def static_stats(entries):
    """Normalize static processing time by the number of screened rows."""
    waves = [w for e in entries for w in e["pipeline"]]
    n = sum(w["static_rows"] for w in waves)
    packets = sum(w["static_packets"] for w in waves)
    seconds = sum(w["static_s"] for w in waves)
    overlap = sum(w["overlap_s"] for w in waves)
    return {
        "rows": n,
        "packets": packets,
        "rows_per_packet": n / packets,
        "wire_s": seconds,
        "wire_s_per_1000": seconds * 1000 / n,
        "overlap_s": overlap,
        "nonoverlap_s_per_1000": 1000 * (seconds - overlap) / n,
    }
