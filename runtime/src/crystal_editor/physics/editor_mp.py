"""Extract all MP entries from the digest-verified Figshare payload only."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gzip
import json
import math
import pickle
import tempfile
import zlib
from collections import Counter
from pathlib import Path


# ===========================================================
#                    Expected MP Inventory
# ===========================================================
EXPECTED = {
    "entries": 154718,
    "keys": 105583,
    "types": {"ComputedEntry": 154718},
    "structure_fields": 0,
}


# ===========================================================
#                     Phase Diagram Reader
# ===========================================================
class _UnusedPatch:
    """The top-level all_entries is independent of the individual hull patches."""

    __slots__ = ()

    def __setstate__(self, state):
        """Discard the unused hull patch state."""
        pass


class EntryReader(pickle.Unpickler):
    """Read all entries without materializing individual phase diagrams."""

    def find_class(self, module, name):
        """Substitute placeholders only for the unused hull classes."""
        if (module, name) in {
            ("pymatgen.analysis.phase_diagram", "PhaseDiagram"),
            ("pymatgen.util.coord", "Simplex"),
        }:
            return _UnusedPatch
        return super().find_class(module, name)


def read_entries(path):
    """Read all entries from a verified compressed phase diagram."""
    # 先由安装程序校验完整压缩包，再反序列化其中的相图数据。
    with gzip.open(path) as stream:
        return EntryReader(stream).load().all_entries


# ===========================================================
#               Composition & Energy Extraction
# ===========================================================
def extract(entries):
    """Extract fractional compositions and energies while auditing metadata."""
    types = Counter()
    structures = 0
    stored = []
    keys = set()
    for e in entries:
        types[e.__class__.__name__] += 1
        if getattr(e, "structure", None) is not None or any(
            "structur" in k.lower() for k in (getattr(e, "data", None) or {})
        ):
            structures += 1
        key = tuple(
            sorted(
                (s, round(float(n), 12))
                for s, n in e.composition.fractional_composition.get_el_amt_dict().items()
            )
        )
        assert abs(sum(n for s, n in key) - 1) < 1e-9 and math.isfinite(
            e.energy_per_atom
        )
        keys.add(key)
        stored.append(
            [
                key,
                float(e.energy_per_atom),
                str(getattr(e, "entry_id", "")),
                e.composition.reduced_formula,
            ]
        )
    meta = {
        "entries": len(entries),
        "keys": len(keys),
        "types": types,
        "structure_fields": structures,
    }
    return {"meta": meta, "rows": stored}


# ===========================================================
#               Index Validation & Installation
# ===========================================================
def validate(path):
    """Validate the local MP index against the expected inventory."""
    if path.is_symlink():
        raise ValueError("MP index must be a local file")
    with gzip.open(path, "rt") as f:
        obj = json.load(f)
    if obj["meta"] != EXPECTED or len(obj["rows"]) != EXPECTED["entries"]:
        raise ValueError("Unexpected MP entry count or metadata")
    keys = set()
    for parts, energy, ref, formula in obj["rows"]:
        key = tuple((symbol, n) for symbol, n in parts)
        if (
            not math.isfinite(energy)
            or not isinstance(ref, str)
            or not formula
            or any(not isinstance(s, str) or not 0 < n <= 1 for s, n in key)
            or not math.isclose(sum(n for _, n in key), 1, abs_tol=1e-9)
        ):
            raise ValueError("Bad MP phase")
        keys.add(key)
    if len(keys) != EXPECTED["keys"]:
        raise ValueError("Incomplete MP composition index")
    print("MP index OK: 154,718 entries / 105,583 composition keys")


def ensure(phase, target, verify_only=False):
    """Validate an existing index or install a checked replacement.

    Args:
        phase: Verified compressed phase diagram.
        target: Local path for the derived index.
        verify_only: Propagate validation failures without rebuilding.

    Returns:
        None. A valid index is reused or installed atomically.

    Raises:
        OSError: A required file cannot be read or written.
        ValueError: The checked index violates the expected MP inventory.
    """
    try:
        validate(target)
        return
    except (
        OSError,
        zlib.error,
        EOFError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
    ):
        if verify_only:
            raise
    print("Building mp_full.json.gz from verified MP all_entries ...", flush=True)
    data = extract(read_entries(phase))
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = Path(folder) / target.name
        with gzip.open(tmp, "wt", compresslevel=2) as f:
            json.dump(data, f, allow_nan=False, separators=(",", ":"))
        del data
        validate(tmp)
        tmp.replace(target)
