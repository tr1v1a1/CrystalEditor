"""Union scoring for sealed tracks. No imports from the search controller."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import defaultdict

from pymatgen.core import Structure

from crystal_editor.agent.editor_engine import read
from crystal_editor.memory.v3_select import children
from crystal_editor.physics.blind_fit import resolve
from crystal_editor.physics.blind_outcomes import settle, thresholds
from crystal_editor.physics.v5_final_results import ARMS
from crystal_editor.tools.edits import pack


# ===========================================================
#                  Compact Evaluation Records
# ===========================================================
def compact(row):
    """Select the result fields needed for blind evaluation."""
    assert "rank" in row
    state = row["result"]
    picked = row["proposals"][row["choice"]]
    res = {
        k: row[k]
        for k in (
            "id",
            "seq",
            "pool",
            "objective",
            "arm",
            "wave",
            "root",
            "scene",
            "choice",
            "selectors",
            "explore",
            "proposals",
            "lineage",
        )
    }
    if "rank" in row:
        res.update({k: row[k] for k in ("batch_id", "rank", "k", "choices")})
    res.update(
        raw=picked["xyz"],
        raw_formula=picked["formula"],
        mp_known=picked["mp_known"],
        common=picked["common"],
        valid=state["valid"],
    )
    res["static"] = [
        {k: s[k] for k in ("ed", "mu", "conventional", "filling") if k in s}
        for s in row["static"]
    ]
    if state["valid"]:
        for key in (
            "energy",
            "ed",
            "sg",
            "mu",
            "filling",
            "fmax",
            "odd",
            "condensed",
            "quality",
            "saved",
            "primitive",
            "conventional",
        ):
            res[key] = state[key]
        for key in ("input", "final"):
            res[key] = pack(Structure.from_dict(state[key]))
        assert state["quality"] == {
            "original_valid": True,
            "original_generalized_force": state["optimizer"]["filtered_fmax"] < 0.1,
            "cartesian_force": state["fmax"] < 0.1,
            "same_final_energy_binding": abs(state["energy"] - state["static_energy"])
            <= 1e-5,
        }
        assert (
            len(state["mu"])
            == len(state["nn"])
            == len(state["cn"])
            == len(res["final"][1])
        )
        assert abs(sum(c["weight"] for c in state["mixture"]) - 1) < 1e-5
        assert (
            abs(
                sum(c["weight"] * c["epa"] for c in state["mixture"])
                + res["ed"]
                - res["energy"]
            )
            < 1e-5
        )
        for name in ("saved", "primitive", "conventional"):
            p = state[name]["p"]
            assert (
                abs(sum(p.values()) - 1) < 1e-5
                and max(p, key=p.get) == state[name]["label"]
            )
    else:
        assert "final" not in state
    res["possible_strict"] = thresholds(res)[0]
    return res


# ===========================================================
#                     Seat Reconstruction
# ===========================================================
def flatten(batches, limits=None, *, arms=ARMS):
    """Stable dispatch order and every visit, including those that got no F."""
    tracks = defaultdict(list)
    for b in batches:
        tracks[b["arm"]].append(b)
    expected = set(arms if limits is None else limits)
    assert expected and set(tracks) == expected <= set(arms)
    data = {}
    for arm in arms:
        if arm not in expected:
            continue
        track = []
        visits = []
        for b in sorted(tracks[arm], key=lambda x: x["seq"]):
            proposals = [
                {
                    k: p[k]
                    for k in (
                        "program",
                        "formula",
                        "xyz",
                        "mp_known",
                        "common",
                        "origin",
                        "slot",
                    )
                }
                for p in b["proposals"]
            ]
            visit = {
                k: b[k]
                for k in (
                    "id",
                    "root",
                    "arm",
                    "pool",
                    "wave",
                    "lineage",
                    "k",
                    "choices",
                    "max_new",
                )
            }
            if "exhausted_reserves" in b:
                visit["exhausted_reserves"] = b["exhausted_reserves"]
            if "batch_sizes" in b:
                visit["batch_sizes"] = b["batch_sizes"]
            visits.append(dict(visit, proposals=proposals))
            for row in children(b):
                row["proposals"] = proposals
                track.append(((row["wave"], b["order"][row["rank"] - 1]), row))
        assert (
            len({key for key, _ in track})
            == len(track)
            == (limits[arm] if limits else 96)
        )
        for seq, (_, row) in enumerate(sorted(track)):
            out = compact(dict(row, seq=seq))
            if seq == 0:
                out["visits"] = visits
            assert row["id"] not in data
            data[row["id"]] = out
    return data


# ===========================================================
#                   Sealed Track Collection
# ===========================================================
def collect(roots):
    """Accept only sealed, disjoint (pool, arm) runs with identical within-pool panels."""
    records, panels = {}, {}
    for root in roots:
        if not (root / "sealed.json").is_file():
            raise RuntimeError("Search still open")
        conf, seal = read(root / "config.json"), read(root / "sealed.json")
        key, arm = f"pool{conf['pool']}", conf["track"]
        if (key, arm) in panels:
            raise ValueError("Duplicate track")
        if any(panel != conf["panel"] for (k, _), panel in panels.items() if k == key):
            raise ValueError("Unequal panels")
        panels[key, arm] = conf["panel"]
        batches = [read(p) for p in (root / "search" / arm / "seats").glob("*.json.gz")]
        limit = sum(w["assigned"] for w in seal["waves"])
        for k, r in flatten(batches, {arm: limit}, arms=(arm,)).items():
            assert k not in records
            records[k] = dict(r, pool=key)
    return records


# ===========================================================
#                    Joint Blind Evaluation
# ===========================================================
def joint(roots, panel, shards, reference, split, features):
    """Merge disjoint post-seal shards. Purge and fit exactly once on all arms.

    Args:
        roots: Sealed run directories.
        panel: Parent geometries keyed by root.
        shards: Disjoint geometry and physical evaluation results.
        reference: Reference records available only after sealing.
        split: Reference family and partition assignments.
        features: Input features for the post-seal fit.

    Returns:
        Settled outcome rows and the joint evaluation record.

    Raises:
        RuntimeError: A search is still open.
        ValueError: Duplicate tracks or unequal panels were supplied.
        AssertionError: Evaluation shards overlap or leave gaps.
    """
    data = collect(roots)
    assert data and {r["root"] for r in data.values()} <= set(panel)
    geometries, physical, checks = {}, {}, []
    for shard in shards:
        target = geometries if "purge" in shard else physical
        if target is geometries:
            assert shard["roots"] == len(panel) and shard["reference"] == len(reference)
            checks.append(shard["purge"])
        assert target.keys().isdisjoint(shard["rows"])
        target.update(shard["rows"])
    assert data.keys() == physical.keys()
    assert set(geometries) == {k for k, v in data.items() if v["valid"]}
    scores = {
        k: {"final": data[k]["final"], "features": g["features"]}
        for k, g in geometries.items()
    }
    # 各轨几何先取并集再统一去污染，只拟合一次带隙模型，保证各轨评分可比。
    primary = resolve(
        dict(sealed=True, rows=scores, panel=panel, audits=checks),
        reference,
        split,
        features,
    )
    return settle(data, physical, geometries, primary["probabilities"]), primary
