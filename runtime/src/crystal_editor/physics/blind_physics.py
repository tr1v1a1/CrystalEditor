"""Independent post-seal replay of each track and all pooled physical pressure tests."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gc
from collections import defaultdict
from itertools import combinations, groupby

import numpy as np
from pymatgen.core import Lattice, Structure
from scipy.optimize import linprog
from scipy.spatial import ConvexHull, QhullError

from crystal_editor import REPO_ROOT
from crystal_editor.memory.admission import decisions
from crystal_editor.memory.editor_select import choose, formal_id
from crystal_editor.physics.blind_outcomes import order_key
from crystal_editor.physics.crystal_geometry import (
    composition_key,
    condensed,
    make_matcher,
    odd,
    ti_filling_consistent,
)
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.physics.editor_split import CORES, CTX, load, note, store
from crystal_editor.tools.editor_tools import (
    FrozenMP,
    check_physics_priors,
    formal,
    solve_phases,
)
from crystal_editor.tools.edits import build, guard, pack


# ===========================================================
#           Reference Energies & Rejection Criteria
# ===========================================================
def mp_minima():
    """Read the lowest MP energy at each composition."""
    index = FrozenMP(REPO_ROOT / "runtime/resources/mp_full.json.gz")
    return {key: val[0] for key, val in index.best.items()}


SHIFT = 0.024511461050183314
NONTRIVIAL = {"TI_or_TCI", "TSM"}


def reject_sibling(mp_ed, live_ed):
    """Apply the absolute and sibling-induced hull distance limits."""
    return live_ed > 0.20 or (live_ed > 0.02 and live_ed - mp_ed > 0.02)


# ===========================================================
#                    Incremental Joint Hull
# ===========================================================
class DynamicJointHull:
    """Index composition minima by exact element set. Rebuild only chemical subsystems affected by new phases."""

    def __init__(self, minima=None):
        """Seed the live hull with composition minima."""
        if minima is None:
            minima = mp_minima()
        self.mp = defaultdict(dict)
        for k, e in minima.items():
            self.mp[tuple(s for s, _ in k)][k] = e
        self.siblings = defaultdict(dict)
        self.surfaces = {}
        self.lp_fallbacks = 0

    def add(self, key, e):
        """Update a minimum and invalidate affected subsystem surfaces."""
        if (
            not np.isfinite(e)
            or not key
            or any(not np.isfinite(v) or v <= 0 for _, v in key)
        ):
            raise ValueError("Invalid phase")
        key = tuple((s, round(float(v), 12)) for s, v in key)
        system = tuple(s for s, _ in key)
        group = self.siblings[system]
        if key in group and group[key] <= e:
            return
        group[key] = float(e)
        for syms in list(self.surfaces):
            if set(system) <= set(syms):
                del self.surfaces[syms]

    def surface(self, syms):
        """Construct or reuse the hull for an element set."""
        if syms in self.surfaces:
            return self.surfaces[syms]
        vals = {}
        for k in range(1, len(syms) + 1):
            for subsystem in combinations(syms, k):
                vals.update(self.mp.get(subsystem, {}))
                for mix, e in self.siblings.get(subsystem, {}).items():
                    vals[mix] = min(vals.get(mix, float("inf")), e)
        dim = len(syms)
        comps = np.array([[dict(m).get(s, 0.0) for s in syms] for m in vals])
        eng = np.array(list(vals.values()))
        comps = comps / comps.sum(axis=1, keepdims=True)
        if dim == 1:
            planes = np.array([[eng.min()]])
        elif len(comps) == dim:
            planes = np.linalg.solve(
                np.column_stack((comps[:, :-1], np.ones(len(comps)))), eng
            )[None, :]
        else:
            try:
                eq = ConvexHull(np.column_stack((comps[:, :-1], eng))).equations
                lower = eq[eq[:, -2] < -1e-10]
                planes = -lower[:, [*range(dim - 1), dim]] / lower[:, -2, None]
                if not len(planes):
                    raise ValueError("Empty lower hull")
            except (ValueError, QhullError):
                planes = None
        self.surfaces[syms] = (planes, comps, eng)
        return self.surfaces[syms]

    def live_distance(self, key, energy, mp_ed):
        """Measure the candidate against the current competing phases."""
        syms = tuple(s for s, _ in key)
        if not any(
            group in self.siblings
            for n in range(1, len(syms) + 1)
            for group in combinations(syms, n)
        ):
            return mp_ed
        return self.distance(key, energy, mp_ed=mp_ed)

    def distance(self, key, energy, mp_ed=None):
        """Compute the energy distance for the requested composition."""
        syms = tuple(s for s, _ in key)
        x = np.array([v for _, v in key])
        x = x / x.sum()
        planes, comps, eng = self.surface(syms)
        if planes is not None:
            floor = float(np.max(planes[:, :-1] @ x[:-1] + planes[:, -1]))
        else:
            try:
                opt = linprog(
                    eng, A_eq=comps.T, b_eq=x, bounds=(0, None), method="highs"
                )
                if not opt.success or opt.status != 0 or not np.isfinite(opt.fun):
                    raise ArithmeticError(
                        f"Joint hull optimization failed: {opt.message}"
                    )
                floor = opt.fun
            except (ArithmeticError, np.linalg.LinAlgError, RuntimeError):
                if mp_ed is None:
                    raise
                self.lp_fallbacks += 1
                return float(mp_ed)
        if not np.isfinite(energy) or not np.isfinite(floor):
            raise ValueError("Invalid phase distance")
        return float(energy - floor)


# ===========================================================
#         Composition Witnesses & Energy Perturbations
# ===========================================================
def witness(rows, *, reduced=False):
    """First strictly eligible representative for each species-aware structural class."""
    matcher = make_matcher()
    seen = defaultdict(list)
    prior = {}
    for row in rows:
        if not row.get("eligible"):
            continue
        c = Structure(*row["final"])
        # 原口径按完整组成分组，约简口径让等价超胞也能参与保留物种的位点匹配。
        bucket = seen[ratio(row["final"][1]) if reduced else c.composition]
        old = next((ident for ident, p in bucket if matcher.fit(c, p)), None)
        if old is not None:
            prior[row["id"]] = old
        else:
            bucket.append((row["id"], c))
    return prior


def strain_values(rows, offset, mp=False):
    """Recompute competing-phase distances under a uniform energy offset."""
    hull = DynamicJointHull(MINIMA)
    if not mp:
        for r in rows:
            hull.add(r["key"], r["energy"] + offset)
    for r in rows:
        if not r["eligible"]:
            continue
        y = r["energy"] + offset
        # 按原子分数解混相线性规划，HiGHS 与搜索仪器同进程时也固定为单线程。
        _, vectors, energies = hull.surface(tuple(s for s, v in r["key"]))
        rhs = np.array([v for _, v in r["key"]], float)
        rhs /= rhs.sum()
        lp = float(y - solve_phases(energies, vectors.T, rhs).fun)
        planes = hull.distance(r["key"], y)
        assert np.isfinite([lp, planes]).all()
        if not mp:
            assert lp >= -1.0e-7
        yield r["id"], lp, abs(lp - planes)


def stress(rows, offsets):
    """Collect outcomes across the requested energy offsets."""
    results = defaultdict(dict)
    for label, offset in offsets.items():
        for k, v, delta in strain_values(rows, offset, mp=(label == "mp_lp")):
            rec = results[k]
            rec[label] = v
            rec["lp_max_delta"] = max(rec.get("lp_max_delta", 0.0), delta)
    return dict(results)


# ===========================================================
#                 Pooled & Private Comparisons
# ===========================================================
def broader(rows, universe):
    """End-of-study sensitivity only. No smoke phase competes against a formal phase."""
    (scope,) = {r["pool"] for r in rows}
    focal = {r["id"]: r for r in rows if r["valid"]}
    assert focal.keys() <= universe.keys()
    candidates = list(focal.values())
    for k, (pool, key, energy) in universe.items():
        if (pool == "smoke") != (scope == "smoke"):
            assert k not in focal
            continue
        if k in focal:
            assert (pool, key, energy) == (scope, focal[k]["key"], focal[k]["energy"])
        else:
            candidates.append(
                {"pool": pool, "energy": energy, "key": key, "eligible": False}
            )
    current = [r for r in candidates if r["pool"] == scope]
    same = stress(current, {"cross_objective_shift": SHIFT})
    all_pools = stress(candidates, {"global_shift": SHIFT})
    assert same.keys() == all_pools.keys()
    for k, info in same.items():
        info["global_shift"] = all_pools[k]["global_shift"]
        info["lp_max_delta"] = max(info["lp_max_delta"], all_pools[k]["lp_max_delta"])
        assert info["global_shift"] >= info["cross_objective_shift"] - 1e-6
    return same


def pooled(rows):
    """Never mix different pools or different objectives. Prefixes see no later waves."""
    valid = [r for r in rows if r.get("valid")]
    result = stress(
        valid,
        {
            "mp_lp": 0.0,
            "pooled": 0.0,
            "pooled_10": 0.010,
            "pooled_shift": SHIFT,
            "pooled_40": 0.040,
        },
    )
    waves = sorted({r["wave"] for r in rows})
    for wave in waves[:-1]:
        sub = [r for r in valid if r["wave"] <= wave]
        checks = stress(sub, {"prefix": SHIFT})
        for k, values in checks.items():
            result[k].setdefault("at_wave", {})[str(wave)] = values["prefix"]
    for k, values in result.items():
        values.setdefault("at_wave", {})[str(max(waves))] = values["pooled_shift"]
    sensitivity = broader(rows, UNIVERSE)
    assert sensitivity.keys() == result.keys()
    for k, check in sensitivity.items():
        assert check["cross_objective_shift"] >= result[k]["pooled_shift"] - 1e-6
        check["lp_max_delta"] = max(check["lp_max_delta"], result[k]["lp_max_delta"])
        result[k].update(check)
    return result


def private_track(rows):
    """Replay the evolving hull within one track."""
    assert [r["seq"] for r in rows] == list(range(len(rows)))
    groups = witness(rows)
    normalized = witness(rows, reduced=True)
    exports = decisions(rows)
    own = stress([r for r in rows if r.get("valid")], {"own": 0.0, "own_shift": SHIFT})
    result = {}
    for r, d in zip(rows, exports, strict=True):
        k = r["id"]
        assert k == d.pop("id")
        result[k] = dict(
            **d,
            duplicate=groups.get(k),
            ratio_duplicate=normalized.get(k),
            **own.get(k, {}),
        )
    return result


# ===========================================================
#                     Physical Evaluation
# ===========================================================
def evaluate_one(item):
    """Recheck a candidate against the physical admission criteria."""
    k, r = item
    c = Structure(*r["final"])
    formal_record = check_physics_priors(c)
    tests = list(formal_record["tolerances"].values())
    assert (
        formal_record["ti_filling_consistent"]
        == ti_filling_consistent(c)
        == r["filling"]
    )
    assert r["odd"] == odd(c) and r["condensed"] == condensed(c)
    assert r["mp_known"] == (composition_key(c) in MINIMA)
    common = formal_record["formal"]["common"]
    wide = formal_record["formal"]["wide"]
    assert r["common"] == (common.get("balanced") is True)
    return k, {
        "formula": c.composition.reduced_formula,
        "key": composition_key(c),
        "strict_both": all(x["permitted"] for x in tests),
        "odd_either": any(x["odd"] for x in tests),
        "fill_details": tests,
        "common_charge": common.get("balanced"),
        "wide_charge": wide.get("balanced"),
        "common_dQ": common.get("delta_Q"),
        "wide_dQ": wide.get("delta_Q"),
        "risk": bool(formal_record["risk_sites"]),
    }


# ===========================================================
#                         Track Replay
# ===========================================================
def replay_track(runs):
    """Every static geometry must be the literal execution of an Editor submission."""
    previous = defaultdict(list)
    if runs[0].get("v3"):
        from crystal_editor.memory.v3_select import Quota, merit

        quota = Quota()
    replayed = 0
    for _, siblings in groupby(runs, key=lambda r: r.get("batch_id", r["id"])):
        group = list(siblings)
        r = group[0]
        k = r.get("k")
        assert len(group) == (k or 1)
        available = {"R": PANEL[r["root"]]}
        lineage = previous[r["root"]]
        assert [v["id"] for v in lineage] == r["lineage"]
        for i, x in enumerate(lineage[-1:] if k else lineage, 1):
            if x["valid"]:
                available["F" + str(i)] = x["final"]
        checks = []
        for p, s in zip(r["proposals"], r["static"], strict=True):
            src, ops = p["program"]
            c = build(Structure(*available[src]), ops)
            a, b, f = pack(c)
            assert np.allclose(a, p["xyz"][0], atol=1e-9, rtol=1e-10)
            assert b == p["xyz"][1] and np.allclose(
                f, p["xyz"][2], atol=1e-10, rtol=1e-10
            )
            assert p["formula"] == c.composition.reduced_formula
            assert p["mp_known"] == (composition_key(c) in MINIMA)
            assert p["common"] == (formal(c)["common"].get("balanced") is True)
            checks.append(
                {
                    "xyz": p["xyz"],
                    "mp_known": p["mp_known"],
                    "common": p["common"],
                    "static": s,
                }
            )
        if r.get("v3"):
            assert (
                k == 2
                and (r.get("full") or r["objective"] == "general")
                and not r["explore"]
            )
            choice = quota.pick(
                checks, full=r.get("full", False), objective=r["objective"]
            )
        else:
            choice = choose(checks, r["objective"], r["explore"], k=k)
        replayed += len(checks)
        for j, sibling in enumerate(group):
            if k:
                assert sibling["rank"] == j + 1 and sibling["id"] == formal_id(
                    r["batch_id"], j + 1
                )
                assert all(
                    sibling[key] == r[key]
                    for key in (
                        "root",
                        "wave",
                        "lineage",
                        "choices",
                        "k",
                        "static",
                        "proposals",
                        "explore",
                    )
                )
                assert sibling["choices"] == choice["choices"]
            idx = choice["choices"][j] if k else choice["choice"]
            assert (
                sibling["choice"] == idx and sibling["selectors"] == choice["selectors"]
            )
            assert sibling["raw"] == r["proposals"][idx]["xyz"]
            if sibling["valid"]:
                for stage in ("input", "final"):
                    assert ratio(sibling[stage][1]) == ratio(sibling["raw"][1])
        assert len({ratio(p["xyz"][1]) for p in checks}) == 8
        assert ratio(available["R"][1]) not in {ratio(p["xyz"][1]) for p in checks}
        if r.get("v3"):
            winner = (
                r
                if r.get("full") and r["pool"] == "fixed"
                else min(group, key=lambda x: merit(x, x["mp_known"]))
            )
            previous[r["root"]] = [winner]
        else:
            previous[r["root"]].append(r)
    return replayed


# ===========================================================
#               Independent Cell Reconstruction
# ===========================================================
def rebuild_new_cell(raw):
    """Independent reconstruction of a v5 N literal from its ordered site list."""
    lattice, *sites = raw.split(";")
    head, params = lattice.split()
    assert head == "lat" and 2 <= len(sites) <= 32
    species, points = [], []
    for site in sites:
        op, s, coords = site.split()
        xyz = list(map(float, coords.split(",")))
        assert op == "site" and len(xyz) == 3 and all(0 <= v < 1 for v in xyz)
        species.append(s)
        points.append(xyz)
    return guard(
        Structure(
            Lattice.from_parameters(*map(float, params.split(","))), species, points
        )
    )


# ===========================================================
#                       Dispatch Replay
# ===========================================================
def replay_v4(runs):
    """Rebuild the full static pool, including visits receiving no allocation."""
    from crystal_editor.memory.v3_select import Quota, merit

    controls = ("no_llm_rule", "no_llm_open")
    quota = Quota()
    tried = defaultdict(set)
    dispatched = set()
    visits = defaultdict(list)
    for r in runs:
        visits[r["batch_id"]].append(r)
        if r["arm"] in ("v4_clean", "v4_tools", "v5_react", *controls):
            cell = r["raw"]
            key = (r["root"], repr(cell))
            assert key not in dispatched and quota.used(cell) < 5
            dispatched.add(key)
            quota.add(cell)
    previous = {}
    all_handles = defaultdict(list)
    count = 0
    for b in runs[0]["visits"]:
        root = b["root"]
        source = {"R": PANEL[root]}
        parent = previous.get(root)
        assert b["lineage"] == ([parent["id"]] if parent else [])
        control = b["arm"] in controls
        react = b["arm"] == "v5_react" or control
        if react:
            source.update(
                {
                    f"F{j}": r["final"]
                    for j, r in enumerate(all_handles[root], 1)
                    if r["valid"]
                }
            )
        elif parent and parent["valid"]:
            source["F1"] = parent["final"]
        ratios = {ratio(source["R"][1])}
        ps = b["proposals"]
        if control:
            sizes = b.get("batch_sizes", [len(ps)])
            assert b["max_new"] == 0 and sum(sizes) == len(ps)
            assert 1 <= len(sizes) <= 2 and all(0 <= k <= 10 for k in sizes)
            assert b["arm"] != "no_llm_open" or sizes[0] == 10
            assert all(p["program"][0] != "N" for p in ps)
            assert all(op[0] == "set" for p in ps[sizes[0] :] for op in p["program"][1])
            assert all(not p["mp_known"] for p in ps)
            ratios.update(tried[root])
        elif react:
            assert (
                len(ps) <= 10
                and sum(p["program"][0] == "N" for p in ps) <= b["max_new"]
            )
        elif "exhausted_reserves" in b:
            assert (
                b["arm"] == "v4_clean"
                and root.startswith(("p2", "p3"))
                and len(ps) < 10
            )
            assert b["exhausted_reserves"] == (10 if b["wave"] == 3 else 6)
        else:
            assert len(ps) == (10 if b["arm"] in ("v4_clean", "v4_tools") else 8)
        for p in ps:
            handle, ops = p["program"]
            if handle == "N":
                assert react and not p["mp_known"]
                c = rebuild_new_cell(ops)
            else:
                c = build(Structure(*source[handle]), ops)
            a, symbols, sites = pack(c)
            assert symbols == p["xyz"][1]
            assert np.allclose(a, p["xyz"][0], atol=1e-9, rtol=1e-10)
            assert np.allclose(sites, p["xyz"][2], atol=1e-10, rtol=1e-10)
            assert p["formula"] == c.composition.reduced_formula
            assert p["mp_known"] == (composition_key(c) in MINIMA)
            assert p["common"] == (formal(c)["common"].get("balanced") is True)
            assert ratio(symbols) not in ratios
            ratios.add(ratio(symbols))
            if control:
                tried[root].add(ratio(symbols))
            count += 1
        group = visits.pop(b["id"], [])
        assert len(group) == b["k"] == len(b["choices"]) <= 4
        for j, (r, i) in enumerate(zip(group, b["choices"], strict=True), 1):
            assert r["rank"] == j and r["id"] == formal_id(b["id"], j)
            assert r["choice"] == i and r["raw"] == ps[i]["xyz"]
            assert r["lineage"] == b["lineage"] and r["root"] == root
            if r["valid"]:
                assert (
                    ratio(r["input"][1]) == ratio(r["raw"][1]) == ratio(r["final"][1])
                )
        if group:
            if react:
                all_handles[root].extend(group)
            previous[root] = (
                min(group, key=lambda x: merit(x, x["mp_known"]))
                if b["pool"] == "val"
                else group[0]
            )
    assert not visits
    return count


# ===========================================================
#                   Worker & CLI Entry Point
# ===========================================================
def work(item):
    """Route one sealed batch to the corresponding replay routine."""
    kind, rows = item
    name = "/".join(
        str(x) for x in order_key(rows[0])[: (2 if kind == "pooled" else 3)]
    )
    if kind == "track":
        static = replay_v4(rows) if "visits" in rows[0] else replay_track(rows)
        result = private_track(rows)
    else:
        static = 0
        result = pooled(rows)
    note(kind, name, "rows", len(rows), "static replay", static)
    return kind, result, static


def main():
    """Process the requested physical audit shard."""
    global PANEL, MINIMA, UNIVERSE
    task = load("physics_input")
    assert task["sealed"] is True and task["shift"] == SHIFT
    PANEL = task["panel"]
    UNIVERSE = {
        k: (pool, tuple(map(tuple, key)), energy)
        for k, (pool, key, energy) in task["universe"].items()
    }
    MINIMA = mp_minima()
    assert len(MINIMA) == 105583
    data = task["rows"]
    rows = sorted(data.values(), key=order_key)
    valid = [(k, r) for k, r in data.items() if r["valid"]]
    with CTX.Pool(CORES) as pool:
        physics = dict(pool.imap_unordered(evaluate_one, valid, chunksize=12))
    refs = load("ref_cells")
    assert len(refs) == 5000
    formula_set = {Structure(*x).composition.reduced_formula for x in refs.values()}
    for k, r in valid:
        r.update(physics[k])
        r["eligible"] = r["possible_strict"] and r["formula"] not in formula_set
        r["status"] = (
            "pass"
            if (r["formula"] not in formula_set and r["ed"] < 0)
            else "physical_miss"
        )
    for r in rows:
        if not r["valid"]:
            r.update(eligible=False, status="official_invalid")
    note("chemistry", len(valid))
    items = []
    for fields, kind in [(2, "pooled"), (3, "track")]:
        for _, rs in groupby(rows, key=lambda r: order_key(r)[:fields]):
            items.append((kind, list(rs)))
    items.sort(key=lambda it: -len(it[1]))
    records = {k: dict(physics.get(k, {})) for k in data}
    replayed = 0
    gc.collect()
    with CTX.Pool(CORES) as pool:
        for kind, stats, count in pool.imap_unordered(work, items):
            replayed += count
            for k, v in stats.items():
                old = records[k]
                if "lp_max_delta" in v:
                    v["lp_max_delta"] = max(
                        old.get("lp_max_delta", 0.0), v["lp_max_delta"]
                    )
                old.update(v)
    if any("visits" in r for r in rows):
        assert replayed == sum(
            len(b["proposals"]) for r in rows for b in r.get("visits", [])
        )
    else:
        assert replayed == 8 * len({r.get("batch_id", r["id"]) for r in rows})
    assert all("export" in x for x in records.values())
    assert all(("pooled_shift" in records[k]) == r["eligible"] for k, r in data.items())
    store("physics_results", {"rows": records, "static_replayed": replayed})
    note("blind physics done", len(rows), replayed)


if __name__ == "__main__":
    main()
