"""Install before importing the search stack, including remote service adapters."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from pathlib import Path


# ===========================================================
#                  Restricted Fields & Files
# ===========================================================
PHYSICS_DIR = Path(__file__).resolve().parent
HIDDEN = {
    "novelty",
    "reference_novelty",
    "hit",
    "invest",
    "sun",
    "status",
    "reference",
    "gap",
    "gapped_prob",
    "gap_proxy",
    "raw_id",
    "source_id",
    "gap_pbe",
    "e_hull_distance",
}
RESTRICTED = {
    "baseline.json",
    "crystals.js",
    "editor.js",
    "report.html",
    "gap_model_v2.pkl",
    "excluded_formulas.json",
    "band_gap_processed_5000.csv",
    "g_validation.json.gz",
    "gap_validation.json",
    "index_audit.json.gz",
    "geometries.json.gz",
    "ref_cells.json.gz",
    "primary_gap.json.gz",
    "historical_gap.json.gz",
    "scoring.json.gz",
    "group_split.json.gz",
    "reference.json.gz",
    "settlement_holdout_lineages.json",
    "source_map.json",
    "excluded_ratios.json.gz",
    "catalog.json",
    "supplement.json.gz",
    "extra_screen.json.gz",
    "development_icl.json",
    "history.json.gz",
    "external.json.gz",
    "eligible.json.gz",
}


# ===========================================================
#                      File Access Audit
# ===========================================================
def firewall(event, args):
    """Reject search-time reads of evaluation files and historical results.

    Args:
        event: Python audit event.
        args: Event arguments including the path for file opens.

    Returns:
        None. Allowed events pass through unchanged.

    Raises:
        PermissionError: The path exposes sealed data or evaluation code.
    """
    if event == "open" and isinstance(args[0], (str, bytes, Path)):
        p = Path(
            args[0].decode(errors="ignore") if isinstance(args[0], bytes) else args[0]
        )
        if (
            p.name in RESTRICTED
            or "stage_a" in p.parts
            and "data" in p.parts
            or "tables" in p.parts
            or "evidence" in p.parts
            or "blind" in p.parts
            or (
                "experiments" in p.parts
                and ("private" in p.parts or "archive" in p.parts)
            )
            or ("source" in p.parts and "runner" in p.parts)
            # 导入可能直接命中字节码，盲评模型的源码和缓存须同时隔离。
            or (
                p.name.partition(".")[0] in {"blind_gap", "blind_fit"}
                and p.parent.resolve() in (PHYSICS_DIR, PHYSICS_DIR / "__pycache__")
            )
        ):
            raise PermissionError("Sealed data access during search")


# ===========================================================
#                  Nested Payload Validation
# ===========================================================
def validate_public(data):
    """Reject hidden fields at any depth of an editor payload."""
    if isinstance(data, dict):
        if set(data) & HIDDEN:
            raise ValueError("outside search schema")
        for v in data.values():
            validate_public(v)
    if isinstance(data, (tuple, list)):
        for v in data:
            validate_public(v)
