"""Post-seal outcomes. This module cannot request edits or book a physical evaluation."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import defaultdict
from itertools import groupby


# ===========================================================
#                     Endpoint Definitions
# ===========================================================
TI = "TI_or_TCI"
POS = {TI, "TSM"}
VIEWS = ("saved", "primitive", "conventional")
FUNNEL = ("TI", "TI_fill", "TI_three", "TI_I", "TI_G20", "TI_G50", "TI_G80")
PRIMARY = (
    "F",
    "valid",
    "eligible",
    "invest",
    "T0",
    "I0",
    "E",
    "T",
    "I",
    "TSM",
    *FUNNEL,
    "Q",
    "Qrob",
    "K0",
    "K",
    "K0_wide",
    "K_wide",
)
EXTRA = (
    "T0_ratio",
    "I0_ratio",
    "TI_both",
    "TI0_fill",
    "T_unseen_MP",
    "I_unseen_MP",
    "TI_fill_unseen_MP",
    "TI_I_unseen_MP",
    "TI_G50_unseen_MP",
    "TI_G50_Qrob",
    "Q_before_MP",
    "Qown",
    "Qrob_0",
    "Qrob_10",
    "Qrob_40",
    "Qrob_before_MP",
    "Qrob_cross_objective",
    "Qrob_global",
    "K0_wide_root",
    "K_wide_root",
    "K0_B",
    "K_B",
    "K0_wide_B",
    "K_wide_B",
    "K_wide_Qrob",
    "common_ok",
    "wide_ok",
    "common_available",
    "wide_available",
    "known_MP",
    "T_common",
    "T_wide_charge",
    "TI_fill_common",
    "T_low_mu",
    "T_odd",
    "T_agree",
)


# ===========================================================
#                    Ordering & Thresholds
# ===========================================================
def order_key(row):
    """Order records within each pool, objective and arm."""
    return row["pool"], row["objective"], row["arm"], row["seq"]


def thresholds(r):
    """Return the basic and stringent physical acceptance flags."""
    if not r["valid"]:
        return False, False
    good = all(r["quality"].values()) and r["ed"] < 0 and r["saved"]["label"] in POS
    # 终态深稳取弛豫后分解能 ≤ −25 meV/atom，I 还要求力收敛和两种标准胞均非平庸。
    high = (
        good
        and r["ed"] <= -0.025
        and r["fmax"] <= 0.05
        and r["primitive"]["label"] in POS
        and r["conventional"]["label"] in POS
        and 1 - r["conventional"]["p"]["trivial"] >= 0.8
    )
    return good, high


# ===========================================================
#                    Per-Candidate Outcomes
# ===========================================================
def score(row, physical, geometry, p):
    """Combine a sealed dispatch with physical, structural and gap evidence."""
    base = {
        k: row[k]
        for k in ("id", "pool", "objective", "arm", "seq", "root", "wave", "scene")
    }
    if "rank" in row:
        base.update(rank=row["rank"], batch_id=row["batch_id"])
    base.update({key: False for key in PRIMARY + EXTRA})
    base.update(
        F=1,
        valid=bool(row["valid"]),
        export_reason=physical["export"],
        E=physical["export"] == "accepted",
        raw_formula=row["raw_formula"],
        export_family=physical["framework"],
        duplicate=physical["duplicate"],
        ratio_duplicate=physical.get("ratio_duplicate"),
    )
    if not row["valid"]:
        assert not base["E"] and not geometry and p is None
        return base
    assert 0 <= p <= 1
    good, high = thresholds(row)
    assert good == row["possible_strict"]
    novelty = geometry["composition_novel"] and geometry["structure_novel"]
    eligible, invest = good and novelty, high and novelty
    assert eligible == ("pooled_shift" in physical)
    first = eligible and physical["duplicate"] is None
    exported = base["E"]
    t = exported and eligible
    i = exported and invest
    saved, prim, conv = [row[name]["label"] for name in VIEWS]
    agree = saved == prim == conv and saved in POS
    high_all = all(1.0 - row[k]["p"]["trivial"] >= 0.80 for k in VIEWS)
    fill = row["filling"]
    moment = max(map(abs, row["mu"]))
    free = not row["mp_known"]
    low = moment < 0.1
    q = (
        invest
        and row["condensed"]
        and not row["odd"]
        and agree
        and high_all
        and (saved != TI or fill)
        and low
    )

    def stable(key):
        """Test stability for a specific comparison."""
        return i and q and physical[key] <= 1.0e-7

    rob = stable("pooled_shift")
    ti = t and saved == TI
    ok = ti and fill
    three = ok and agree
    top = three and i
    common = physical["common_charge"] is True
    wide = physical["wide_charge"] is True
    base.update(
        eligible=eligible,
        invest=invest,
        T0=first,
        I0=first and invest,
        T0_ratio=eligible and base["ratio_duplicate"] is None,
        I0_ratio=invest and base["ratio_duplicate"] is None,
        T=t,
        I=i,
        TSM=t and saved == "TSM",
        TI=ti,
        TI_fill=ok,
        TI_three=three,
        TI_I=top,
        TI_both=ti and physical["strict_both"],
        TI0_fill=first and saved == TI and fill,
        TI_G20=top and p >= 0.2,
        TI_G50=top and p >= 0.5,
        TI_G80=top and p >= 0.8,
        TI_G50_Qrob=top and p >= 0.5 and rob and free,
        T_unseen_MP=t and free,
        I_unseen_MP=i and free,
        TI_fill_unseen_MP=ok and free,
        TI_I_unseen_MP=top and free,
        TI_G50_unseen_MP=top and p >= 0.5 and free,
        Q_before_MP=q,
        Q=q and free,
        Qrob_before_MP=rob,
        Qrob=rob and free,
        Qrob_cross_objective=stable("cross_objective_shift") and free,
        Qrob_global=stable("global_shift") and free,
        Qown=stable("own_shift") and free,
        Qrob_0=stable("pooled") and free,
        Qrob_10=stable("pooled_10") and free,
        Qrob_40=stable("pooled_40") and free,
        common_ok=common,
        wide_ok=wide,
        common_available=physical["common_charge"] is not None,
        wide_available=physical["wide_charge"] is not None,
        known_MP=not free,
        T_common=t and common,
        T_wide_charge=t and wide,
        TI_fill_common=ok and common,
        T_low_mu=t and low,
        T_odd=t and row["odd"],
        T_agree=t and agree,
        G_eval=p,
        ed=row["ed"],
        moment=moment,
        fmax=row["fmax"],
        sg=row["sg"],
        saved=saved,
        primitive=prim,
        conventional=conv,
        filling=fill,
        odd=row["odd"],
        condensed=row["condensed"],
        common_dQ=physical["common_dQ"],
        wide_dQ=physical["wide_dQ"],
        final_formula=physical["formula"],
        composition_novel=geometry["composition_novel"],
        structure_novel=geometry["structure_novel"],
        anonymous_n=geometry["anonymous_n"],
        pooled_shift=physical.get("pooled_shift"),
        cross_objective_shift=physical.get("cross_objective_shift"),
        global_shift=physical.get("global_shift"),
        own_shift=physical.get("own_shift"),
        pooled=physical.get("pooled"),
        pooled_10=physical.get("pooled_10"),
        pooled_40=physical.get("pooled_40"),
        mp_lp=physical.get("mp_lp"),
        lp_max_delta=physical.get("lp_max_delta"),
        at_wave={
            k: bool(i and q and free and v <= 1e-7)
            for k, v in physical.get("at_wave", {}).items()
        },
    )
    assert base["T"] == base["TI"] + base["TSM"]
    assert list(map(int, (base[k] for k in FUNNEL))) == sorted(
        (int(base[k]) for k in FUNNEL), reverse=True
    )
    assert not base["Qrob"] or (base["Q"] and base["I"] and base["Qrob_10"])
    assert not base["Qrob_40"] or base["Qrob"]
    assert not base["TI_both"] or base["TI_fill"]
    return base


# ===========================================================
#                  Deduplication & Settlement
# ===========================================================
def clusters(rows, geometries):
    """New clusters are independently rebuilt for each endpoint and for challenge B."""
    reps = defaultdict(set)
    for row in rows:
        if not row["eligible"]:
            continue
        ident = row["id"]
        g = geometries[ident]
        for elig, stem in (("T0", "K0"), ("T", "K")):
            if not row[elig]:
                continue
            for label, suffix, all_roots in (
                ("nominal", "", False),
                ("wide", "_wide", True),
                ("wide", "_wide_root", False),
            ):
                angle = g[label]
                if angle["root"] or angle["reference"] is not None:
                    continue
                if all_roots and angle["panel"] is not None:
                    continue
                tags = [stem + suffix]
                if row["scene"] == "B" and suffix != "_wide_root":
                    tags.append(stem + suffix + "_B")
                for key in tags:
                    if reps[key].isdisjoint(angle["previous"]):
                        reps[key].add(ident)
                        row[key] = True
        row["K_wide_Qrob"] = row["K_wide"] and row["Qrob"]
    return rows


def settle(records, physical, geometries, probabilities):
    """Score every dispatch and assign structural representatives."""
    assert set(records) == set(physical)
    assert (
        {k for k, v in records.items() if v["valid"]}
        == set(geometries)
        == set(probabilities)
    )
    rows = [
        score(row, physical[k], geometries.get(k), probabilities.get(k))
        for k, row in records.items()
    ]
    rows.sort(key=order_key)
    for _, track in groupby(rows, key=lambda r: order_key(r)[:3]):
        track = list(track)
        assert [r["seq"] for r in track] == list(range(len(track)))
        clusters(track, geometries)
    return rows
