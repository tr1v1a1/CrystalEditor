"""Per-track frontier and wave-wide allocation. No search model receives these scores."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter

from pymatgen.core import Structure

from crystal_editor.llm.editor_protocol import dump
from crystal_editor.memory.v3_select import best, children, cost, merit, penalty
from crystal_editor.physics.editor_geometry import WIDE, same
from crystal_editor.tools.editor_tools import primitive


# ===========================================================
#                        Wave Frontier
# ===========================================================
def schedule(panel, profiles, history, quota, arm, wave, *, frontier=12):
    """Schedule active roots using prior results and framework load."""
    latest = {}
    for b in history:
        assert b["arm"] == arm and b["wave"] < wave and b["pool"] == "val"
        if b["choices"]:
            latest[b["root"]] = best(b)
    tasks = []
    for r in panel:
        key = r["id"]
        parent = latest.get(key)
        initial = quota.used(profiles[key]["xyz"])
        load, score, unlock = initial, 0.2, False
        if parent:
            p = parent["proposals"][parent["choice"]]
            s = parent["result"]
            load = quota.used(p["xyz"])
            unlock = (
                load == 4
                and s["valid"]
                and s["ed"] < 0
                and s["saved"]["label"] != "trivial"
                and all(s["quality"].values())
            )
            score = (
                merit(s, p["mp_known"])
                + (0 if unlock else penalty(load))
                + 0.04 * (wave - parent["wave"] - 1)
            )
        name = f"val_{arm}_{key}_{wave}"
        tasks.append(
            {
                "id": name,
                "batch_id": name,
                "root": key,
                "arm": arm,
                "wave": wave,
                "pool": "val",
                "objective": "general",
                "scene": r["scene"],
                "load": load,
                "root_load": initial,
                "unlocked": unlock,
                "priority": score,
                "lineage": [parent["id"]] if parent else [],
            }
        )
    if wave > 1:
        tasks.sort(
            key=lambda t: (
                t["load"] > 3 and not t["unlocked"],
                t["priority"],
                t["root"],
            )
        )
        # 原始调度以 12 根为起点，预留 28 个派发席位。
        chosen = tasks[:frontier]

        def room(t):
            """Limit available seats by both root and framework capacity."""
            return min(4, 5 - t["load"])

        for t in tasks[frontier:]:
            if sum(map(room, chosen)) * 3 >= 7 * frontier:
                break
            j = min(range(len(chosen)), key=lambda i: (room(chosen[i]), -i))
            if room(t) > room(chosen[j]):
                chosen[j] = t
        tasks = [t for t in tasks if t in chosen] + [
            t for t in tasks if t not in chosen
        ]
    return [dict(t, seq=i + len(history)) for i, t in enumerate(tasks)]


# ===========================================================
#                    Static Proposal Scores
# ===========================================================
def score(b, p, s, escaped):
    """Score one measured proposal for main and exploratory allocation."""
    ed = s["ed"]
    pos = s["conventional"]["label"] != "trivial"
    views = {s[k]["label"] for k in ("saved", "primitive", "conventional")}
    main = not (b["scene"] == "A" and not pos and ed > 0.025)
    explore = (
        len(views) > 1
        or (b["scene"] == "A" and pos and 0.025 < ed <= 0.045)
        or (b["root_load"] >= 4 and escaped and ed <= 0.025)
    )
    tier = (
        0
        if pos and ed <= 0.005
        else 1
        if pos and ed <= 0.025
        else 2
        if ed <= 0.025
        else 3
    )
    return {
        "main": main,
        "explore": explore,
        "framework_escaped": escaped,
        "utility": [p["mp_known"], tier, cost(s, p["mp_known"])],
    }


def prepare(row, stats, profile):
    """Attach per-slot static measurements and allocation scores."""
    root = primitive(Structure(*profile["xyz"]))
    scores = []
    for p, s in zip(row["proposals"], stats, strict=True):
        escaped = not same(primitive(Structure(*p["xyz"])), root, WIDE)
        scores.append(score(row, p, s, escaped) if "ed" in s else None)
    return dict(row, static=stats, scores=scores)


# ===========================================================
#                  Cross-Root Seat Allocation
# ===========================================================
def allocate(block, history, quota, n, *, inspect_partial=False):
    """Run on a fork. A capacity inspection never consumes reservations.

    Args:
        block: One scored proposal batch per active root.
        history: Earlier dispatches used to prevent repeat submissions.
        quota: Framework tracker updated only on a complete allocation.
        n: Planned formal seats.
        inspect_partial: Report available capacity without reserving seats.

    Returns:
        Annotated batches, or None if a required full allocation cannot be met.

    Raises:
        AssertionError: Roots repeat or a framework exceeds the dispatch cap.
    """
    assert len({b["root"] for b in block}) == len(block)
    # 试排只修改配额副本，整波分配成功后再写回，避免失败的试排占用骨架。
    tracker = quota.tracker.fork()
    out = [
        dict(b, choices=[], prior_counts=[], order=[], modes=[], selectors={})
        for b in block
    ]
    seen = {
        (r["root"], dump(r["proposals"][r["choice"]]["xyz"]))
        for b in history
        for r in children(b)
    }
    offers = sorted(
        (s["utility"], b["seq"], j, i)
        for i, b in enumerate(out)
        for j, s in enumerate(b["scores"])
        if s
    )
    counts = Counter()
    reasons = {}
    # 按约 90/10 分席。先留一成探索席，再按静态主序分配，余缺由探索候选补足。
    for mode, target in (
        ("explore", max(1, round(n * 0.1))),
        ("main", n),
        ("explore", n),
    ):
        for _, _, j, i in offers:
            if counts.total() == target:
                break
            b = out[i]
            if j in b["choices"] or not b["scores"][j][mode]:
                continue
            p = b["proposals"][j]
            key = (b["root"], dump(p["xyz"]))
            # 每根每波至多 4 席，同一匿名骨架跨波累计至多 5 席，两项限制同时生效。
            if len(b["choices"]) >= 4:
                reasons[i, j] = "root_cap"
                continue
            if key in seen:
                reasons[i, j] = "redispatch"
                continue
            c = Structure(*p["xyz"])
            used = tracker.counts[tracker.identify(c)]
            if used >= 5:
                reasons[i, j] = "framework_cap"
                continue
            tracker.add(c)
            seen.add(key)
            b["order"].append(counts.total())
            b["modes"].append(mode)
            b["choices"].append(j)
            b["prior_counts"].append(used)
            counts[mode] += 1
    if counts.total() != n and not inspect_partial:
        return None
    assert max(tracker.counts.values(), default=0) <= 5
    for i, b in enumerate(out):
        b["k"] = len(b["choices"])
        b["rejections"] = {str(j): v for (a, j), v in reasons.items() if a == i}
    if not inspect_partial:
        quota.tracker = tracker
    return out
