"""Independent standard-library checks for public seats, matched effects and documentation."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit


# ===========================================================
#                       Table Locations
# ===========================================================
if not __debug__:
    raise RuntimeError("Run with assertions enabled")

F = Path("experiments/editor_v5_final_1000f/tables")
N = Path("experiments/editor_v5_nollm_1000f/tables")
V = Path("tables")


# ===========================================================
#                    Table & Root Inventory
# ===========================================================
def read(d, f):
    """Read a public CSV table by directory and stem."""
    with (d / (f + ".csv")).open() as st:
        return list(csv.DictReader(st))


def inventory():
    """Reconcile table dimensions, panel membership and blind metadata."""
    for folder, counts in (
        (
            F,
            dict(
                TI_fill=128,
                breakdown=204,
                budget_segments=12,
                concentration=20,
                paired=8,
                pools=10,
                purge=4,
                resources=10,
                root_differences=48,
                root_totals=288,
                seats=1200,
                static=4,
                waves=18,
            ),
        ),
        (
            N,
            dict(
                dispersion=30, paired=210, roots=768, seats=3177, summary=19, waves=30
            ),
        ),
        (V, dict(editor_v6_resources=88, editor_v6_science=528, editor_v6_waves=264)),
    ):
        assert {f.stem for f in folder.glob("*.csv")} == set(counts)
        for name, n in counts.items():
            items = read(folder, name)
            assert len(items) == n and all(
                None not in r and None not in r.values() for r in items
            ), (folder, name)
    assert {r["id"] for r in read(F, "TI_fill")} == {
        r["id"] for r in read(F, "seats") if r["TI_fill"] == "True"
    }
    purge = read(F, "purge")
    assert (
        sum(int(x["before"]) for x in purge)
        == sum(int(x["after"]) for x in purge)
        == 5000
    )
    for row in purge:
        if row["role"] == "blocked":
            for suffix in ("", "_components"):
                assert int(row["after" + suffix]) - int(row["before" + suffix]) == sum(
                    int(x["removed" + suffix]) for x in purge
                )
            continue
        for suffix in ("", "_components"):
            assert int(row["before" + suffix]) - int(row["removed" + suffix]) == int(
                row["after" + suffix]
            )
    panel = json.loads(Path("data/roots.json").read_bytes())
    assert len(panel) == 5
    roots = set()
    for i, pool in enumerate(panel, 1):
        assert Counter(x["scene"] for x in pool) == {"A": 22, "B": 3, "C": 23}
        for r in pool:
            profile = r["profile"]
            assert set(r) == {"id", "scene", "profile"} and profile["id"] == r["id"]
            assert set(profile) == set(
                "id xyz ed fmax mu sg primitive saved conventional filling".split()
            )
            assert (
                len(profile["xyz"][1]) == len(profile["xyz"][2]) == len(profile["mu"])
            )
            roots.add(("pool" + str(i), r["scene"], r["id"]))
    assert len({r[-1] for r in roots}) == 240
    for folder in [F, N]:
        seats = read(folder, "seats")
        assert {(r["pool"], r["scene"], r["root"]) for r in seats} <= roots
        waves = Counter((r["pool"], r["arm"], r["wave"]) for r in seats)
        for r in read(folder, "waves"):
            assert waves[r["pool"], r["arm"], r["wave"]] == int(
                r["F" if folder == F else "formal"]
            )
    meta = json.loads(Path("data/baseline.json").read_bytes())
    assert set(meta) == {"editor", "controls"}
    assert round(meta["controls"]["validation"]["auroc"], 4) == 0.9518
    assert round(meta["editor"]["audits"][-1]["auc"], 4) == 0.9514
    print("22 public tables, 240 roots, waves and blind validation metadata OK")


# ===========================================================
#                     Documentation Checks
# ===========================================================
def links():
    """Verify local Markdown paths and anchors without relying on ignored HTML."""
    ignored_html = "/report.html" in Path(".gitignore").read_text().splitlines()
    report = Path("report.html").resolve()
    count = 0
    for doc in [Path("README.md"), *Path("docs").glob("*.md")]:
        content = doc.read_text()
        urls = re.findall(r"\]\(([^)]+)\)", content)
        urls += re.findall(r"""\b(?:href|src)=["']([^"']+)["']""", content)
        for url in urls:
            parts = urlsplit(url)
            if parts.scheme == "https":
                continue
            target = doc.parent / unquote(parts.path) if parts.path else doc
            resolved = target.resolve()
            # 本地生成的报告可能存在，仍不能让未发布的链接通过检查。
            assert not (ignored_html and resolved == report), (doc, url)
            assert target.exists() and resolved.is_relative_to(Path.cwd()), (doc, url)
            if parts.fragment:
                headers = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                slugs = {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headers
                }
                assert unquote(parts.fragment) in slugs, (doc, url)
            count += 1
    print(f"Local Markdown links: {count} OK")


def rows(s):
    """Extract table cells from Markdown rows."""
    return [
        [c.strip().replace("**", "") for c in line[1:-1].split("|")]
        for line in s.splitlines()
        if line.startswith("| ") and line.endswith("|")
    ]


def check(s, vals):
    """Check the document against the expected values."""
    assert list(map(str, vals)) in rows(s), vals


def readme_results(text):
    """Rebuild both README comparisons from public outcomes and measured charges."""
    summary = {(r["pool"], r["arm"]): r for r in read(N, "summary")}
    costs = {(r["scope"], r["arm"]): r for r in read(F, "resources")}
    names = {
        "no_llm_open": "开放启发式",
        "no_llm_rule": "化学替位",
        "v4_clean": "单轮编辑",
        "v5_react": "闭环编辑",
    }
    controls = ("no_llm_open", "no_llm_rule")
    for title, scope, arms in (
        ("五池对照", "all", (*controls, "v5_react")),
        ("池 3 四轨对照", "pool3", (*controls, "v4_clean", "v5_react")),
    ):
        marker = "### " + title
        assert text.count(marker) == 1, title
        section = text.split(marker, 1)[1].split("\n##", 1)[0]
        table = rows(section)
        header = (
            ["轨道", "严格命中（预算产率）", "深稳命中", "Q_rob", "新骨架 K"]
            if scope == "all"
            else ["轨道", "严格命中 / 200", "深稳命中"]
        )
        assert len(table) == len(arms) + 1, title
        assert table[0] == [*header, "API 美元/千次评估"], title
        for arm, cells in zip(arms, table[1:], strict=True):
            r = summary[scope, arm]
            # 两张表都按预算计算产率，五池化学替位另列实际派发口径。
            hits, budget, sent = (int(r[k]) for k in ("T", "budget", "F"))
            assert budget - sent == int(r["empty"]), (scope, arm)
            assert budget == (1000 if scope == "all" else 200), (scope, arm)
            if scope == "all" and arm == "no_llm_rule":
                actual = f"{hits}/{sent:,}（{hits / sent:.1%}）"
                assert actual in section, (title, arm, actual)
            usd = 0 if arm in controls else float(costs[scope, arm]["usd_per_1000_F"])
            expected = [
                f"{names[arm]} `{arm}`",
                f"{hits}/{budget:,}（{hits / budget:.1%}）",
                r["deep_T"],
            ]
            if scope == "all":
                expected.extend([r["Qrob"], r["K"]])
            expected.append(f"{usd:.2f}")
            assert cells == expected, (title, arm, cells, expected)
    print("README five-pool and pool 3 comparisons (3 + 4 rows) OK")


# ===========================================================
#                   Statistical Comparisons
# ===========================================================
def signs(a):
    """Recompute the two-sided sign-flip probability."""
    d = Counter({0: 1})
    for x in a:
        if not x:
            continue
        t = Counter()
        for k, v in d.items():
            t[k + x] += v
            t[k - x] += v
        d = t
    return sum(v for k, v in d.items() if abs(k) >= abs(sum(a))) / sum(d.values())


def same(a, b):
    """Compare published numeric values at the audit tolerance."""
    assert math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-18), (a, b)


# ===========================================================
#               Budget & Outcome Reconciliation
# ===========================================================
inventory()
links()
readme_results(Path("README.md").read_text())
final = Path("docs/EDITOR_V5_FINAL.md").read_text()
v6 = Path("docs/EDITOR_V6_FUSION_SIM.md").read_text()
controls = Path("docs/EDITOR_V5_NOLLM.md").read_text()
for d, rootname, expected in [(F, "root_totals", 288), (N, "roots", 768)]:
    seats = read(d, "seats")
    metrics = "F T T_fresh TI_fill I K E Qrob deep_T".split()
    if d == N:
        metrics += ["G20", "G50"]
    groups = defaultdict(Counter)
    ids = set()
    for s in seats:
        assert s["id"] not in ids
        ids.add(s["id"])
        groups[s["pool"], s["scene"], s["root"], s["arm"]].update(
            {k: 1 if k == "F" else int(s[k] == "True") for k in metrics}
        )
    roots = read(d, rootname)
    assert len(roots) == expected
    data = {}
    for r in roots:
        k = r["pool"], r["scene"], r["root"], r["arm"]
        assert k not in data
        data[k] = groups.pop(k, Counter())
        for m in metrics:
            assert data[k][m] == int(r[m])
    assert not groups
    for p in read(d, "paired"):
        scope = p.get("scope", "pool3")
        arms = (p.get("left", "v4_clean"), p.get("right", "v5_react"))
        diff = defaultdict(int)
        pool = Counter()
        for (q, _scene, r, a), x in data.items():
            if a not in arms or scope not in ["all", q]:
                continue
            delta = x[p["field"]] * (1 if a == arms[1] else -1)
            diff[r] += delta
            pool[q] += delta
        same(p.get("p", p.get("p_two_sided")), signs(diff.values()))
        assert (int(p["wins"]), int(p["ties"]), int(p["losses"])) == tuple(
            sum((n > 0) - (n < 0) == i for n in diff.values()) for i in [1, 0, -1]
        )
        if scope == "all":
            same(p["pool_p"], signs(pool.values()))
        same(p["delta_pp"], sum(diff.values()) * 100 / int(p.get("budget", "200")))
    print(
        d,
        len(seats),
        "seats",
        len(roots),
        "root-arm records",
        len(read(d, "paired")),
        "paired estimates + exact root and pool p values OK",
    )
for row in read(F, "pools"):
    if row["scope"] == "paired" or (row["scope"] == "all" and row["arm"] == "v4_clean"):
        continue
    label = (
        ("合计" if row["scope"] == "all" else row["scope"][-1]) + " " + row["arm"][:2]
    )
    check(
        final,
        [
            label,
            row["F_roots"] + " / " + row["T_roots"],
            row["E"],
            row["T"],
            f"{float(row['T_rate']):.1%}",
            *[
                row[x]
                for x in ("T_fresh", "deep_T", "I", "Qrob", "TI_fill", "K", "K_wide")
            ],
        ],
    )
for row in read(F, "resources"):
    if row["scope"] not in ("all", "paired") or (
        row["arm"] == "v4_clean" and row["scope"] == "all"
    ):
        continue
    label = ("五池" if row["scope"] == "all" else "池 3") + " " + row["arm"][:2]
    check(
        final,
        [
            label,
            row["usd"],
            *[
                f"{float(row[x]):.2f}"
                for x in (
                    "usd_per_1000_F",
                    "usd_per_1000_E_unique",
                    "usd_per_1000_T_unique",
                    "usd_per_1000_T_fresh_unique",
                    "T_min",
                    "I_min",
                )
            ],
        ],
    )
    same(
        row["usd"],
        (
            80 * int(row["ordinary"])
            + 4 * int(row["cached"])
            + 100 * int(row["write"])
            + 400 * int(row["output"])
        )
        / 1e7,
    )
print("V5 7 pool and total rows, 3 main cost rows and repricing OK")
for r in read(N, "summary"):
    check(
        controls,
        [
            r["pool"],
            r["arm"],
            r["budget"],
            r["F"],
            r["empty"],
            f"{int(r['T']) / int(r['budget']):.1%}",
            f"{int(r['T']) / int(r['F']):.1%}",
            *[
                r[k]
                for k in (
                    "T",
                    "deep_T",
                    "I",
                    "Qrob",
                    "TI_fill",
                    "K",
                    "E",
                    "T_fresh",
                    "G20",
                    "G50",
                )
            ],
        ],
    )
print("Controls 19 summary rows OK")


# ===========================================================
#                   Simulation Table Checks
# ===========================================================
science = {(r["scope"], r["rule"], r["field"]): r for r in read(V, "editor_v6_science")}
res = read(V, "editor_v6_resources")
assert len(res) == 88 and len(science) == 528 and len(read(V, "editor_v6_waves")) == 264
for r in res:
    s = r["scope"]
    key = r["rule"]
    if s not in ("pool3", "final"):
        continue
    name = dict(
        fast_only="纯快", deep_react="v5", wave_w2="W2", wave_w23="W23", wave_w3="W3"
    ).get(key, key)
    group = "五池" if s == "final" else "池3"
    money = [
        r["deleted"] + "/" + r["new"],
        r["requested"],
        *[
            f"{float(r[k]):.2f}"
            for k in (
                "net_per_k",
                "net_with_extra_per_k",
                "net_per_k_T",
                "net_with_extra_per_k_T",
                "read_pct" if key == "deep_react" else "compact_read_pct",
                "F_min",
                "T_min",
            )
        ],
    ]
    check(v6, [group, name, *money])
    hit = [
        f"{float(science[s, key, k]['point_pct' if k not in ('TI_fill', 'K') else 'point']):.2f}"
        for k in ("T", "deep", "I", "Qrob", "TI_fill", "K")
    ]
    assert [group, name, r["measured"], f"{float(r['unmeasured_pct']):.2f}", *hit] in [
        row[:-1] for row in rows(v6)
    ], (s, key, hit)
print(
    "v6 16 cost / timing and 16 outcome rows agree with main tables for all 8 strategies in both scopes"
)
