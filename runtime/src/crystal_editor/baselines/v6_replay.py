"""Read-only fixed-frontier replay. The allocator never sees settled labels."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import defaultdict

from crystal_editor.agent.editor_engine import note, read, save
from crystal_editor.agent.v6_policy import RULES, Lineage, lineage, review, tier
from crystal_editor.memory import v4_select
from crystal_editor.memory.v3_select import Quota
from crystal_editor.physics.v5_scope import RUN, STAGES
from crystal_editor.tools.v5_program import deep_slots, pool, problem


# ===========================================================
#                     Replay Paths & Track
# ===========================================================
OUT = RUN / "scratch/v6_fusion"
TRACK = "v5_react"


# ===========================================================
#                     Sealed Visit Loading
# ===========================================================
def areas(stage):
    """Locate the sealed pool directories for the selected stage."""
    root = STAGES[stage]
    assert (root / "sealed.json").exists()
    if stage < 3:
        return [root]
    return [root / "pools" / f"pool{i}" for i in range(1, 6)]


def visits(area, arm=TRACK):
    """Read the visits in dispatch sequence."""
    paths = (area / "search" / arm / "seats").glob("*.gz")
    return sorted(map(read, paths), key=lambda x: x["seq"])


# ===========================================================
#               Proposal Reconstruction & Replay
# ===========================================================
def offer(b, used, slow):
    """Reconstruct the candidate pool for a fast or reviewed visit."""
    # 只采用历史上实际发生的合法修订。缺少复审记录时保留首稿，阶段一沿用无锁设置。
    if slow and b["reviewed"]:
        ps = b["proposals"]
    else:
        ps = [p for p in pool(b["original"], []) if not problem(p)]
    row = {k: b[k] for k in ("root", "scene", "seq", "id", "wave")}
    row.update(root_load=used, proposals=ps)
    # 复用分席前记录的有向宽松骨架匹配，方向与原分席器一致。
    row["scores"] = [
        v4_select.score(row, p, p["static"], p["card"][1][-1] == "1") for p in ps
    ]
    if ps == b["proposals"] and used == b["root_load"]:
        assert row["scores"] == b["scores"]
    return row


def replay(area, batches, rule, shared):
    """Replay the allocator at a fixed frontier under one policy."""
    quota = Quota()
    quota.tracker.structures = shared
    history = []
    previous = defaultdict(list)
    selected = []
    log = []
    profiles = {
        k: read(
            (STAGES[3] if area.parent.name == "pools" else area)
            / "search/profiles"
            / (k + ".json.gz")
        )["xyz"]
        for k in {b["root"] for b in batches}
    }
    # 固定每波实际访问的母体和派发总数，只重新决定复审与入选席位。
    for w in (1, 2, 3):
        block = [b for b in batches if b["wave"] == w]
        target = sum(b["k"] for b in block)
        inputs = []
        for b in block:
            key = b["root"]
            used = quota.used(profiles[key])
            state = lineage(w, previous[key]) if rule == "B" else Lineage()
            slow = review(rule, w, used, state, b["original"])
            row = offer(b, used, slow)
            inputs.append(row)
            log.append(
                {
                    "batch": b["id"],
                    "wave": w,
                    "root": key,
                    "used": used,
                    "slow": slow,
                    "actual": b["reviewed"],
                }
            )
            if rule == "deep_react":
                assert used == b["root_load"] and slow == b["reviewed"]
        chosen = v4_select.allocate(inputs, history, quota, target)
        if chosen is None:
            raise ValueError(f"Unsupported standby demand {area.name} {rule} wave {w}")
        for b, row in zip(block, chosen, strict=True):
            if rule == "deep_react":
                assert all(
                    row[k] == b[k]
                    for k in ("choices", "order", "modes", "prior_counts")
                )
            locked = deep_slots(b["original"])
            if "locked" in b:
                assert locked == b["locked"]
            for i, order in zip(row["choices"], row["order"], strict=True):
                p = row["proposals"][i]
                selected.append(
                    {
                        "batch": b["id"],
                        "root": b["root"],
                        "wave": w,
                        "order": order,
                        "scene": b["scene"],
                        "candidate": p["id"],
                        "tier": tier(p, locked),
                        "origin": p["origin"],
                    }
                )
            # 防止重复派发只需已派子代数量，无需引入其盲评结果。
            history.append(dict(row, formals=[{"id": ""}] * row["k"]))
            previous[b["root"]].append(b)
    return {"log": log, "seats": selected}


# ===========================================================
#                 Stage Selection & Execution
# ===========================================================
def run(stages):
    """Replay all requested stages and save the resulting seat records."""
    for stage in stages:
        for area in areas(stage):
            shared = {}
            batches = visits(area)
            for rule in RULES:
                output = replay(area, batches, rule, shared)
                save(OUT / area.name / (rule + ".json.gz"), output)
                note(
                    area.name,
                    rule,
                    len(output["seats"]),
                    sum(x["slow"] for x in output["log"]),
                )


def stages_for(mode):
    """Translate a simulation mode to its evaluation stages."""
    if mode == "select":
        return (1, 2)
    if mode == "test" and (OUT / "selection.json").is_file():
        return (3,)
    raise ValueError("run select before test")


if __name__ == "__main__":
    import sys

    run(stages_for(sys.argv[1]))
