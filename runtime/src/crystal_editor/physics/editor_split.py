"""Run only in the isolated data-preparation environment, before any Editor request."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gc
import gzip
import json
import multiprocessing as mp
import os
import random
import time
from collections import Counter, defaultdict

from pymatgen.core import Structure

from crystal_editor.physics.editor_geometry import (
    Groups,
    LatticeIndex,
    erase,
    ratio,
    same,
)


# ===========================================================
#                       Workers & Timing
# ===========================================================
CORES = int(os.environ.get("EDITOR_GEOMETRY_WORKERS", "1"))
assert 1 <= CORES <= len(os.sched_getaffinity(0))
CTX = mp.get_context("fork")
CLOCK = time.monotonic()


# ===========================================================
#                Progress & Compressed Storage
# ===========================================================
def note(*what):
    """Report elapsed preparation time and progress."""
    print(round(time.monotonic() - CLOCK), *what, flush=True)


def load(name):
    """Read a compressed preparation artifact."""
    with gzip.open(name + ".json.gz", "rt") as stream:
        return json.load(stream)


def store(name, obj):
    """Publish a compressed artifact after the write completes."""
    tmp = name + ".json.gz.partial"
    with gzip.open(tmp, "wt", compresslevel=2) as f:
        json.dump(obj, f, allow_nan=False, separators=(",", ":"))
    os.replace(tmp, name + ".json.gz")


# ===========================================================
#                Anonymous Primitive Reduction
# ===========================================================
def reduce_one(item):
    """Reduce one keyed structure to its anonymous primitive."""
    k, x = item
    p = erase(Structure(*x))
    return k, p


def reduce_all(items):
    """Reduce a collection of cells with the configured worker limit."""
    cells = {}
    with CTX.Pool(CORES) as pool:
        for k, p in pool.imap(reduce_one, items, chunksize=12):
            cells[k] = p
            if len(cells) % 5000 == 0:
                note("reduced", len(cells))
    note("primitives", len(cells))
    return cells


# ===========================================================
#                     Transitive Families
# ===========================================================
def comp_block(primitives):
    """Build transitive family components. Check both directions, not just representatives."""
    result = {}
    for n, entries in primitives:
        index = LatticeIndex(entries)
        groups = Groups(entries)
        checked = 0
        for k, p in entries.items():
            for j in index.candidates(p):
                if groups.find(k) == groups.find(j):
                    continue
                checked += 1
                if same(p, entries[j]):
                    groups.join(j, k)
        result.update(groups.mapping())
        if len(entries) > 40:
            note(
                "n",
                n,
                "size",
                len(entries),
                "families",
                len(set(groups.mapping().values())),
                "checks",
                checked,
            )
    return result


def grouping(cells, raw, *, chemsys=False):
    """Build connected families within the requested comparison groups."""
    chunks = defaultdict(dict)
    for k, p in cells.items():
        chunks[len(p)][k] = p
    links = {}
    todo = sorted(chunks.items(), key=lambda it: -len(it[1]))
    with CTX.Pool(CORES) as pool:
        for result in pool.imap_unordered(comp_block, [[item] for item in todo]):
            links.update(result)
    assert links.keys() == cells.keys()
    union = Groups(cells)
    union.connect(links)
    union.connect({k: ratio(raw[k][1]) for k in cells})
    if chemsys:
        union.connect({k: tuple(sorted(set(raw[k][1]))) for k in cells})
    return union.mapping(), links


# ===========================================================
#                    Reference Partitioning
# ===========================================================
def split_reference():
    """Assign reference families to disjoint partitions."""
    ref = load("reference")
    assert len(ref) == 5000
    held = {k for k, v in ref.items() if v[1] is None}
    assert len(held) == 813
    raw = {k: v[0] for k, v in ref.items()}
    cells = reduce_all(raw.items())
    groups, families = grouping(cells, raw)
    # 与无标签记录相连的整个分量都隔离，余下分量整组划入互斥的数据集。
    forbidden = {groups[k] for k in held}
    good = sorted(set(groups.values()) - forbidden)
    random.Random(41709).shuffle(good)
    parts = {
        k: ("validation" if i % 6 == 0 else "calibration" if i % 6 == 1 else "training")
        for i, k in enumerate(good)
    }
    membership = {k: parts.get(v, "blocked") for k, v in groups.items()}
    counts = Counter(membership.values())
    assert all(membership[k] == "blocked" for k in held)
    receipt = {
        "groups": groups,
        "families": families,
        "membership": membership,
        "counts": counts,
        "family_count": len(set(families.values())),
        "group_count": len(set(groups.values())),
        "excluded_groups": len(forbidden),
        "eligible_groups": len(good),
    }
    note("counts", counts, "groups", len(good))
    store("group_split", receipt)


# ===========================================================
#                Bidirectional Exclusion Checks
# ===========================================================
def check_chunk(keys):
    """Check one chunk of structures against the target index."""
    blocked = set()
    calls = 0
    for k in keys:
        p = QUERY[k]
        for j in CATALOG.candidates(p):
            if j in blocked and REVERSE:
                continue
            calls += 1
            if same(p, CATALOG.cells[j]):
                if REVERSE:
                    blocked.add(j)
                else:
                    blocked.add(k)
                    break
    return list(blocked), calls


def exclude(queries, targets, reverse=False, *, index=None):
    """Identify matches in the selected comparison direction."""
    global QUERY, CATALOG, REVERSE
    if not queries or not targets:
        return set()
    QUERY = queries
    CATALOG = LatticeIndex(targets) if index is None else index
    assert CATALOG.cells is targets
    REVERSE = reverse
    keys = [k for k, p in queries.items() if len(p) in CATALOG.by_n]
    random.Random(2819).shuffle(keys)
    gc.collect()
    blocked = set()
    checks = 0
    note("exclusion start", len(keys), len(targets), reverse)
    with CTX.Pool(CORES) as pool:
        for i, (result, count) in enumerate(
            pool.imap_unordered(
                check_chunk, [keys[a : a + 12] for a in range(0, len(keys), 12)]
            )
        ):
            blocked.update(result)
            checks += count
            if (i + 1) % (6 if len(keys) < 600 else 50) == 0:
                note(
                    "screened",
                    min(len(keys), 12 * (i + 1)),
                    "rejected",
                    len(blocked),
                    "fits",
                    checks,
                )
    del QUERY, CATALOG
    note("exclusion done", len(blocked), checks)
    return blocked
