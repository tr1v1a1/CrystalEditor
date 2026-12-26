"""Single post-seal union purge and evaluation."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import numpy as np

from crystal_editor.physics.blind_gap import fit, predict, raw, records, validation
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.physics.editor_split import load, note, store


# ===========================================================
#                 Union Purge & Gap Evaluation
# ===========================================================
def resolve(block, reference, split, features):
    """Purge the union of affected families and score every sealed candidate."""
    removed = set()
    touched = set()
    assert block["sealed"] is True
    for shard in block["audits"]:
        ids = set().union(*(shard[k] for k in ("exact_ratio", "forward", "reverse")))
        assert {split["groups"][k] for k in ids} == set(shard["removed"])
        removed.update(shard["removed"])
        touched.update(ids)
    targets = block["rows"]
    ratios = {ratio(x["final"][1]) for x in targets.values()}
    panel = {ratio(x[1]) for x in block["panel"].values()}
    # 训练、校准和验证共用同一份剔除清单，受影响的结构家族整组移除。
    assignment = records(reference, split, removed)
    clean = set().union(
        *(assignment[k] for k in ("training", "calibration", "validation"))
    )
    assert not clean & touched
    assert {ratio(reference[k][0][1]) for k in clean}.isdisjoint(ratios | panel)
    assert {split["groups"][k] for k in clean}.isdisjoint(removed)
    fitted, metadata = fit(reference, split, features, removed)
    metadata.update(
        measured=len(targets),
        distinct_ratios=len(ratios),
        panel=len(block["panel"]),
        overlaps_post_purge={
            "final_ratio": 0,
            "final_anonymous_forward": 0,
            "final_anonymous_reverse": 0,
            "panel_parent_ratio": 0,
            "panel_parent_wide": 0,
        },
    )
    ids = sorted(targets)
    estimates = predict(fitted, [targets[k]["features"] for k in ids])
    assert all(0 <= p <= 1 for p in estimates)
    fold = assignment["validation"]
    test = np.asarray([features[k] for k in fold])
    labels = np.asarray([reference[k][1] for k in fold], dtype=int)
    unscaled = raw(fitted[0], test)
    calibrated = predict(fitted, test)
    assert metadata["raw"] == validation(labels, unscaled)
    assert metadata["calibrated"] == validation(labels, calibrated)
    return {
        "metadata": metadata,
        "validation_pairs": [
            [int(v), float(a), float(b)]
            for v, a, b in zip(labels, unscaled, calibrated, strict=True)
        ],
        "probabilities": dict(zip(ids, map(float, estimates), strict=True)),
        "removed": sorted(removed),
        "retained": sorted(clean),
    }


# ===========================================================
#                   Sealed Input Processing
# ===========================================================
def main():
    """Load sealed shards and persist the common evaluation."""
    reference = load("reference")
    split = load("group_split")
    features = load("g_validation")["features"]
    block = load("scoring")
    results = resolve(block, reference, split, features)
    store("primary_gap", results)
    note(
        "validated",
        results["metadata"]["calibrated"]["n"],
        "predictions",
        len(results["probabilities"]),
    )


if __name__ == "__main__":
    main()
