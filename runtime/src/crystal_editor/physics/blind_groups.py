"""Post-freeze geometry audit. Checks every measured final, including unsuccessful edits.

A shard owns entire (pool, objective, arm) tracks. Every shard checks against
the full set of reference structures and the union of all experiment roots.
No reference label, learned weight or proposal text is needed for this pass.
"""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gc
from collections import defaultdict

from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Structure

from crystal_editor.physics.blind_gap import representation
from crystal_editor.physics.editor_geometry import (
    NARROW,
    WIDE,
    LatticeIndex,
    ratio,
    same,
)
from crystal_editor.physics.editor_split import (
    CORES,
    CTX,
    exclude,
    load,
    note,
    reduce_all,
    store,
)


# ===========================================================
#                  Reference Family Exclusion
# ===========================================================
def purge(reference, split, cells, formulas):
    """Exclude whole training, calibration and validation components in either direction."""
    by_group = split["groups"]
    active = {k for k, role in split["membership"].items() if role != "blocked"}
    assert active <= set(reference)
    touched = set(formulas) & active
    removed = {by_group[k] for k in touched}

    # 剩余连通分量内的记录仍须逐一核对，单个代表不能替代全部几何。
    def keep():
        """Keep only records outside the excluded families."""
        return {
            k: cell
            for k, cell in reference.items()
            if k in active and by_group[k] not in removed
        }

    forward = exclude(keep(), cells)
    removed.update(by_group[k] for k in forward)
    reverse = exclude(cells, keep(), True)
    removed.update(by_group[k] for k in reverse)
    retained = set(keep())
    assert retained.isdisjoint(touched | forward | reverse)
    assert {by_group[k] for k in retained}.isdisjoint(removed)
    assert len(retained) + sum(by_group[k] in removed for k in active) == len(active)
    return {
        "active": len(active),
        "exact_ratio": sorted(touched),
        "forward": sorted(forward),
        "reverse": sorted(reverse),
        "removed": sorted(removed),
        "retained": len(retained),
    }


# ===========================================================
#                     Geometry Assessment
# ===========================================================
def assess(k):
    """Compare one final structure with the reference and parent sets."""
    row = DATA[k]
    c = Structure(*row["final"])
    primitive = CELLS[k]
    formula = c.composition.reduced_formula
    matches = BUCKETS.get(formula, [])
    matched = next(
        (key for key in matches if StructureMatcher().fit(c, Structure(*REF[key]))),
        None,
    )
    novel = not matches
    result = {
        "composition_novel": novel,
        "structure_novel": matched is None,
        "reference_match": matched,
        "reference_count": len(matches),
        "anonymous_n": len(primitive),
        "features": representation(row["final"]),
    }
    if not (novel and row["possible_strict"]):
        return k, result
    root = ROOTS[row["root"]]
    target_refs = INDEX.candidates(primitive)
    target_roots = PANELS.candidates(primitive)
    for label, matcher in (("nominal", NARROW), ("wide", WIDE)):
        same_root = same(primitive, root, matcher)
        # K 沿用原实验的有向匹配顺序，避免交换参考晶格改变骨架计数。
        reference = next(
            (j for j in target_refs if same(primitive, INDEX.cells[j], matcher)), None
        )
        panel = next(
            (j for j in target_roots if same(primitive, ROOTS[j], matcher)), None
        )
        assert not same_root or panel is not None
        result[label] = {
            "reference": reference,
            "root": same_root,
            "panel": panel,
            "previous": [j for j in EARLIER[k] if same(primitive, CELLS[j], matcher)],
        }
    return k, result


# ===========================================================
#                       Shard Processing
# ===========================================================
def main():
    """Audit a geometry shard and save its purge evidence."""
    global DATA, CELLS, BUCKETS, REF, INDEX, PANELS, ROOTS, EARLIER
    task = load("geometries")
    DATA = task["rows"]
    REF = load("ref_cells")
    assert len(REF) == 5000 and task["sealed"] is True
    split = load("group_split")
    assert set(split["membership"]) == set(REF)
    BUCKETS = defaultdict(list)
    for k, x in REF.items():
        BUCKETS[Structure(*x).composition.reduced_formula].append(k)
    refs = reduce_all(REF.items())
    ROOTS = reduce_all(task["panel"].items())
    if task.get("check_panel"):
        # 对全部 5,000 条参考结构独立复查两个匹配方向，避免依赖旧筛查结果。
        assert not (
            {ratio(x[1]) for x in task["panel"].values()}
            & {ratio(x[1]) for x in REF.values()}
        )
        assert not exclude(ROOTS, refs)
        assert not exclude(refs, ROOTS, True)
        note("panel verified in both directions", len(ROOTS), len(refs))
    CELLS = reduce_all((k, r["final"]) for k, r in DATA.items())
    final_ratios = {ratio(r["final"][1]) for r in DATA.values()}
    targets = CELLS
    if task.get("purge_panel"):
        # v5 允许已知原型作为起点，未获正式席的母体也须纳入去污染。
        assert not task.get("check_panel")
        targets = {**CELLS, **{"parent/" + k: x for k, x in ROOTS.items()}}
        assert len(targets) == len(CELLS) + len(ROOTS)
        final_ratios.update(ratio(x[1]) for x in task["panel"].values())
    touched = {k for k, x in REF.items() if ratio(x[1]) in final_ratios}
    blocked = purge(refs, split, targets, touched)
    note("purged", len(blocked["removed"]), "components on shard", task["name"])
    INDEX = LatticeIndex(refs)
    PANELS = LatticeIndex(ROOTS)
    EARLIER = {}
    groups = defaultdict(list)
    for k, r in sorted(DATA.items(), key=lambda item: item[1]["seq"]):
        if not r["possible_strict"]:
            continue
        bucket = groups[r["pool"], r["objective"], r["arm"], len(CELLS[k])]
        EARLIER[k] = bucket.copy()
        bucket.append(k)
    result = {}
    gc.collect()
    with CTX.Pool(CORES) as pool:
        for k, rec in pool.imap_unordered(assess, list(DATA), chunksize=4):
            result[k] = rec
            if len(result) % 120 == 0:
                note("novelty", len(result), "/", len(DATA))
    assert result.keys() == DATA.keys()
    store(
        "geometry_results",
        {"rows": result, "purge": blocked, "roots": len(ROOTS), "reference": len(refs)},
    )
    note("done", len(result))


if __name__ == "__main__":
    main()
