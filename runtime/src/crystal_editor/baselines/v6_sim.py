"""Offline-only partial identification from sealed search and blind receipts."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import sys
from collections import Counter, defaultdict

from crystal_editor.agent.editor_engine import note, read, save
from crystal_editor.agent.v6_policy import RULES, tier
from crystal_editor.baselines.v6_replay import OUT, TRACK, areas, stages_for, visits
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v6_meter import account, packets, requests, timing, why_tokens
from crystal_editor.physics.v5_scope import STAGES
from crystal_editor.tools.v5_program import deep_slots


# ===========================================================
#                     Simulation Endpoints
# ===========================================================
FIELDS = ("T", "deep", "I", "Qrob", "TI_fill", "K")


# ===========================================================
#                     Observation Support
# ===========================================================
def flags(row):
    """Extract outcome indicators for the requested endpoints."""
    return dict(
        T=int(row["T"]),
        deep=int(row["T"] and row["ed"] <= -0.025),
        **{k: int(row[k]) for k in FIELDS[2:]},
    )


def evidence(batches, refs, truth):
    """Index measured outcomes and count support by stratum."""
    by_id = {}
    match = defaultdict(list)
    bins = defaultdict(list)
    for b in batches + refs:
        locked = deep_slots(b.get("original", []))
        for i, r in zip(b["choices"], b["formals"], strict=True):
            p = b["proposals"][i]
            out = truth[r["id"]]
            assert out["root"] == b["root"] and out["arm"] == b["arm"]
            label = flags(out)
            if b["arm"] == TRACK:
                by_id[p["id"]] = r["id"]
                if p["origin"] == "draft":
                    t = tier(p, locked)
                    for cell in [(b["scene"], t), ("*", t), ("*", "*")]:
                        bins[cell].append(label)
            match[dump(p["xyz"])].append((b["arm"], r["id"]))
    return by_id, match, bins


# ===========================================================
#                  Outcome Estimates & Bounds
# ===========================================================
def estimate(rows, lookup, truth, support):
    """Estimate outcomes and bounds for unobserved allocations."""
    direct, match, bins = support
    known = Counter()
    added = Counter()
    sources = Counter()
    for row in rows:
        key = row["candidate"]
        ident = direct.get(key)
        source = "same_slot"
        # 无原槽回执时，只有原始几何完全一致且所有匹配标签一致，才计为实测。
        if not ident:
            possible = match[dump(lookup[key]["xyz"])]
            if (
                possible
                and len({tuple(flags(truth[i]).values()) for _, i in possible}) == 1
            ):
                arm, ident = possible[0]
                source = "same_xyz_" + arm
        if ident:
            values = flags(truth[ident])
            known.update(values)
            row.update(receipt=ident, source=source, values=values)
            sources[source] += 1
        else:
            assert row["origin"] in ("draft", "patch")
            t = row["tier"]
            # 缺测席按同池首稿的实测频率估算，依次取同层同档、同档和全池，保留缺测标记。
            for cell, level in (
                ((row["scene"], t), "stratum"),
                (("*", t), "pool_bin"),
                (("*", "*"), "pool"),
            ):
                donors = bins[cell]
                if donors:
                    break
            assert donors
            values = {k: sum(d[k] for d in donors) / len(donors) for k in FIELDS}
            sources[level] += 1
            row.update(receipt=None, source=level, n=len(donors), values=values)
            added.update(values)
    n = len(rows)
    m = sum(x["receipt"] is not None for x in rows)
    assert 0 < m <= n and sources.total() == n
    missing = Counter(x["origin"] for x in rows if x["receipt"] is None)
    return {
        "F": n,
        "measured": m,
        "sources": dict(sources),
        "missing": dict(missing),
        "outcomes": {
            k: {
                "hits": known[k],
                "rate": known[k] / m,
                "lower": known[k],
                "discount": known[k] + 0.5 * added[k],
                "point": known[k] + added[k],
                "upper": known[k] + n - m,
            }
            for k in FIELDS
        },
    }


# ===========================================================
#                  Reference & Wave Summaries
# ===========================================================
def benchmark(area, stage, refs, truth):
    """Summarize the recorded reference allocation."""
    if not refs:
        return None
    seal = read(STAGES[stage] / "sealed.json")
    d = (seal["pools"][area.name] if stage == 3 else seal)["arms"]["v4_clean"]
    outcomes = Counter()
    for b in refs:
        for f in b["formals"]:
            outcomes.update(flags(truth[f["id"]]))
    return {
        "F": d["formal"],
        "wall": d["wall_s"],
        "bill": d["cost"],
        "outcomes": dict(outcomes),
    }


def describe_waves(waves, batches, data, truth, items, lookup):
    """Post-allocation diagnostics. Historical T and later visits never feed the gate."""
    hits = {
        b["root"] for b in batches if any(truth[r["id"]]["T"] for r in b["formals"])
    }
    dispatched = {b["root"] for b in batches if b["formals"]}
    revisited = {b["root"] for b in batches if b["wave"] > 1}
    by_id = {b["id"]: b for b in batches}
    for wave in waves:
        w = wave["wave"]
        log = [x for x in data["log"] if x["wave"] == w]
        reviews = [by_id[x["batch"]] for x in log if x["slow"]]
        no_hit = [b for b in reviews if b["scene"] == "A" and b["root"] not in hits]
        winners = [b for b in reviews if b["scene"] in ("B", "C") and b["root"] in hits]
        scenes = Counter(b["scene"] for b in reviews)
        kept = [x for x in log if x["slow"] and x["actual"]]
        old = [
            items[x["batch"], "review"]["bill"]["tenths"] for x in log if x["actual"]
        ]
        net = sum(items[x["batch"], "draft"]["bill"]["tenths"] for x in log)
        net += sum(items[x["batch"], "review"]["bill"]["tenths"] for x in kept)
        added = len(reviews) - len(kept)
        seats = [x for x in data["seats"] if x["wave"] == w]
        sources = [lookup[x["candidate"]]["source"] for x in seats]
        wave.update(
            F=len(seats),
            measured=sum(x["receipt"] is not None for x in seats),
            visits=len(log),
            v5_reviews=len(old),
            requested=len(reviews),
            deleted=len(old) - len(kept),
            new=added,
            review_A=scenes["A"],
            review_B=scenes["B"],
            review_C=scenes["C"],
            review_A_no_T=len(no_hit),
            review_A_no_T_kept=sum(b["reviewed"] for b in no_hit),
            review_A_no_F=sum(b["root"] not in dispatched for b in no_hit),
            review_A_w1_only=sum(
                b["scene"] == "A" and b["root"] not in revisited for b in reviews
            ),
            review_BC_hit=len(winners),
            review_BC_hit_kept=sum(b["reviewed"] for b in winners),
            usd_net=net / 1e7,
            usd_extra=added * sum(old) / len(old) / 1e7 if added else 0.0,
            fast_wave_why_tokens=0
            if reviews
            else sum(
                why_tokens(items[x["batch"], "draft"]["response"]["text"]) for x in log
            ),
            F2_plus=sum(s.startswith("F") and s != "F1" for s in sources),
            **{f + "_point": sum(x["values"][f] for x in seats) for f in FIELDS},
        )
        if not reviews:
            assert wave["v5_patch_rows"] == wave["removed_patch_rows"]


# ===========================================================
#                      Policy Simulation
# ===========================================================
def simulate(area, stage):
    """Evaluate the review policies on one sealed pool."""
    root = STAGES[stage]
    folder = OUT / area.name
    batches = visits(area)
    refs = visits(area, "v4_clean")
    truth = {r["id"]: r for r in read(root / "blind/settled.json.gz")}
    support = evidence(batches, refs, truth)
    lookup = {p["id"]: p for b in batches for p in b["original"] + b["patch"]}
    items = requests(root, batches)
    tape = packets(area, stage)
    seal = read(root / "sealed.json")
    record = (seal["pools"][area.name] if stage == 3 else seal)["arms"][TRACK]
    assert sum(len(s) for _, _, _, s in tape) == record["static"]
    results = {}
    for rule in RULES:
        data = read(folder / (rule + ".json.gz"))
        log = data["log"]
        removed = {x["batch"] for x in log if x["actual"] and not x["slow"]}
        extra = {x["batch"] for x in log if x["slow"] and not x["actual"]}
        counts = estimate(data["seats"], lookup, truth, support)
        actual = sum(x["actual"] for x in log)
        fast_slots = {
            x["batch"]: set() for x in log if not x["slow"] and rule != "deep_react"
        }
        for seat in data["seats"]:
            if seat["batch"] in fast_slots:
                fast_slots[seat["batch"]].add(lookup[seat["candidate"]]["slot"])
        cost = account(batches, items, removed, extra, fast_slots)
        waves = timing(area, stage, items, tape, removed, extra)
        describe_waves(waves, batches, data, truth, items, lookup)
        assert abs(sum(w["usd_net"] for w in waves) - cost["net"] / 1e7) < 1e-8
        assert (
            abs(sum(w["usd_extra"] for w in waves) - cost.get("extra_tenths", 0) / 1e7)
            < 1e-8
        )
        if stage != 1:
            for w, original in zip(waves, record["pipeline"], strict=True):
                assert abs(w["wire"] - original["static_s"]) < 1e-5
        assert cost["original"] == record["cost"]["tenths"]
        assert counts["F"] == record["formal"]
        if rule == "deep_react":
            assert counts["measured"] == counts["F"] and not removed and not extra
            assert cost["cached"] == record["cost"]["cached"]
        results[rule] = dict(
            **counts,
            visits=len(log),
            reviews=actual - len(removed) + len(extra),
            actual=actual,
            removed=len(removed),
            extra=len(extra),
            cost=cost,
            waves=waves,
        )
        save(folder / (rule + "_assessed.json.gz"), data)
    return {
        "runtime": read(area / "remote.json")["runtime"],
        "control": benchmark(area, stage, refs, truth),
        "rules": results,
    }


# ===========================================================
#                Policy Selection & Entry Point
# ===========================================================
def choose(pools):
    """Preserve training yield before minimizing spend. No final-pool statistics here."""
    if set(pools) != {STAGES[i].name for i in (1, 2)}:
        raise ValueError("only stages 1 and 2 select the policy")

    def total(rule, key):
        """Aggregate one policy statistic over the selected pools."""
        return sum(p["rules"][rule]["outcomes"][key]["point"] for p in pools.values())

    scores = {}
    for rule in ("A", "B", "C"):
        ratios = {k: total(rule, k) / total("deep_react", k) for k in FIELDS[:4]}
        deficit = max(0, *[(0.95 if k == "T" else 0.90) - v for k, v in ratios.items()])
        price = (
            sum(
                p["rules"][rule]["cost"]["net"]
                + p["rules"][rule]["cost"].get("extra_tenths", 0)
                for p in pools.values()
            )
            / 1e7
        )
        scores[rule] = {"retention": ratios, "deficit": deficit, "usd": price}
    selected = min(scores, key=lambda k: (scores[k]["deficit"], scores[k]["usd"], k))
    return {"selected": selected, "scores": scores}


def main(mode):
    """Run the requested simulation stages and collect their results."""
    out = {area.name: simulate(area, i) for i in stages_for(mode) for area in areas(i)}
    if mode == "select":
        selection = choose(out)
        path = OUT / "selection.json"
        if path.exists():
            assert read(path) == selection
        else:
            save(path, selection)
        note(selection)
    else:
        from crystal_editor.agent.v6_policy import DEFAULT_RULE

        assert read(OUT / "selection.json")["selected"] == DEFAULT_RULE
    save(OUT / (mode + ".json"), out)
    for name, p in out.items():
        for key, x in p["rules"].items():
            note(
                name,
                key,
                x["reviews"],
                x["extra"],
                x["measured"],
                round(x["outcomes"]["T"]["point"], 2),
            )


if __name__ == "__main__":
    main(sys.argv[1])
