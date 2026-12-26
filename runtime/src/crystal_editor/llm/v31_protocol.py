"""Only the observation layer changes by track. Full tool records stay offline."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from crystal_editor.llm.editor_protocol import dump, inputs, inspect_batch, message
from crystal_editor.llm.v3_protocol import HEADER as PILOT_HEADER
from crystal_editor.memory.v3_select import best, children
from crystal_editor.physics.editor_boundary import validate_public
from crystal_editor.tools.edits import ALLOWED


# ===========================================================
#                    Developer Instructions
# ===========================================================
HEADER = (
    PILOT_HEADER.split("Aim for")[0]
    + """Seek new reduced compositions absent from MP with low signed relaxed energy ed relative to the convex hull (target below -25 meV/atom), small forces, max absolute site moments below 0.1 and robust nontrivial character in all three cell settings. Design coherent substitutions with plausible bonding, orbital ordering and packing. Preserve coordination and whole equivalent sites where useful. Favor heavy p or d orbital participation for spin orbit coupling, but atomic number alone proves nothing. Large electronegativity contrasts may suppress band inversion. Avoid replacing a heavy sublattice by light ionic partners or losing protecting mirrors and rotations. A tiny shift, strain or replicated cell often retains the same anonymous framework. Only five exports per framework are possible. Provide structural diversity with chemically credible connected occupancy, stacking or sublattice changes.

In general seek both stable TSM and stable TI. Protect promising semimetals. Do not impose insulating filling or formal neutrality on this track. In general REVIEW leave geometrically sound, unique, MP-absent drafts alone if free of size strain, symmetry collapse and wide-gap ionicity risk. An empty patch is welcome. With no measurements be conservative.
In ti_focused seek stable TI with consistent primitive filling. Check both tolerances. Doubling an odd primitive cannot fix parity. Seek allowed Watanabe multiples and common or wide charge balance without sacrificing heavy orbital fraction, symmetry or low bond contrast. Favor genuine stability over formal arithmetic. A charge witness is a possibility, never proof.

Cells show lattice rows in thousandths of angstrom and ordered element sites with fractional xyz in thousandths modulo one. Operations always take normal decimal fractions. Physics lists ed in meV/atom, space group, max moment in milli Bohr magnetons, then saved, primitive and conventional classes (S semimetal, I insulator, T trivial) and conventional nontrivial probability in percent. A is doubly trivial, B mixed or near boundary, C doubly nontrivial. F1 exists only if relaxed data are given.
Optional orbits list equivalent sites. Cards in slot order describe only your own exact programs. Columns are flags, closest radius ratio percent, maximum relative size mismatch percent, initial and final groups, retained symmetry operation percent, heavy p/d percent (Z>=49), maximum bond electronegativity contrast times 100, magnetic risk sites, exact MP entry count, LP subsystem floor in meV per atom and competing phases. The absolute floor is not ed. Flags D disconnected, P matches parent, H shift still matches root, X repeated composition, R steric strain, Y symmetry collapse, O partial orbit split, L ionic wide gap. Minus means none. A failure instead lists error and step.
Only ti_focused cards add two primitive checks (0.10 and 0.01 angstrom: odd bit, group, Watanabe multiple, remainder, permission), false even bit, then common and wide formal charge residual with witness if zero. Equal checks repeat as '='. Unknowns are not successes. No instrument predicts topology, band gap or stability. Only these elements are allowed
"""
    + " ".join(ALLOWED)
)


# ===========================================================
#                     Compact Observations
# ===========================================================
def pct(value):
    """Convert a known fraction to an integer percentage."""
    return round(value * 100) if value is not None else None


def charge(record):
    """Encode the residual or a balanced charge witness."""
    if record.get("delta_Q") != 0:
        return record.get("delta_Q")
    return [0, "".join(f"{s}{v:+}" for s, v in sorted(record["witness"].items()))]


def card(r, objective):
    """Encode objective-specific physical observations for one slot."""
    if not r["ok"]:
        return [r["error"], r.get("step"), r.get("conflict_sites", [])]
    b, d, h = r["priors"], r["dry"], r["hull"]
    flags = [
        not d["condensed"],
        d["parent_match"]["wide"],
        d["shift_still_matches"],
        r["flags"]["repeat"],
        b["steric_strain_risk"],
        b["symmetry_collapse_risk"],
        b["partial_orbit_split"],
        b["ionic_wide_gap_risk"],
    ]
    code = "".join(k for k, v in zip("DPHXRYOL", flags, strict=True) if v) or "-"
    row = [
        code,
        pct(d["contact"]["ratio"]),
        pct(b["max_relative_radius_change"]),
        b["sg_before"],
        b["sg_after"],
        pct(b["sym_ops_ratio"]),
        pct(b["heavy_pd_frac"]),
        pct(b["bond_chi_max"]),
        b["risk_sites"],
        h["entries"],
        round(1000 * h["floor_eV_atom"])
        if h.get("floor_eV_atom") is not None
        else None,
        h["competitors"],
    ]
    if objective == "ti_focused":
        t = [b["tolerances"][k] for k in ("0.1", "0.01")]
        checks = [
            [int(x["odd"]), x["sg"], x["multiple"], x["remainder"], int(x["permitted"])]
            for x in t
        ]
        common, wide = [charge(b["formal"][k]) for k in ("common", "wide")]
        row.extend(
            [
                checks[0],
                checks[1] if checks[0] != checks[1] else "=",
                int(b["false_even"]),
                common,
                wide,
            ]
        )
    return row


# ===========================================================
#                     Instrument Feedback
# ===========================================================
def inspect(cells, programs, task, seen):
    """Run the read-only instruments over the current proposals."""
    report = inspect_batch(
        cells,
        programs,
        task["scene"],
        task["objective"],
        {"anatomy": ["F1"]},
        seen,
        compass=True,
    )
    # 运行耗时与晶体性质无关，去掉它可避免相同观测产生不同提示词。
    report.pop("cpu")
    return report


def cards(report, objective):
    """Collect orbit information and short observation cards."""
    return {
        "orbits": {
            k: [g["sites"] for g in v.get("orbits", [])]
            for k, v in report["anatomy"].items()
        },
        "cards": [card(r, objective) for r in report["records"]],
    }


# ===========================================================
#                    Lineage & Root Context
# ===========================================================
def lineage(batch):
    """Select the fixed or highest-ranked child for continuation."""
    return next(children(batch)) if batch["pool"] == "fixed" else best(batch)


def cell(xyz, stats):
    """Encode lattice, sites and measured properties in compact units."""
    lattice, symbols, coords = xyz
    letters = {"TSM": "S", "TI_or_TCI": "I", "trivial": "T"}
    return [
        [round(1000 * x) for row in lattice for x in row],
        " ".join(
            s + ",".join(str(round(1000 * v) % 1000) for v in p)
            for s, p in zip(symbols, coords, strict=True)
        ),
        [
            round(1000 * stats["ed"]),
            stats["sg"],
            round(1000 * max(map(abs, stats["mu"]))),
            "".join(
                letters[stats[k]["label"]]
                for k in ("saved", "primitive", "conventional")
            ),
            pct(1 - stats["conventional"]["p"]["trivial"]),
        ],
    ]


def context(task, profile, history):
    """Recover the accessible cells and previous observations for one root."""
    past = [r for r in history if r["root"] == task["root"]]
    parent = [lineage(past[-1])] if past else []
    assert task["lineage"] == [p["id"] for p in parent]
    cells, _ = inputs(profile, profile, parent, task["arm"], task["objective"])
    public = {"R": cell(cells["R"], profile)}
    seen = [p["formula"] for b in past for p in b["proposals"]]
    if parent:
        public["tested"] = seen
        if "F1" in cells:
            public["F1"] = cell(cells["F1"], parent[0]["result"])
        if task["pool"] != "fixed":
            public["used"] = f"{task['load']}/5"
            if task["load"] >= 3:
                public["diversify"] = (
                    "Include connected reconstructions to open new frameworks."
                )
    return cells, public, seen


# ===========================================================
#                       Initial Messages
# ===========================================================
def start(payload, cache):
    """Construct the developer and first user messages."""
    validate_public(payload)
    return [message("developer", HEADER, True), message("user", dump(payload), cache)]


def first(task, public):
    """Encode the first task using only the public root context."""
    return start(
        ["DRAFT", task["objective"], task["scene"], task["wave"], public],
        task["wave"] == 1 or task["arm"] != "editor_clean",
    )
