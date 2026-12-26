"""Literal programs and static cards. This module does not propose or repair edits."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
import math
import re

import numpy as np
from pymatgen.core import Lattice, Structure

from crystal_editor.llm import editor_protocol
from crystal_editor.llm.editor_protocol import dump, open_cells
from crystal_editor.llm.v3_protocol import index, number, program
from crystal_editor.llm.v31_protocol import charge, pct
from crystal_editor.physics.editor_geometry import ratio
from crystal_editor.tools.editor_tools import (
    check_physics_priors,
    compile_program,
    dry_run_edit_program,
    inspect_hull_subsystem,
)
from crystal_editor.tools.edits import element, guard, pack


# ===========================================================
#                      Strict Edit Schema
# ===========================================================
FORMAT = {
    "type": "json_schema",
    "name": "crystal_hypotheses",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "edits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"p": {"type": "string"}, "why": {"type": "string"}},
                    "required": ["p", "why"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["edits"],
        "additionalProperties": False,
    },
}
LETTERS = {"trivial": "T", "TSM": "S", "TI_or_TCI": "I"}
VIEWS = ("saved", "primitive", "conventional")


# ===========================================================
#                    Slot & Vector Parsing
# ===========================================================
def parse(text, review=False):
    """Validate the response object and index each authored slot.

    Args:
        text: JSON returned by the editor.
        review: Interpret the first token as an explicit replacement slot.

    Returns:
        A mapping from slot indices to programs and their short predictions.

    Raises:
        ValueError: The response violates the edit schema or repeats a slot.
    """
    obj = json.loads(text)
    if (
        type(obj) is not dict
        or obj.keys() != {"edits"}
        or type(obj["edits"]) is not list
    ):
        raise ValueError("edits array")
    edits = obj["edits"]
    if (not review and len(edits) != 10) or (review and len(edits) > 3):
        raise ValueError("count")
    out = {}
    for j, x in enumerate(edits):
        if (
            type(x) is not dict
            or x.keys() != {"p", "why"}
            or any(type(v) is not str for v in x.values())
        ):
            raise ValueError("program and why")
        line = x["p"].strip()
        if review:
            pos, line = line.split(maxsplit=1)
            j = index(pos)
        if not 0 <= j < 10 or j in out:
            raise ValueError("invalid or repeated patch slot")
        out[j] = {"p": line, "why": x["why"]}
    return out


def vector(token, n):
    """Parse a comma-separated vector with an exact dimension."""
    raw = token.split(",")
    if len(raw) != n:
        raise ValueError("wrong vector length")
    return [number(x) for x in raw]


# ===========================================================
#                  Explicit Cell Construction
# ===========================================================
def new_cell(raw):
    """Parse a full ordered cell. No inferred sites, symmetry expansion or rescaling.

    Args:
        raw: Lattice parameters and ordered site literals following the N handle.

    Returns:
        A validated ordered structure in the submitted basis.

    Raises:
        ValueError: The lattice, element domain, fractional sites or contacts are
            invalid.
    """
    parts = raw.split(";")
    if not 3 <= len(parts) <= 33:
        raise ValueError("new cell needs 2..32 sites")
    label, coordinates = parts[0].split()
    if label != "lat":
        raise ValueError("expected lat")
    lattice = vector(coordinates, 6)
    a, b, c, alpha, beta, gamma = lattice
    if not all(0 < x < 180 for x in (alpha, beta, gamma)) or not all(
        0 < x <= 1000 for x in (a, b, c)
    ):
        raise ValueError("lattice lengths or angles")
    u, v, w = (math.cos(math.radians(x)) for x in (alpha, beta, gamma))
    # 三维晶胞要求度量张量行列式为正，退化晶格没有有效体积。
    det = 1 + 2 * u * v * w - u * u - v * v - w * w
    if det <= 1e-10:
        raise ValueError("non-positive lattice metric")
    volume = a * b * c * math.sqrt(det)
    # 先限制周期镜像的枚举范围，防止近退化晶格耗尽邻居表内存。
    if not 5 <= volume / (len(parts) - 1) <= 38:
        raise ValueError("volume per site")
    mat = Lattice.from_parameters(*lattice)
    if (
        not np.isfinite(mat.matrix).all()
        or not math.isclose(mat.volume, volume, rel_tol=1e-7)
        or np.linalg.svd(mat.matrix, compute_uv=False)[-1] < 0.25
    ):
        raise ValueError("ill-conditioned lattice")
    species = []
    coords = []
    for op in parts[1:]:
        verb, sym, vec = op.split()
        if verb != "site":
            raise ValueError("expected site")
        species.append(element(sym))
        xyz = vector(vec, 3)
        if any(t < 0 or t >= 1 for t in xyz):
            raise ValueError("fractional site outside [0,1)")
        coords.append(xyz)
    if len(set(species)) not in range(2, 6):
        raise ValueError("2..5 elements")
    return guard(Structure(mat, species, coords))


# ===========================================================
#             Program Execution & Instrumentation
# ===========================================================
def execute(line, cells):
    """Execute a new cell or one named-source edit."""
    src, command = line.split(maxsplit=1)
    if src == "N":
        c = new_cell(command)
        return c, ["N", command], {"ok": True, "origins": [None] * len(c)}
    if not re.fullmatch(r"R|F[1-9][0-9]*", src) or src not in cells:
        raise ValueError("unknown handle")
    code = program(line, cells)
    c, trace = compile_program(cells[src], code[1])
    if c is None:
        raise ValueError(
            f"{trace['error']} step {trace.get('step', '-')} sites {trace.get('conflict_sites', [])}"
        )
    return c, code, trace


def ti_card(b):
    """Encode filling and formal charge observations for the TI objective."""
    checks = []
    for name in ("0.1", "0.01"):
        s = b["tolerances"][name]
        checks.append(
            [int(s["odd"]), s["sg"], s["multiple"], s["remainder"], int(s["permitted"])]
        )
    return [
        checks[0],
        checks[1] if checks[1] != checks[0] else "=",
        int(b["false_even"]),
        charge(b["formal"]["common"]),
        charge(b["formal"]["wide"]),
    ]


def instrument(c, cells, code, trace, objective, quota):
    """Measure geometry, prior and MP diagnostics for an authored cell."""
    src, ops = code
    parent = cells.get(src)
    d = dry_run_edit_program(
        cells["R"],
        parent if parent is not None else cells["R"],
        ops if src != "N" else [],
        compiled=(c, trace),
    )
    b = check_physics_priors(
        c,
        parent,
        trace["origins"],
        compass=True,
        copies=1 if src == "N" else 2 ** sum(op[0] == "tile" for op in ops),
    )
    h = inspect_hull_subsystem(c, editor_protocol.MP, compass=True)
    flags = [
        not d["condensed"],
        b.get("steric_strain_risk"),
        b.get("symmetry_collapse_risk"),
        b.get("partial_orbit_split"),
        b["ionic_wide_gap_risk"],
        bool(b["risk_sites"]),
    ]
    escape = ("-" if src == "N" else str(int(not d["parent_match"]["wide"]))) + str(
        int(not d["root_match"]["wide"])
    )
    card = [
        "".join(k for k, t in zip("DRYOLG", flags, strict=True) if t) or "-",
        escape,
        quota.used(pack(c)),
        pct(d["contact"]["ratio"]),
        pct(b.get("max_relative_radius_change")),
        d["symmetry"]["sg"],
    ]
    if objective == "ti_focused":
        card.extend(ti_card(b))
    return h, card, b["formal"]["common"].get("balanced") is True


# ===========================================================
#                    Per-Slot Measurements
# ===========================================================
def measure(
    edits, raw, task, quota, *, origin="draft", protected=(), seen=(), blocked=()
):
    """Map each authored slot to its measured data or its actual failure.

    Args:
        edits: Authored programs keyed by slot.
        raw: Packed root and relaxed source cells.
        task: Objective, locks and limits for this visit.
        quota: Framework usage observed before allocation.
        origin: Draft, patch, reserve or baseline source.
        protected: Slots already using the new-cell allowance.
        seen: Previously attempted element ratios.
        blocked: Serialized geometries already dispatched.

    Returns:
        One observation or failure record per submitted slot, in input order.

    Raises:
        KeyError: Required root or task metadata is missing before slot evaluation.
    """
    cells = open_cells(raw)
    used = {ratio(raw["R"][1]), *seen}
    slots = set(protected)
    rows = []
    for i, x in edits.items():
        source = x["p"].split(maxsplit=1)[0] if x["p"].strip() else "?"
        row = {
            "slot": i,
            "origin": origin,
            "source": source,
            "line": x["p"],
            "why": x["why"],
            "id": f"{task['id']}_{origin}_{i}",
        }
        rows.append(row)
        try:
            if origin == "patch" and i in task.get("locked", ()):
                raise ValueError("protected slot")
            if source == "N":
                if (
                    len(slots | {i}) > min(3, task["max_new"])
                    or origin.startswith("reserve")
                    or origin == "baseline"
                ):
                    raise ValueError("new-cell quota")
                slots.add(i)
            if origin != "baseline" and (
                not 1 <= len(x["why"].split()) <= task.get("why_max", 15)
                or len(x["why"]) > 150
            ):
                raise ValueError("why length")
            c, code, trace = execute(x["p"], cells)
            h, card, common = instrument(
                c, cells, code, trace, task["objective"], quota
            )
            xyz = pack(c)
            key = ratio(xyz[1])
            repeat = key in used
            used.add(key)
            row.update(
                program=code,
                xyz=xyz,
                mp_known=bool(h["entries"]),
                mp_count=h["entries"],
                common=common,
                formula=c.composition.reduced_formula,
                card=card,
                repeated=repeat,
                redispatch=dump(xyz) in blocked,
            )
        except (
            ValueError,
            RuntimeError,
            ArithmeticError,
            IndexError,
            KeyError,
            TypeError,
        ) as exc:
            row["error"] = str(exc)[:96] or type(exc).__name__
    return rows


# ===========================================================
#                Screening & Review Eligibility
# ===========================================================
def hot(s, cut=0.025):
    """Check nontrivial conventional topology below the energy cutoff."""
    return (
        "ed" in s
        and s["ed"] <= cut
        and s["conventional"]["label"] in ("TI_or_TCI", "TSM")
    )


def problem(p):
    """Return the first reason a slot is ineligible for selection."""
    if "error" in p:
        return p["error"]
    if "ed" not in p.get("static", {}):
        return p.get("static", {}).get("failure", "screen failed")
    if p["redispatch"]:
        return "sent"
    if p["repeated"]:
        return "repeat"
    if p["mp_known"]:
        return "MP"
    return ""


def row_card(p):
    """Order is fixed. Missing measurements are never made up for failed edits."""
    if "error" in p:
        return [None, p["error"]]
    s = p["static"]
    stats = [None] * 5
    if "ed" in s:
        stats = [
            round(1000 * s["ed"]),
            round(1000 * max(map(abs, s["mu"]))),
            "".join(LETTERS[s[k]["label"]] for k in VIEWS),
            pct(1 - s["conventional"]["p"]["trivial"]),
            int(s["filling"]),
        ]
    return [p["formula"], *stats, p["mp_count"], problem(p), *p["card"]]


def skip_review(batch):
    """Skip review only for a complete clean draft with two strong slots."""
    return (
        len(batch) == 10
        and not any(map(problem, batch))
        and sum(hot(p["static"], 0.005) for p in batch) >= 2
    )


# ===========================================================
#                 Slot Locks & Patch Retention
# ===========================================================
def deep_slots(original):
    """The lock uses raw static measurements, independently of rounded feedback cards."""
    # 静态锁槽用未舍入的 −20 meV/atom 阈值保护首稿，终态深稳 T 另取 −25 meV/atom。
    return sorted(
        p["slot"]
        for p in original
        if not problem(p)
        and hot(p["static"], -0.020)
        and max(map(abs, p["static"]["mu"])) < 0.1
        and 1 - p["static"]["conventional"]["p"]["trivial"] >= 0.80
    )


def pool(original, patch, *, locked=()):
    """Retain first drafts when a proposed revision cannot be used."""
    active = {p["slot"]: p for p in original}
    for p in patch:
        i = p["slot"]
        if i in locked or problem(p):
            continue
        if any(q.get("formula") == p["formula"] for j, q in active.items() if j != i):
            continue
        active[i] = p
    return list(active.values())
