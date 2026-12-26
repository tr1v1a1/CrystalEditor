"""Post-seal evidence for the joint purge. No labels or model weights are exported here."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations


# ===========================================================
#                     Reference Partitions
# ===========================================================
ROLES = ("training", "calibration", "validation")
REASONS = ("exact_ratio", "forward", "reverse")


# ===========================================================
#                      Joint Purge Audit
# ===========================================================
def audit_groups(split, checks, retained, removed, held, fitting):
    """Rebuild the union independently. Each reason counts only the first blocked stage per shard."""
    before = split["membership"]
    assert len(set(removed)) == len(removed) and len(set(retained)) == len(retained)
    retained = set(retained)
    removed = set(removed)
    groups = split["groups"]
    families = split["families"]
    assert set(before) == set(groups) == set(families)
    initial = {k for k in before if before[k] in ROLES}
    assert held <= (before.keys() - initial)
    triggers = {label: set() for label in REASONS}
    summaries = []
    for i, audit in enumerate(checks):
        groups_seen = set()
        counts = {}
        assert audit["active"] == len(initial)
        for label in REASONS:
            found = set(audit[label])
            assert len(found) == len(audit[label]) and found <= initial
            subset = {groups[k] for k in found}
            assert not subset & groups_seen
            groups_seen.update(subset)
            triggers[label].update(found)
            counts[label] = {"reference_rows": len(found), "components": len(subset)}
        assert groups_seen == set(audit["removed"])
        assert audit["retained"] == sum(groups[k] not in groups_seen for k in initial)
        summaries.append({"shard": i, "stages": counts, "retained": audit["retained"]})
    # 各分片先取触发记录的并集，再按整个连通分量剔除，避免漏掉关联结构。
    touched = set.union(*triggers.values())
    assert {groups[k] for k in touched} == removed
    excluded = {k for k in initial if groups[k] in removed}
    assert initial - excluded == retained and retained.isdisjoint(held | touched)
    role_summary = {}
    ledger = {}
    owners = {}
    family_owner = {}
    for k, role in before.items():
        now = role if k in retained else "blocked"
        assert owners.setdefault(groups[k], now) == now
        assert family_owner.setdefault(families[k], now) == now
        ledger[k] = {
            "group": groups[k],
            "wide_family": families[k],
            "before": role,
            "after": now,
            "held": k in held,
            "direct": [label for label, refs in triggers.items() if k in refs],
        }
    for role in (*ROLES, "blocked"):
        prior = {k for k in before if before[k] == role}
        after = {k for k in ledger if ledger[k]["after"] == role}
        assert fitting[role]["rows"] == len(after)
        assert fitting[role]["components"] == len({groups[k] for k in after})
        role_summary[role] = {
            "before": len(prior),
            "before_components": len({groups[k] for k in prior}),
            "removed": len(prior - after),
            "removed_components": len({groups[k] for k in prior - after}),
            "after": len(after),
            "after_components": len({groups[k] for k in after}),
        }
    return ledger, {
        "shards": summaries,
        "method": "Per shard: exact ratios, reference to final, final to reference. Entire connected components removed at each step. Counts across shards can overlap.",
        "by_role": role_summary,
        "trigger_ids": {k: len(v) for k, v in triggers.items()},
        "direct_hits": len(touched),
        "indirect_rows": len(excluded - touched),
        "removed_rows": len(excluded),
        "removed_components": len(removed),
        "retained": len(retained),
        "held": len(held),
        "retained_held": len(held & retained),
        "retained_touched_components": len({groups[k] for k in retained} & removed),
    }
