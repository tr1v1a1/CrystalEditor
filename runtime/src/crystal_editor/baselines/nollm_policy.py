"""Two deterministic generators. Only a root's own public measurements are eligible."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import random
from collections import Counter

from pymatgen.core import Structure

from crystal_editor.baselines import rules
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.editor_tools import composition_key, formal
from crystal_editor.tools.edits import ALLOWED, build, groups_for, pack, unpack


# ===========================================================
#                     Control Arms & Seed
# ===========================================================
RULE = "no_llm_rule"
OPEN = "no_llm_open"
ARMS = (RULE, OPEN)
SEED = 511275


# ===========================================================
#             Parent Selection & Edit Enumeration
# ===========================================================
def parents(profile, history):
    """Yield the root and eligible relaxed handles from its own history."""
    children = [s for b in history for s in b["formals"]]
    # 只按本根有效子代的保存胞分类和能量选父体，同能时按派发次序，不读取盲评命中。
    eligible = [
        (s["ed"], i)
        for i, s in enumerate(children, 1)
        if s["valid"] and s["saved"]["label"] != "trivial"
    ]
    if eligible:
        _, rank = min(eligible)
        yield f"F{rank}", Structure.from_dict(children[rank - 1]["final"])
    yield "R", unpack(profile["xyz"])


def extended(parent):
    """Broaden the element domain only after the native catalog runs out."""
    groups, _, _ = groups_for(parent)
    choices = []
    for group in groups:
        old = parent[group[0]].specie.symbol
        for new in rules.similar(old):
            choices.append((rules.value(old, new), list(group), new))
    for _, sites, element in sorted(choices):
        yield [["set", sites, element]]


def programs(t, sources):
    """Enumerate edits using the selected deterministic policy."""
    if t["arm"] == RULE:
        for handle, cell in sources:
            for act in sorted(rules.rule_catalog(cell), key=rules.score):
                ops = [["set", e["sites"], e["to"]] for e in act["edits"]]
                yield handle, cell, ops, act["operation"]
    else:
        assert t["arm"] == OPEN
        rng = random.Random(f"{SEED}-{t['root']}-{t['wave']}-{OPEN}")
        for handle, cell in sources:
            for ops in rules.broad(cell, rng, t["scene"] == "B"):
                yield handle, cell, ops, "broad"
    for handle, cell in sources:
        for ops in extended(cell):
            yield handle, cell, ops, "broad_substitution"


# ===========================================================
#                  Control Draft Construction
# ===========================================================
def draft(task, profile, batches, mp, *, previous=None):
    """Build a control draft while tracking repeats and exhausted choices."""
    assert task["arm"] in ARMS and task["root"] == profile["id"]
    assert all(b["arm"] == task["arm"] and b["wave"] < task["wave"] for b in batches)
    own = [b for b in batches if b["root"] == task["root"]]
    verify(own)
    sources = list(parents(profile, own))
    used = {ratio(profile["xyz"][1])}
    used.update(ratio(p["xyz"][1]) for b in own for p in b["proposals"])
    strategy = task
    if previous is not None:
        assert all(previous[k] == task[k] for k in ("root", "wave", "arm"))
        used.update(ratio(p["xyz"][1]) for p in previous["proposals"])
        strategy = dict(task, arm=RULE)
    proposals = []
    skipped = Counter()
    for handle, cell, ops, origin in programs(strategy, sources):
        if t_sub := (strategy["arm"] == RULE or origin == "broad_substitution"):
            symbols = [s.specie.symbol for s in cell]
            for op, sites, element in ops:
                assert op == "set"
                for i in sites:
                    symbols[i] = element
            key = ratio(symbols)
            fraction = tuple((s, round(n / sum(v for _, v in key), 12)) for s, n in key)
            if key in used or mp.counts[fraction]:
                skipped["repeat" if key in used else "MP"] += 1
                continue
        try:
            new = build(cell, ops)
        except ValueError:
            skipped["invalid"] += 1
            continue
        xyz = pack(new)
        if t_sub:
            assert symbols == xyz[1] and composition_key(new) == fraction
        key = ratio(xyz[1])
        if key in used:
            skipped["repeat"] += 1
            continue
        if mp.counts[composition_key(new)]:
            skipped["MP"] += 1
            continue
        assert set(xyz[1]) <= set(ALLOWED)
        used.add(key)
        proposals.append(
            {
                "program": [handle, ops],
                "origin": origin,
                "slot": len(proposals),
                "formula": new.composition.reduced_formula,
                "xyz": xyz,
                "mp_known": False,
                "common": formal(new)["common"].get("balanced") is True,
            }
        )
        if len(proposals) == 10:
            break
    if len(proposals) < 10 and strategy["arm"] == OPEN:
        raise ValueError("open failed to fill " + task["id"])
    row = {
        **task,
        "proposals": proposals,
        "skipped": dict(skipped),
        "max_new": 0,
        "explore": False,
        "preferred": sources[0][0],
    }
    verify(row)
    return row
