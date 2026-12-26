"""Control-only proposal and allocation loop."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter

from crystal_editor.agent.v4_search import deliver, record
from crystal_editor.baselines.nollm_policy import draft, parents
from crystal_editor.llm import editor_protocol
from crystal_editor.memory import v4_select
from crystal_editor.memory.v3_select import Quota
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.edits import pack


# ===========================================================
#                       Static Screening
# ===========================================================
STATIC = "parents"


def candidates(tasks, profiles, history, packets, area, previous=None):
    """Construct and screen deterministic proposals for each root."""
    drafts = []
    for t in tasks:
        path = (
            area / ("extra_drafts" if previous else "drafts") / (t["id"] + ".json.gz")
        )
        b = draft(
            t,
            profiles[t["root"]],
            history,
            editor_protocol.MP,
            previous=previous[t["root"]] if previous else None,
        )
        record(packets.audit, path.parent, path.name, b)
        verify(b)
        drafts.append(b)
    items = [
        {"id": f"{b['id']}_s{i}", "xyz": p["xyz"]}
        for b in drafts
        for i, p in enumerate(b["proposals"])
    ]
    stats = []
    for j in range(0, len(items), 80):
        stats.extend(packets.run(area, STATIC, items[j : j + 80]))
    result = []
    offset = 0
    for b in drafts:
        end = offset + len(b["proposals"])
        result.append(v4_select.prepare(b, stats[offset:end], profiles[b["root"]]))
        offset = end
    assert offset == len(stats)
    return result


# ===========================================================
#                   Capacity & Reservations
# ===========================================================
def capacity(block, history, quota, n):
    """Probe allocation capacity without committing reservations."""
    attempted = v4_select.allocate(block, history, quota, n, inspect_partial=True)
    return {
        "requested": n,
        "available": sum(b["k"] for b in attempted),
        "roots": len(block),
        "static": sum(len(b["proposals"]) for b in block),
        "scene": dict(Counter(b["scene"] for b in attempted for _ in b["choices"])),
        "modes": dict(Counter(m for b in attempted for m in b["modes"])),
        "before": dict(Counter(quota.tracker.counts.values())),
        "rejections": dict(
            Counter(r for b in attempted for r in b["rejections"].values())
        ),
        "gated": sum(
            1
            for b in block
            for s in b["scores"]
            if s and not s["main"] and not s["explore"]
        ),
    }


def reserve(quota, rows):
    """Commit the selected framework uses to the shared quota."""
    for _, xyz in sorted(
        (o, b["proposals"][i]["xyz"])
        for b in rows
        for o, i in zip(b["order"], b["choices"], strict=True)
    ):
        assert quota.used(xyz) < 5
        quota.add(xyz)


# ===========================================================
#              Control Extensions & Wave Dispatch
# ===========================================================
def extend(plan, block, profiles, history, quota, n, packets, area):
    """One additional batch, reserved for roots with residual physical capacity."""
    assert len(plan) == len(block)
    provisional = v4_select.allocate(block, history, quota, n, inspect_partial=True)
    trial = Quota()
    trial.tracker = quota.tracker.fork()
    reserve(trial, provisional)
    tasks = []
    lookup = {}
    for t, b in zip(plan, provisional, strict=True):
        root = t["root"]
        assert root == b["root"]
        if b["k"] == 4:
            continue
        own = [x for x in history if x["root"] == root]
        if not any(trial.used(pack(c)) < 5 for _, c in parents(profiles[root], own)):
            continue
        name = t["id"] + "_more"
        tasks.append(dict(t, id=name, batch_id=name))
        lookup[root] = b
    extra = candidates(tasks, profiles, history, packets, area, previous=lookup)
    by_root = {b["root"]: b for b in extra}
    for b in block:
        if b["root"] in by_root:
            more = by_root[b["root"]]
            b["batch_sizes"] = [len(x["proposals"]) for x in (b, more)]
            assert max(b["batch_sizes"]) <= 10
            for field in ("proposals", "static", "scores"):
                b[field] = b[field] + more[field]
    selected = v4_select.allocate(block, history, quota, n, inspect_partial=True)
    reserve(quota, selected)
    detail = {
        "initial": sum(b["k"] for b in provisional),
        "extra_batches": len(extra),
        "extra_static": sum(len(b["proposals"]) for b in extra),
        "extra_formal": sum(
            i >= b["batch_sizes"][0]
            for b in selected
            if "batch_sizes" in b
            for i in b["choices"]
        ),
    }
    return selected, detail


def wave(arm, panel, profiles, history, quota, packets, area, number, n, active):
    """Plan, allocate and dispatch one control wave."""
    plan = v4_select.schedule(
        panel, profiles, history, quota, arm, number, frontier=active
    )
    block = candidates(plan[:active], profiles, history, packets, area)
    # 席位不足时依原顺序每次增补两根，全部母体用尽后才追加替位候选。
    while (selected := v4_select.allocate(block, history, quota, n)) is None:
        standby = plan[len(block) : len(block) + 2]
        if not standby:
            selected, _ = extend(
                plan, block, profiles, history, quota, n, packets, area
            )
            break
        block.extend(candidates(standby, profiles, history, packets, area))
    assigned = sum(b["k"] for b in selected)
    rows = deliver(selected, assigned, packets, area)
    verify(rows)
    history.extend(rows)
    return rows
