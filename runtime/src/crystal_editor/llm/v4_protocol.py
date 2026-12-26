"""A common v4 draft and a strictly pre-screen, measurement-only revision."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter

from crystal_editor.llm.editor_protocol import (
    actual,
    dump,
    inputs,
    message,
    open_cells,
    select_valid,
)
from crystal_editor.llm.v3_protocol import append, draft, lines, review
from crystal_editor.llm.v31_protocol import HEADER as OLD
from crystal_editor.llm.v31_protocol import cell, inspect
from crystal_editor.memory.v3_select import best, children
from crystal_editor.physics.editor_boundary import validate_public
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.tools.editor_tools import inspect_crystal_anatomy
from crystal_editor.tools.edits import ALLOWED, pack


# ===========================================================
#                    Developer Instructions
# ===========================================================
HEADER = (
    OLD.split("In general seek")[0]
    + """In general seek both stable TSM and stable TI. Protect promising semimetals. Do not impose insulating filling or formal neutrality. On a promising lineage first try single set operations on complete Wyckoff orbits with isovalent or same-family chemistry. Tune a good relaxed F1 locally. Avoid unjustified three-step mixtures, unrelated chemical families or formal charge tricks. At four or more dispatches out of five make serious efforts to escape the anonymous framework with connected, coordination-preserving reconstruction. A small cell strain or species swap will not escape. Use the previous failures and repeats as negative evidence.
"""
    + "Cells show"
    + OLD.split("Cells show")[1].split("Optional orbits")[0]
    + """
The last field of each cell gives orbit groups in the order Wyckoff letter, site indices, representative coordination and nearest distance in hundredths of an angstrom. Coordination uses 1.15 times the nearest distance within six angstroms. used gives raw anonymous counts out of five for R then F1 when present. tested gives past local compositions. avoid lists failed or repeated operations. RESERVE uses only R and avoids covered formulas.

REVIEW measurements follow original slot order. Each valid card gives flags, a two-bit framework_escaped string (first digit versus source then versus R, one means outside the wide match), current candidate count out of five, shortest contact ratio percent, change in radius percent and final group. An execution failure gives the error instead. Flags M exact MP composition, X repeated, D disconnected, R size strain, Y symmetry collapse, O partial orbit splitting, L ionic wide-gap risk, G magnetic-site risk. Minus means no flags. Only revise a flagged slot, a failed slot or one where source, root or candidate count is at least four. Submit at most three genuine alternatives or an empty edit list. Do not damage a sound first draft. No observation predicts stability or topology. Only these elements are allowed
"""
    + " ".join(ALLOWED)
)


# ===========================================================
#                 Messages & Measured Context
# ===========================================================
def start(payload, cache):
    """Build the initial messages with the requested cache boundary."""
    validate_public(payload)
    return [message("developer", HEADER, True), message("user", dump(payload), cache)]


def short_cell(xyz, stats):
    """Attach orbit information to the compact cell representation."""
    c = open_cells({"R": xyz})["R"]
    anatomy = inspect_crystal_anatomy(c)
    orbit = " ".join(
        g["wyckoff"]
        + ",".join(map(str, g["sites"]))
        + "/"
        + str(g["cn"][0])
        + "/"
        + str(round(100 * g["nearest_A"][0]) if g["nearest_A"][0] else "?")
        for g in anatomy["orbits"]
    )
    return cell(xyz, stats) + [orbit]


def feedback(b):
    """Summarize previous failures for the next visit."""
    bad = []
    for i, val in zip(b["choices"], b["formals"], strict=True):
        if not val["valid"] or val["ed"] >= 0 or val["saved"]["label"] == "trivial":
            bad.append(b["proposals"][i]["program"])
    bad.extend(b["filtered"][:2])
    return bad[:2]


def context(t, profile, history):
    """Recover available handles and previously dispatched geometries."""
    past = [b for b in history if b["root"] == t["root"]]
    assert all(b["arm"] == t["arm"] and b["wave"] < t["wave"] for b in past)
    sent = [b for b in past if b["choices"]]
    prev = [best(sent[-1])] if sent else []
    assert t["lineage"] == [p["id"] for p in prev]
    cells, _ = inputs(profile, profile, prev, t["arm"], "general")
    public = {"R": short_cell(cells["R"], profile), "used": [t["root_load"]]}
    if "F1" in cells:
        public["F1"] = short_cell(cells["F1"], prev[0]["result"])
        public["used"].append(t["load"])
    seen = [p["formula"] for b in past for p in b["proposals"]]
    if past:
        public.update(tested=seen, avoid=feedback(past[-1]))
    blocked = {
        dump(r["proposals"][r["choice"]]["xyz"]) for b in past for r in children(b)
    }
    return cells, public, seen, blocked


# ===========================================================
#                      Revision Evidence
# ===========================================================
def evidence(info, t, loads):
    """Build measured review cards and eligible slot indices."""
    cards = []
    allowed = set()
    for i, r in enumerate(info["records"]):
        if not r["ok"]:
            allowed.add(i)
            cards.append([r["error"], r.get("step")])
            continue
        d, b = r["dry"], r["priors"]
        escape = [not d[k + "_match"]["wide"] for k in ("parent", "root")]
        values = [
            r["hull"]["mp_known"],
            r["flags"]["repeat"],
            not d["condensed"],
            b["steric_strain_risk"],
            b["symmetry_collapse_risk"],
            b["partial_orbit_split"],
            b["ionic_wide_gap_risk"],
            bool(b["risk_sites"]),
        ]
        flags = "".join(k for k, v in zip("MXDRYOLG", values, strict=True) if v)
        used = loads.get(i, 0)
        if flags or max(used, t["load"], t["root_load"]) >= 4:
            allowed.add(i)
        r.update(framework_escaped={"source": escape[0], "root": escape[1]}, used=used)
        cards.append(
            [
                flags or "-",
                "".join(str(int(x)) for x in escape),
                used,
                round(d["contact"]["ratio"] * 100),
                round(100 * (b["max_relative_radius_change"] or 0)),
                b["sg_after"],
            ]
        )
    return cards, allowed


# ===========================================================
#                 Proposal Filtering & Merging
# ===========================================================
def clean_pool(cells, versions, blocked, filtered=None):
    """Filter exact dispatch repeats before composition deduplication, including reserves."""
    keep = []
    stats = Counter()
    for origin, programs in versions:
        trials = list(programs)
        if blocked:
            src = open_cells(cells)
            for i, x in enumerate(trials):
                c, _ = actual(src, x)
                if c is not None and dump(pack(c)) in blocked:
                    stats["redispatch"] += 1
                    stats["invalid"] -= 1
                    trials[i] = None
        rows, counts = select_valid(cells, [(origin, trials)], len(programs) + 1)
        stats.update(counts)
        if filtered is not None:
            found = {p["slot"] for p in rows}
            filtered.extend(x for j, x in enumerate(programs) if x and j not in found)
        keep.extend(rows)
    return keep, stats


def merge(original, changes, risks, protected):
    """Only evict a weak tail. Retain the original of every viable revised slot."""
    pool = list(original)

    def weak(p):
        """Identify a candidate for replacement."""
        ops = p["program"][1]
        return p["mp_known"] or (
            p["slot"] not in protected
            and (len(ops) > 1 or (p["slot"] in risks and ops[0][0] != "set"))
        )

    for new in changes:
        if new["mp_known"] or any(
            ratio(p["xyz"][1]) == ratio(new["xyz"][1]) for p in pool
        ):
            continue
        direct = next(
            (p for p in pool if p["slot"] == new["slot"] and p["mp_known"]), None
        )
        if direct is not None:
            pool.remove(direct)
        elif len(pool) >= 10:
            weak_tail = [
                p for p in reversed(pool) if p["origin"] == "submitted" and weak(p)
            ]
            if not weak_tail:
                continue
            pool.remove(max(weak_tail, key=lambda p: p["mp_known"]))
        pool.append(new)
    return pool


# ===========================================================
#                    Draft & Revision Flow
# ===========================================================
async def propose(t, profile, history, meter, folder, quota, *, retain_exhausted=False):
    """Collect the draft and any allowed revisions for one root."""
    cells, public, seen, blocked = context(t, profile, history)
    wave = t["wave"]
    root = t["root"]
    tools = t["arm"] == "v4_tools"
    prefix = start(["DRAFT", "general", t["scene"], wave, public], wave == 1 or tools)
    requests = folder / "requests"
    names = [("shared_" + root if wave == 1 else t["id"]) + ".json.gz"]
    first = await meter.ask(requests / names[0], prefix, f"W{wave}")
    text = first["attempts"][-1]["text"]
    old = draft(text, cells)
    versions = [old]
    reports = []
    rejected = False
    filtered = []
    pool, stats = clean_pool(cells, [("submitted", old)], blocked, filtered)
    if tools:
        info = inspect(cells, old, t, seen)
        reports.append(info)
        opened = open_cells(cells)
        loads = {
            i: quota.used(pack(actual(opened, old[i])[0]))
            for i, r in enumerate(info["records"])
            if r["ok"]
        }
        cards, risks = evidence(info, t, loads)
        if len(risks) > 2:
            names.append(t["id"] + "_r2.json.gz")
            rec = await meter.ask(
                requests / names[-1],
                append(prefix, ["REVIEW", lines(text), cards]),
                "R2_tools",
                first["bill"]["input"],
            )
            updated, rejected = review(rec["attempts"][-1]["text"], cells, old)
            versions.append(updated)
            diff = {i for i in risks if updated[i] != old[i]}
            patch = [p if i in diff else None for i, p in enumerate(updated)]
            changes, counts = clean_pool(cells, [("patch", patch)], blocked)
            counts["invalid"] -= 10 - len(diff)
            stats.update(counts)
            risky = {i for i, c in enumerate(cards) if len(c) < 6 or c[0] != "-"}
            pool = merge(pool, changes, risky, diff)
    if len(pool) < 10:
        only = {"R": cells["R"]}
        base = {"R": public["R"]}
        covered = []
        for j in range(10 if wave == 3 else 6):
            if j == 6:
                for b in history:
                    if b["root"] != root:
                        continue
                    assert b["arm"] == t["arm"] and b["wave"] < wave
                    for p in b["proposals"]:
                        if p["program"][0] != "R" or dump(p["xyz"]) in blocked:
                            continue
                        if any(ratio(q["xyz"][1]) == ratio(p["xyz"][1]) for q in pool):
                            continue
                        pool.append(dict(p, origin="prior/" + b["id"]))
                        if len(pool) == 10:
                            break
                    if len(pool) == 10:
                        break
                if len(pool) == 10:
                    break
            name = f"reserves/{root}_{j}.json.gz"
            names.append(name)
            req = await meter.ask(
                requests / name,
                start(["RESERVE", "general", base, covered], False),
                "reserve",
            )
            drafts = draft(req["attempts"][-1]["text"], only)
            reserve, counts = clean_pool(only, [(name, drafts)], blocked)
            stats.update(counts)
            # 各轨共用相同的备用提示，避免历史派发顺序影响补稿。
            complete, _ = select_valid(only, [(name, drafts)], 10)
            covered.extend(p["formula"] for p in complete)
            for p in reserve:
                if any(ratio(q["xyz"][1]) == ratio(p["xyz"][1]) for q in pool):
                    stats["duplicate"] += 1
                else:
                    pool.append(p)
                if len(pool) == 10:
                    break
            if len(pool) == 10:
                break
    if len(pool) != 10 and not retain_exhausted:
        raise RuntimeError("same-root Editor drafts exhausted")
    row = dict(
        t,
        requests=names,
        versions=versions,
        reports=reports,
        proposals=pool,
        invalid=dict(stats),
        filtered=filtered,
        r2_format_rejected=rejected,
        explore=False,
    )
    if len(pool) != 10:
        # 两个确认阶段均在备用次数用尽后保留已有合法程序，即使未凑齐十项。
        assert t["arm"] == "v4_clean" and t["owner"] == root + "_general_v4"
        assert root.startswith(("p2", "p3")) and len(pool) < 10
        row["exhausted_reserves"] = 10 if wave == 3 else 6
        assert names[1:] == [
            f"reserves/{root}_{i}.json.gz" for i in range(row["exhausted_reserves"])
        ]
    validate_public(row)
    return row
