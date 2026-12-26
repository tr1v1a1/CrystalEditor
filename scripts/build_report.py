"""Compile and verify the offline CrystalEditor report."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, localcontext
from html import escape
from itertools import product
from math import hypot

import nollm_report
from editor_data import ARMS, FINAL, ROOT, read, summary, table
from editor_figures import figures


# ===========================================================
#                        Report Labels
# ===========================================================
LABELS = {
    "deep_T": r"$T_{\mathrm{deep}}$",
    "T_fresh": r"$T_{\mathrm{fresh}}$",
    "TI_fill": r"$\mathrm{TI}_{\mathrm{fill}}$",
    "Qrob": r"$Q_{\mathrm{rob}}$",
}
# 由 pymatgen 2025.6.14 的 SpaceGroup.from_int_number(n).symbol 提取，
# 只收录六条轨迹和前三个高频空间群，保留标准库离线构建能力。
SPACE_GROUPS = {
    10: "P12/m1",
    15: "C12/c1",
    123: "P4/mmm",
    164: "P-3m1",
    166: "R-3m",
    187: "P-6m2",
}


def space_group(number):
    """Typeset the Hermann–Mauguin symbol in the archived crystallographic setting."""
    symbol = re.sub(r"-(\d)", r"\\bar{\1}", SPACE_GROUPS[number])
    return f"${symbol}$（第 {number} 号）"


# ===========================================================
#             Offline Display & Inline Mathematics
# ===========================================================
def math_markup(text):
    """Compile paired Markdown math delimiters into offline KaTeX targets."""

    def replace(match):
        """Keep TeX in one attribute so comparison signs never become HTML."""
        block = match[1] == "$$"
        tag, cls = ("div", "equation math") if block else ("span", "math")
        expression = match[2].strip()
        if not expression or "$" in expression:
            raise ValueError(f"Invalid math expression {expression!r}")
        expression = re.sub(r"(?<!\\)%", r"\\%", expression)
        source = escape(expression, quote=True).replace("\\", "&#92;")
        return f'<{tag} class="{cls}" data-tex="{source}" role="math"></{tag}>'

    # 整条公式一次转换，保留换行与对齐关系，避免小于号被解析成标签。
    rendered = re.sub(r"(\$\$|\$)([^$]+?)\1", replace, text)
    if "$" in rendered or "\\" in rendered:
        raise ValueError("Unparsed math delimiter or TeX command in HTML")
    return rendered


def probability_tex(p):
    """Express a small positive probability to three significant digits."""
    if not 0 < p <= 1:
        raise ValueError("Expected a nonzero probability")
    if p >= 0.01:
        return f"{p:.4f}".rstrip("0").rstrip(".")
    base, power = f"{p:.2e}".split("e")
    return rf"{base} \times 10^{{{int(power)}}}"


def table_probability(p):
    """Match the interactive table precision, preserving small nonzero values."""
    if p < 0.001:
        return "$" + probability_tex(p) + "$"
    if p == 1:
        return "1.000"
    # 表格与浏览器 toPrecision(4) 的舍入规则一致，1 单独显示为 1.000。
    with localcontext(rounding=ROUND_HALF_UP):
        return f"{Decimal.from_float(p):.4g}".rstrip("0").rstrip(".")


def effect_tex(row, actual=False):
    """Combine a paired effect, root interval and two-sided probability."""
    key = "actual_" if actual else ""
    delta, lo, hi, p = (row[key + suffix] for suffix in ("delta_pp", "lo", "hi", "p"))
    return (
        rf"${delta:+.2f}\,\mathrm{{pp}}$，"
        rf"$95\%\,\mathrm{{CI}}\,[{lo:+.2f},\,{hi:+.2f}]\,\mathrm{{pp}}$，"
        rf"$p={probability_tex(p)}$"
    )


# ===========================================================
#                 HTML Tables & Summary Cards
# ===========================================================
def grid(head, rows, ident):
    """Render a scrollable HTML table with escaped headers and cells."""

    def line(row, tag):
        """Render one escaped row."""
        # 只标记单一策略所在行，配对比较中不突出其中一方。
        arm = None
        if tag == "td":
            if ident in {"offsummary", "offwaves", "armCost", "waveSummary"}:
                arm = row[1]
            elif ident in {"offbill", "coreTable"}:
                arm = row[0]
        role = ""
        if arm == nollm_report.REACT:
            role = ' class="current"'
        elif arm in (nollm_report.OPEN, nollm_report.RULE):
            role = ' class="baseline"'
        cells = []
        for column, value in enumerate(row):
            text = escape(str(value)).replace("\n", "<br>")
            if ident == "coreTable" and tag == "td" and column == 0:
                name = (
                    "闭环编辑" if arm == nollm_report.REACT else nollm_report.NAMES[arm]
                )
                text = f"<span>{name}</span><code>{text}</code>"
            elif arm == value == nollm_report.REACT:
                text = f'<span class="pill-yes">{text}</span>'
            cells.append(f"<{tag}>{text}</{tag}>")
        return f"<tr{role}>" + "".join(cells) + "</tr>"

    return (
        f'<div class="scroll" tabindex="0"><table id="{ident}"><thead>'
        + line(head.split() if isinstance(head, str) else head, "th")
        + "</thead><tbody>"
        + "".join(line(r, "td") for r in rows)
        + "</tbody></table></div>"
    )


def core_table(data, resources):
    """Compare all five pools using the same budget and the single-arm hull."""
    react = next(r for r in resources if r["arm"] == nollm_report.REACT)
    assert react["scope"] == "all" and data["usd"] == 0
    rows = []
    for arm in (nollm_report.OPEN, nollm_report.RULE, nollm_report.REACT):
        r = nollm_report.outcome(data, "all", arm)
        cost = react["usd"] if arm == nollm_report.REACT else data["usd"]
        # 空席只进入预算分母。费用按实际派发次数归一化，稳健性按单轨竞争计。
        assert r["F"] + r["empty"] == r["budget"]
        rows.append(
            (
                arm,
                f"{r['budget']:,}",
                f"{r['F']:,}",
                r["empty"],
                f"{r['T']}（{r['T'] / r['budget']:.1%}）",
                f"{r['T'] / r['F']:.1%}",
                r["T_fresh"],
                r["deep_T"],
                r["I"],
                r["TI_fill"],
                r["Qrob"],
                r["K"],
                f"{1000 * cost / r['F']:.2f}",
            )
        )
    headers = (
        "提案策略",
        "预算席\n$B$",
        "实派\n$F$",
        "空席",
        "严格命中\n$T$（$T/B$）",
        "实派产率\n$T/F$",
        "历史新颖\n" + LABELS["T_fresh"],
        "深稳\n" + LABELS["deep_T"],
        "高置信\n$I$",
        "填充相容\n" + LABELS["TI_fill"],
        "竞争相稳健\n" + LABELS["Qrob"],
        "新骨架\n$K$",
        "API 费用\n美元/千 $F$",
    )
    return grid(headers, rows, "coreTable")


def cards(d):
    """Collect headline results and paired comparisons for the template."""
    a = d["total"]
    pairs = {x["field"]: x for x in d["paired"]}
    t = pairs["T"]
    diff = t["react"] - t["control"]
    out = {
        "n": t["react_F"],
        "delta": diff,
        "v3rate": f"{d['v3']['T_pct']:.2f}%",
        "minRate": f"{min(r['T_rate'] for r in d['pools']):.1%}",
        "maxRate": f"{max(r['T_rate'] for r in d['pools']):.1%}",
        "sd": f"{d['sd'] * 100:.2f}",
        "total": f"{a['F']:,}",
        "reactT": a["T"],
        "globalT": f"{a['T_rate']:.1%}",
        "freshmin": a["T_fresh_excluding_ratio_only"],
        "shift": f"{d['plan']['shift_eV'] * 1000:.2f}",
        "model": escape(d["plan"]["model"]),
        "effort": escape(d["plan"]["effort"]),
        "perwave": " / ".join(map(str, d["plan"]["waves"])),
        "frozen": f"{d['history']['frozen'] + d['history']['supplement']:,}",
        "exposed": f"{sum(d['history'].values()):,}",
    }
    # 深稳与浅稳只划分严格命中，填充相容等子集可以彼此重叠。
    deep = a["deep_T"]
    shallow = a["T"] - deep
    assert 0 <= deep <= a["T"] and a["T"] > 0
    out.update(
        uniqueE=a["E_unique"],
        uniqueT=a["T_unique"],
        freshCount=a["T_fresh"],
        highConfidence=a["I"],
        robustCount=a["Qrob"],
        newFrameworks=a["K"],
        deepCount=deep,
        shallowCount=shallow,
        deepShare=f"{deep / a['T']:.5%}",
        shallowShare=f"{shallow / a['T']:.5%}",
        deepPct=f"{deep / a['T']:.1%}",
        shallowPct=f"{shallow / a['T']:.1%}",
    )
    out["paired"] = grid(
        r"终点 v4 v5 $\Delta$(pp) 95%区间 双侧$p$ 胜/平/负",
        [
            (
                LABELS.get(k, f"${k}$"),
                r["control"],
                r["react"],
                f"{r['delta_pp']:+.1f}",
                f"[{r['ci95_low_pp']:+.1f}, {r['ci95_high_pp']:+.1f}]",
                table_probability(r["p_two_sided"]),
                f"{r['wins']}/{r['ties']}/{r['losses']}",
            )
            for k, r in pairs.items()
        ],
        "pairTable",
    )
    out["pooltable"] = grid(
        r"池 $F$ $E$ $T$ $T/F$ $T_{\mathrm{fresh}}$ $T_{\mathrm{deep}}$ $I$ $Q_{\mathrm{rob}}$ $\mathrm{TI}_{\mathrm{fill}}$ $K$",
        [
            (
                r["scope"][-1],
                r["F"],
                r["E"],
                r["T"],
                f"{r['T_rate']:.1%}",
                r["T_fresh"],
                r["deep_T"],
                r["I"],
                r["Qrob"],
                r["TI_fill"],
                r["K"],
            )
            for r in d["pools"]
        ],
        "poolTable",
    )

    def ti(z):
        """Format the TI subset."""
        return z["T"] - z["TSM"]

    energy = []
    for label, (x, y) in zip(["深稳", "浅稳"], d["energy"], strict=True):
        energy.append(
            (
                label,
                x["T"],
                y["T"],
                f"{y['T'] - x['T']:+}",
                x["TSM"],
                y["TSM"],
                f"{y['TSM'] - x['TSM']:+}",
                f"{ti(y) - ti(x):+}",
            )
        )
    out["energy"] = grid(
        "能区 v4·T v5·T ΔT v4·TSM v5·TSM ΔTSM ΔTI/TCI", energy, "energy"
    )
    out.update(
        shallow=int(energy[1][3]), semis=int(energy[1][6]), ins=int(energy[1][7])
    )

    def source(scope, arm, group, key):
        """Find the requested source statistic."""
        return next(
            r
            for r in d["sources"]
            if (r["scope"], r["arm"], r["group"], r["key"]) == (scope, arm, group, key)
        )

    rows = []
    for k in ["R", "F_i", "N", "draft", "patch", "reserve"]:
        g = "by_source" if k in ("R", "F_i", "N") else "by_version"
        x, y = [source("paired", arm, g, k) for arm in ARMS]
        z = source("all", ARMS[1], g, k)
        rows.append(
            (k, x["F"], x["T"], y["F"], y["T"], f"{y['T'] - x['T']:+}", z["F"], z["T"])
        )
        if g == "by_source":
            out["d" + k] = rows[-1][5]
        if k == "N":
            out["N"] = f"{z['T']}/{z['F']} = {z['T_rate']:.1%}"
    source_labels = {
        "F_i": "历史子代",
        "R": "母体 R",
        "N": "新建 N",
        "draft": "首稿",
        "patch": "修订稿",
        "reserve": "备用稿",
    }
    rows = [(source_labels[r[0]], *r[1:]) for r in rows]
    out["source"] = grid(
        "来源 v4·F v4·T v5·F v5·T 配对ΔT 五池F 五池T", rows, "sourceTable"
    )
    side = [
        r
        for r in d["sources"]
        if r["scope"] == "all"
        and r["arm"] == ARMS[1]
        and r["group"] == "by_handle"
        and r["key"].startswith("F")
        and int(r["key"][1:]) >= 2
    ]
    out["side"] = f"{sum(r['T'] for r in side)}/{sum(r['F'] for r in side)}"
    out["stages"] = grid(
        "阶段 v4·T/F v4产率 v5·T/F v5产率 派发密度",
        [
            (
                i,
                f"{x[1]}/{x[0]}",
                f"{x[1] / x[0]:.2%}",
                f"{y[1]}/{y[0]}",
                f"{y[1] / y[0]:.2%}",
                f"{y[0] // x[0]} ∶ 1",
            )
            for i, (x, y) in enumerate(
                d["stage"]
                + [[[t["control_F"], t["control"]], [t["react_F"], t["react"]]]],
                1,
            )
        ],
        "stageTable",
    )
    return out


# ===========================================================
#                     Earlier Experiments
# ===========================================================
def earlier(d):
    """Format the earlier editor experiments."""
    s = d["v3"]
    v = d["v2"]
    out = {
        "v2n": v["denominator"],
        "v2diff": f"{v['delta_pp']:+.2f}",
        "v2ci": f"[{v['ci_low']:+.2f}, {v['ci_high']:+.2f}]",
        "v2roots": v["paired_roots"],
        "v2t": v["tools"],
        "v2r": v["control"],
        "v2p": f"{v['p_two_sided']:.2f}",
        "n3": f"{s['F']:,}",
        "t3": s["T"],
        "holm": len(d["holm"]),
        "minp": f"{min(x['holm_p'] for x in d['holm']):.4f}",
    }
    out["fixed"] = grid(
        r"目标 策略 $F$ $E/F$ $T$ $T/F$ TSM $\mathrm{TI}_{\mathrm{fill}}$ $I$",
        [
            (
                r["objective"],
                r["arm"].removeprefix("editor_"),
                r["F"],
                f"{r['E_pct']:.2f}%",
                r["T"],
                f"{r['T_pct']:.2f}%",
                r["TSM"],
                r["TI_fill"],
                r["I"],
            )
            for r in d["fix"]
        ],
        "fixed",
    )
    rows = []
    for key, label in [("steric_strain_risk", "局部尺寸失配"), ("mp", "MP 已知配比")]:
        x, y = sorted(
            (
                r
                for r in d["repairs"]
                if r["objective"] == "general" and r["risk"] == key
            ),
            key=lambda r: r["arm"],
        )
        rows.append(
            [
                label,
                *[f"{i['fixed']}/{i['exposed']} · {i['pct']:.2f}%" for i in (x, y)],
                f"{y['pct'] / x['pct']:.1f}×",
            ]
        )
    out["repair"] = grid("首稿风险 自审修订 仪器辅助 比率", rows, "repair")
    out["holmTable"] = grid(
        "目标 对照 终点 配对母体数 每轨预算 差值(pp) 95%区间(pp) 原始$p$ Holm校正$p$",
        [
            (
                x["objective"],
                x["baseline"].removeprefix("editor_"),
                LABELS.get(x["endpoint"], x["endpoint"]),
                x["paired_roots"],
                x["denominator"],
                f"{x['delta_pp']:+.2f}",
                f"[{x['ci_low']:+.2f}, {x['ci_high']:+.2f}]",
                table_probability(x["p_two_sided"]),
                table_probability(x["holm_p"]),
            )
            for x in d["holm"]
        ],
        "holm",
    )
    a, b = d["diag"]
    out.update(
        n4=a["F"],
        swaps=sum(d["swap"]["changes"].values()),
        calcs=d["swap"]["formal"],
        pre=f"{a['T_rate']:.2%}",
        post=f"{b['T_rate']:.2%}",
        inc=f"{(b['T_rate'] - a['T_rate']) * 100:+.2f}",
        incT=b["T_unique"] - a["T_unique"],
    )
    out["v4table"] = grid(
        "策略 F E T T/F TSM I K 美元/千T",
        [
            (
                k,
                r["F"],
                r["E"],
                r["T"],
                f"{r['T_rate']:.2%}",
                r["TSM"],
                r["I"],
                r["K"],
                f"{r['usd'] * 1000 / r['T_unique']:.2f}",
            )
            for k, r in d["val"].items()
        ],
        "v4",
    )
    tools = d["val"]["v4_tools"]["resources"]
    out.update(v4patch=tools["patch_static"], v4sent=tools["patch_formal"])
    return out


# ===========================================================
#                Cost & Throughput Comparisons
# ===========================================================
def costs(d):
    """Build the measured and simulated cost comparisons."""
    a = d["resources"][1]
    old = d["old"]
    ledger = d["ledger"]
    out = {
        "oldcache": f"{old['read']:.2%}",
        "oldcost": f"{old['usd']:.2f}",
        "oldcalls": f"{old['requests']:,}",
        "bill": f"{d['bill']['usd']:.2f}",
        "cache": f"{d['bill']['prompt_cache_hit_rate']:.2%}",
        "cross": f"{a['cross_rate']:.2%}",
        "review": f"{a['review_rate']:.2%}",
        "trunc": d["errors"],
        "price": f"{a['usd_per_1000_F']:.2f}",
        "calls": f"{d['bill']['requests']:,}",
        "v3price": f"{next(r['usd'] for r in ledger if r['run'] == 'editor_v3_full_001') * 1000 / d['v3']['F']:.2f}",
        "lock": a["protected"],
        "sent": a["protected_dispatched"],
        "count": a["review_n"],
        "skips": a["review_skips"],
    }
    out["armcost"] = grid(
        "范围 轨道 实派F API笔数 实付美元 美元/千F 美元/千去重T 缓存读 F/min",
        [
            (
                "池 3" if r["scope"] == "pool3" else "五池",
                r["arm"],
                r["F"],
                r["requests"],
                f"{r['usd']:.7f}",
                f"{r['usd_per_1000_F']:.2f}",
                f"{r['usd_per_1000_T_unique']:.2f}",
                f"{r['prompt_cache_hit_rate']:.2%}",
                f"{r['F_min']:.2f}",
            )
            for r in d["billing"]
        ],
        "armCost",
    )
    out["ledger"] = grid(
        "阶段 API笔数 美元 缓存读 估计CU",
        [
            (
                r["label"],
                r["requests"],
                f"{r['usd']:.7f}",
                f"{r['read']:.2%}" if r["read"] else "—",
                f"{r['cu']:.2f}",
            )
            for r in ledger
        ],
        "ledgerTable",
    )
    out.update(
        usd=f"{sum(x['usd'] for x in ledger):.2f}",
        cu=f"{sum(x['cu'] for x in ledger):.2f}",
        hold=f"{d['hold']:.2f}",
        finalcu=f"{next(x['cu'] for x in ledger if x['run'] == 'editor_v5_final_1000f'):.2f}",
    )
    sim = {(r["scope"], r["rule"]): r for r in d["sim"]}
    adaptive = sim["final", "C"]
    c = sim["final", "wave_w2"]
    p = sim["pool3", "wave_w2"]
    for k, v in (("all", c), ("pair", p)):
        ref = sim[v["scope"], "deep_react"]
        out[k + "save"] = f"{1 - v['first'] / ref['first']:.1%}"
    out.update(
        adaptiveRate=f"{adaptive['science']['T']['point_pct']:.2f}%",
        adaptiveMissing=adaptive["unmeasured"],
        adaptiveUnit=f"{adaptive['net_with_extra_per_k']:.2f}",
        adaptiveCompact=f"{adaptive['compact_per_k']:.2f}",
        mainunit=f"{c['net_with_extra_per_k']:.2f}",
        nowhy=f"{c['net_with_extra_per_k'] - c['why_saving_per_k']:.2f}",
        w2speed=f"{c['F_min']:.2f}",
        w2rate=f"{c['science']['T']['point_pct']:.2f}%",
        w2missing=c["unmeasured"],
        historicalNoHitReviews=sim["final", "deep_react"]["review_A_no_T"],
        replayNoHitReviews=c["review_A_no_T"],
        gap=f"{sim['final', 'deep_react']['science']['T']['point_pct'] - c['science']['T']['point_pct']:.2f}",
        speed=f"{p['F_min'] / d['resources'][0]['F_min']:.3f}",
    )
    return out


# ===========================================================
#           Authoritative Pools & Physical Profiles
# ===========================================================
def crystal_records():
    """Join authoritative seat IDs and pool names while retaining all geometry."""
    raw = (ROOT / "data/crystals.js").read_text()
    records = json.loads(raw.removeprefix("window.CRYSTALS = ").removesuffix(";\n"))
    seats = table("seats")
    pools = {r["id"]: r["pool"] for r in seats}
    final = [r for r in records["rows"] if r["stage"] == "终轮"]
    # 原始记录中的 search 是目录名，池号由正式席位表按唯一标识给出。
    assert len(pools) == len(seats) == len(final) == 1200
    assert set(pools) == {r["id"] for r in final}
    assert set(pools.values()) == {f"pool{i}" for i in range(1, 6)}
    for row in final:
        row["pool"] = pools[row["id"]]
    return records


def physical_profile(records, controls):
    """Tabulate thermodynamic, force and symmetry classes for the sealed v5 arm."""
    hits = [
        r
        for r in records["rows"]
        if r["stage"] == "终轮" and r["arm"] == "v5_react" and r["T"]
    ]
    official = nollm_report.outcome(controls, "all", "v5_react")
    assert len(hits) == official["T"]
    assert all(r["ed"] < 0 and r["deep"] == (r["ed"] <= -0.025) for r in hits)
    assert all(r["saved"] in ("TSM", "TI_or_TCI") for r in hits)
    result = []
    bands = []
    for name, deep in (("深稳区", True), ("浅稳区", False), ("全部", None)):
        group = [r for r in hits if deep is None or r["deep"] == deep]
        count = len(group)
        semi = sum(r["saved"] == "TSM" for r in group)
        ins = count - semi
        force = sum(r["fmax"] <= 0.05 for r in group)
        moment = sum(r["moment"] < 0.1 for r in group)
        # 两项约束可同时满足，不能把通过各项的计数相加。
        result.append(
            [
                name,
                count,
                semi,
                ins,
                sum(r["TI_fill"] for r in group),
                force,
                moment,
                sum(r["I"] for r in group),
                sum(r["Qrob"] for r in group),
            ]
        )
        if deep is not None:
            bands.append(
                f'<div class="energy-row"><span>{name}</span>'
                f'<div class="stack"><i style="width:{semi / count:.5%}"></i>'
                f'<i style="width:{ins / count:.5%}"></i></div>'
                f"<strong>{ins / count:.1%}</strong></div>"
            )
    groups = Counter(r["sg"] for r in hits)
    return {
        "bands": "".join(bands),
        "depthTable": grid(
            r"能区 命中 TSM TI/TCI 填充相容 力收敛 低磁矩 $I$ 联合竞争$Q_{\mathrm{rob}}$",
            result,
            "depthTable",
        ),
        "semiCount": result[-1][2],
        "insCount": result[-1][3],
        "forceCount": result[-1][5],
        "forceRate": f"{result[-1][5] / len(hits):.1%}",
        "momentCount": result[-1][6],
        "momentRate": f"{result[-1][6] / len(hits):.1%}",
        "jointQRate": f"{result[-1][8] / len(hits):.1%}",
        "ownQRate": f"{official['Qrob'] / len(hits):.1%}",
        "ownQ": official["Qrob"],
        "spaceCount": len(groups),
        "topGroups": "、".join(
            f'<span class="space-group">{space_group(number)} {n} 个</span>'
            for number, n in groups.most_common(3)
        ),
    }


def comparisons(data):
    """Derive effect sizes and all three waves from the public arm tables."""
    open_arm, rule, single, loop = nollm_report.NAMES
    pair = nollm_report.contrast
    primary = pair(data, "all", rule, loop)
    robust = pair(data, "all", rule, loop, "Qrob")
    outcome = nollm_report.outcome
    dispatch = {}
    for folder, field in ((nollm_report.RUN, "formal"), (FINAL, "F")):
        for r in table("waves", folder):
            key = r["pool"], r["arm"], r["wave"]
            assert key not in dispatch
            dispatch[key] = r[field]
    rows = []
    for r in data["summary"]:
        pool, arm = r["pool"], r["arm"]
        if pool == "all":
            continue
        waves = [dispatch[pool, arm, w] for w in (1, 2, 3)]
        assert sum(waves) == r["F"] and sum(waves) + r["empty"] == r["budget"]
        rows.append([pool[-1], arm, *waves, r["F"], r["empty"]])
    assert len(dispatch) == len(rows) * 3
    return {
        "offp": probability_tex(primary["p"]),
        "openEffect": effect_tex(pair(data, "all", open_arm, loop)),
        "ruleEffect": effect_tex(primary),
        "ruleRobust": robust["control"],
        "robustEffect": effect_tex(robust),
        "actualEffect": effect_tex(primary, actual=True),
        "singleEffect": effect_tex(pair(data, "pool3", rule, single)),
        "loopEffect": effect_tex(pair(data, "pool3", single, loop)),
        "ruleSent": outcome(data, "pool3", rule)["F"],
        "waveSummary": grid(
            "池 策略 第一波 第二波 第三波 实派 空席", rows, "waveSummary"
        ),
    }


# ===========================================================
#             Representative Editing Trajectories
# ===========================================================
def shell_distances(cell, center, neighbor, n):
    """Read the nearest n distances around the first named site from a saved cell."""
    lattice, species, points = cell
    origin = points[species.index(center)]
    distances = []
    # 只统计六条已发表轨迹的几何距离，不调用弛豫器或性质预测器。
    for element, site in zip(species, points, strict=True):
        if element != neighbor:
            continue
        delta = [x - y - round(x - y) for x, y in zip(site, origin, strict=True)]
        for shift in product((-1, 0, 1), repeat=3):
            vector = [
                sum((delta[k] + shift[k]) * lattice[k][j] for k in range(3))
                for j in range(3)
            ]
            distances.append(hypot(*vector))
    nearest = sorted(distances)[:n]
    assert len(nearest) == n
    left, right = (f"{d:.3f}" for d in (nearest[0], nearest[-1]))
    interval = left if left == right else left + r"\text{–}" + right
    return rf"${interval}\,\text{{Å}}$"


def trajectories(cs):
    """Link the six illustrated mechanisms to their exact archived seat IDs."""
    by_id = {r["id"]: r for r in cs["rows"]}
    examples = [
        (
            "val_v5_react_p30075_2_f1",
            "扩胞与局部替位",
            "Si",
            "Te",
            6,
            r"沿 $F_1$ 的第三晶格方向扩胞，将第 12 号位换为 Ge。弛豫后 Si 周围六个 Te 的距离均为 @dist。",
        ),
        (
            "val_v5_react_p30075_3_f2",
            "旁支连续替位",
            "Sn",
            "Te",
            6,
            r"另一支 $F_5$ 来自同一 $F_1$。第三波在四个位点引入 Sn，首个 Sn 到六个邻近 Te 的距离为 @dist。",
        ),
        (
            "val_v5_react_p20008_1_f3",
            "同族元素替换",
            "Si",
            "Y",
            6,
            r"第二阶段将母体的 Ge 全部替换为 Si。六个近邻 Y 与中心原子的距离由 @before 缩至 @dist。",
        ),
        (
            "val_v4_tools_r00351_1_f1",
            "等价位点整体替换",
            "Rh",
            "B",
            4,
            r"首稿只替换部分等价位点，并触发磁性位点警示。修订改为将 Ni 全部替换为 Rh，四个近邻 B 的距离为 @dist。",
        ),
        (
            "val_v4_tools_r00201_3_f1",
            "配位环境调整",
            "Pd",
            "Se",
            4,
            r"首稿以 Te 替换 S，触发半径失配警示。修订改用 Se 并以 Au 替换 Ag。四个近邻的 Pd–Se 距离为 @dist。",
        ),
        (
            "val_v5_react_p30000_3_f1",
            "直接构造晶胞",
            "In",
            "Au",
            8,
            r"程序 $N$ 直接指定四方晶格和八个位点。首个 In 的八个近邻 Au 距离为 @dist，终态仅略低于参考凸包。",
        ),
    ]
    cards = []
    for key, title, center, neighbor, n, note in examples:
        row = by_id[key]
        assert row["T"]
        if "@before" in note:
            parent = cs["roots"][row["root"]]
            note = note.replace("@before", shell_distances(parent, "Ge", "Y", n))
        note = note.replace("@dist", shell_distances(row["final"], center, neighbor, n))
        formula = re.sub(r"(\d+)", r"<sub>\1</sub>", escape(row["final_formula"]))
        cards.append(
            f'<button type="button" data-id="{key}" aria-controls="inspector">'
            f'<span class="sample-head"><b>{formula}</b><small>{title}</small></span>'
            f"<span>{note}</span>"
            f'<span class="sample-id">{row["root"]} · {space_group(row["sg"])}</span></button>'
        )
    return "".join(cards)


# ===========================================================
#                       Blind Evaluation
# ===========================================================
def blind(d, cs):
    """Prepare post-seal validation and overlap summaries."""
    a = d["total"]
    original = next(r for r in d["audits"] if r["label"] == "v5 · 终轮")
    out = {
        "purged": sum(r["removed"] for r in d["purge"]),
        "groups": sum(r["removed_components"] for r in d["purge"]),
        "kept": sum(r["after"] for r in d["purge"]),
        "high": a["G_0.5_n"],
        "largest": a["G_0.5_largest"],
        "hroots": a["G_0.5_roots"],
        "tis": a["TI_fill"],
        "originalAuc": f"{original['auc']:.4f}",
    }
    out["audit"] = grid(
        "实验 验证行数 AUROC 配比 骨架正向 骨架反向 母体配比 母体骨架",
        [
            (
                x["label"],
                x["n"],
                f"{x['auc']:.4f}",
                *[
                    x["checks"][k]
                    for k in (
                        "final_ratio",
                        "final_anonymous_forward",
                        "final_anonymous_reverse",
                        "panel_parent_ratio",
                        "panel_parent_wide",
                    )
                ],
            )
            for x in d["audits"]
        ],
        "audit",
    )
    out["purge"] = grid(
        "分区 原始 剔除 余下",
        [(x["role"], x["before"], x["removed"], x["after"]) for x in d["purge"]],
        "purge",
    )
    ti = [
        x
        for x in cs["rows"]
        if x["stage"] == "终轮" and x["arm"] == "v5_react" and x["TI_fill"]
    ]
    assert len(ti) == a["TI_fill"]
    families = Counter(x["root"] for x in ti if x["G_eval"] >= 0.5)
    assert families.total() == out["high"] and len(families) == out["hroots"] == 2
    (out["toproot"], largest), (out["otherroot"], other) = families.most_common()
    assert largest == out["largest"] and other == 1
    out["bins"] = "".join(
        f'<div><span>[{lo:.1f}, {hi:.1f}{"]" if hi == 1 else ")"}</span><meter min="0" max="{len(ti)}" value="{n}"></meter><b>{n}</b></div>'
        for lo, hi in zip([0, 0.1, 0.2, 0.5], [0.1, 0.2, 0.5, 1], strict=True)
        for n in [sum(lo <= x["G_eval"] < hi or x["G_eval"] == hi == 1 for x in ti)]
    )
    out["examples"] = trajectories(cs)
    out["records"] = f"{len(cs['rows']):,}"
    return out


# ===========================================================
#                Report Assembly & Verification
# ===========================================================
def products():
    """Assemble all report products from the public inputs."""
    meta = read(ROOT / "data/baseline.json")
    cs = crystal_records()
    d = summary(meta["editor"])
    controls = nollm_report.source(meta["controls"])
    d["audits"].append(
        {
            "label": "v5 · 加入无 LLM 对照",
            "auc": controls["validation"]["auroc"],
            "n": controls["validation"]["n"],
            "checks": controls["checks"],
        }
    )
    parts = (
        cards(d)
        | {"coreTable": core_table(controls, d["resources"])}
        | earlier(d)
        | costs(d)
        | blind(d, cs)
        | physical_profile(cs, controls)
        | comparisons(controls)
        | nollm_report.cards(controls, grid)
    )
    yield "docs/EDITOR_V5_NOLLM.md", nollm_report.docs(controls)
    template = (ROOT / "scripts/report.html.in").read_text()
    markers = re.compile(r"@@(\w+)@@")
    unused = parts.keys() - set(markers.findall(template))
    if unused:
        raise ValueError(f"Unused report fields: {sorted(unused)}")
    html = markers.sub(lambda m: str(parts[m[1]]), template)
    if "@@" in html:
        raise ValueError("Unresolved report template marker")
    yield "report.html", math_markup(html)
    for name, js in (
        ("crystals", cs),
        (
            "editor",
            {
                k: d[k]
                for k in ("sim", "resources", "pools", "paired", "ledger", "audits")
            }
            | {"controls": controls},
        ),
    ):
        payload = json.dumps(
            js,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).replace("<", "\\u003c")
        yield "data/" + name + ".js", "window." + name.upper() + " = " + payload + ";\n"
    for name, svg in figures(d):
        yield "assets/" + name + ".svg", svg


def main():
    """Write all outputs or check tracked products and any local HTML report."""
    cli = argparse.ArgumentParser()
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument(
        "--html-only",
        action="store_true",
        help="Build only the ignored HTML before browser tests.",
    )
    args = cli.parse_args()
    if not __debug__:
        raise RuntimeError("Report validation requires assertions")
    for filename, text in products():
        if args.html_only and filename != "report.html":
            continue
        path = ROOT / filename
        if args.check:
            if filename == "report.html" and not path.exists():
                print("Rendered report.html in memory (local file absent)")
                continue
            if not path.exists() or path.read_bytes() != text.encode():
                raise ValueError("Stale output " + filename)
        elif not path.exists() or path.read_bytes() != text.encode():
            path.write_bytes(text.encode())
        print("Verified" if args.check else "Built", filename)


if __name__ == "__main__":
    main()
