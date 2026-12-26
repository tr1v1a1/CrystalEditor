"""Read public tables and aggregate metadata offline."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path
from statistics import stdev


# ===========================================================
#                   Public Data Paths & Arms
# ===========================================================
ROOT = Path(__file__).resolve().parents[1]
EXP = ROOT / "experiments"
FINAL = EXP / "editor_v5_final_1000f"
ARMS = ("v4_clean", "v5_react")


# ===========================================================
#                    Record & Table Readers
# ===========================================================
def read(path):
    """Read plain or compressed JSON from a public data file."""
    with (gzip.open if path.suffix == ".gz" else open)(
        path, "rt", encoding="utf-8"
    ) as f:
        return json.load(f)


def value(s):
    """Convert a table value to its typed representation."""
    if s in ("True", "False"):
        return s == "True"
    if not s:
        return None
    try:
        return int(s) if s.lstrip("-").isdigit() else float(s)
    except ValueError:
        return s


def table(name, root=FINAL):
    """Read and convert one named public CSV table."""
    with (root / "tables" / (name + ".csv")).open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return [{k: value(v) for k, v in row.items()} for row in csv.DictReader(f)]


# ===========================================================
#                      Report Aggregation
# ===========================================================
def summary(meta):
    """Assemble the report dataset from public tables and metadata."""
    pools = table("pools")
    all_v5 = next(r for r in pools if r["scope"] == "all" and r["arm"] == "v5_react")
    by_pool = [
        r for r in pools if r["scope"].startswith("pool") and r["arm"] == "v5_react"
    ]
    rates = [r["T_rate"] for r in by_pool]
    paired = table("paired")
    seats = table("seats")
    for pair in paired:
        for arm, key in zip(ARMS, ("control", "react"), strict=True):
            group = [s for s in seats if s["arm"] == arm and s["pool"] == "pool3"]
            assert (
                len(group) == pair[key + "_F"]
                and sum(s[pair["field"]] for s in group) == pair[key]
            )
    for k in ("T", "E", "I", "K", "Qrob", "TI_fill", "deep_T", "T_fresh"):
        assert sum(r[k] for r in by_pool) == all_v5[k]
    energy = []
    for deep in (True, False):
        record = []
        for arm in ARMS:
            selected = [
                s
                for s in seats
                if s["pool"] == "pool3"
                and s["arm"] == arm
                and s["T"]
                and s["deep_T"] == deep
            ]
            record.append(
                {"T": len(selected), "TSM": sum(x["saved"] == "TSM" for x in selected)}
            )
        energy.append(record)
    resources = table("resources")
    by_scope = {(r["scope"], r["arm"]): r for r in resources}
    techcost = [by_scope["all", arm] for arm in ARMS]
    assert sum(meta["plan"]["waves"]) == paired[0]["react_F"]
    assert sum(r["requests"] for r in techcost) == meta["bill"]["requests"]
    assert abs(sum(r["usd"] for r in techcost) - meta["bill"]["usd"]) < 1e-8
    ablations = table("breakdown")
    sim = table("editor_v6_resources", ROOT)
    science = table("editor_v6_science", ROOT)
    waves = table("editor_v6_waves", ROOT)

    def pair(row):
        """Format a paired comparison."""
        return row["scope"], row["rule"]

    for r in sim:
        fields = {s["field"]: s for s in science if pair(s) == pair(r)}
        wave = [s for s in waves if pair(s) == pair(r)]
        assert len(wave) == 3 and len(fields) == 6
        assert abs(sum(s["estimate"] for s in wave) - r["estimate_s"]) < 1e-6
        r.update(science=fields, first=wave[0]["estimate"])
    return {
        "total": all_v5,
        **meta,
        "pools": by_pool,
        "sd": stdev(rates),
        "paired": paired,
        "energy": energy,
        "purge": table("purge")[:3],
        "arms": ARMS,
        "resources": techcost,
        "billing": [by_scope["pool3", arm] for arm in ARMS] + [techcost[1]],
        "sources": [
            r
            for r in ablations
            if r["scope"] in ("all", "paired")
            and r["group"] in ("by_source", "by_handle", "by_version")
        ],
        "w2_24": next(r["F_min"] for r in sim if pair(r) == ("V5E1", "wave_w2")),
        "sim": [r for r in sim if r["scope"] in ("final", "pool3")],
    }
