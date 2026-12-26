"""Post-seal species-aware comparisons, including incomplete history."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter, defaultdict

from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Structure

from crystal_editor.agent.editor_engine import note
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.physics.editor_geometry import ratio


# ===========================================================
#                Species-Aware History Matching
# ===========================================================
def scan(rows, records, sources, unknown_ratios):
    """Compare only within a reduced composition, retaining the species in both directions."""
    matches = {}
    cells = defaultdict(dict)
    for r in rows:
        if r["T"]:
            x = records[r["id"]]["final"]
            cells[ratio(x[1])][r["id"]] = Structure(*x)
    checked = Counter()
    by_source = Counter()
    seen = set()
    compared = set()
    composition_seen = set()
    matcher = StructureMatcher()
    for name, source in sources:
        by_source[name] = 0
        for x in source:
            by_source[name] += 1
            key = ratio(x[1])
            if key not in cells:
                continue
            composition_seen.add(key)
            token = dump(x)
            if token in seen:
                continue
            seen.add(token)
            old = Structure(*x)
            for ident, c in cells[key].items():
                if ident in matches:
                    continue
                compared.add(ident)
                checked[name] += 1
                # 位点匹配受参考晶格选择影响，交换两结构后任一方向匹配即视为历史已见。
                if matcher.fit(c, old) or matcher.fit(old, c):
                    matches[ident] = name
        note("post-seal archive", name, by_source[name], "T overlaps", len(matches))
    decisions = {}
    for k, group in cells.items():
        for ident in group:
            decisions[ident] = {
                "match": matches.get(ident),
                "same_ratio": k in composition_seen,
                "ratio_only_possible": k in unknown_ratios,
                "T_fresh": ident not in matches,
            }
    return {
        "exposures": dict(by_source),
        "comparisons": dict(checked),
        "compared": len(compared),
        "species_matches": len(matches),
        "unique_cells_in_relevant_ratios": len(seen),
        "decisions": decisions,
    }
