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
from statistics import mean, median, pstdev

import nollm_report
from editor_data import ARMS, FINAL, ROOT, read, summary, table
from editor_figures import figures


# ===========================================================
#                        Report Labels
# ===========================================================
# 原始策略键仍用于统计与导出。只在生成报告的表头和单元格时改用读者可见的名称。
TABLE_LABELS = {
    **nollm_report.NAMES,
    **{f"pool{i}": f"第 {i} 组" for i in range(1, 6)},
    "五池": "5 组合计",
    "池": "母体组",
    "轨道": "策略",
    "波": "轮次",
    "派发": "正式评估",
    "空席": "空缺名额",
    "general": "通用",
    "ti_focused": "绝缘体类定向",
    "clean": "单轮编辑",
    "rewrite": "自审修订",
    "tools": "仪器辅助",
    "training": "训练集",
    "calibration": "校准集",
    "validation": "验证集",
    "v4 · 重分席": "v4 · 评估名额再分配",
}
EARLY_STRATEGIES = {
    "v31_clean": "v3.1 单轮编辑",
    "v4_clean": "v4 单轮编辑",
    "v4_tools": "v4 仪器辅助",
}
LABELS = {
    "deep_T": r"$T_{\mathrm{deep}}$",
    "T_fresh": r"$T_{\mathrm{fresh}}$",
    "TI_fill": r"$\mathrm{TI}_{\mathrm{fill}}$",
    "Qrob": r"$Q_{\mathrm{rob}}$",
}
# 由 pymatgen 2025.6.14 的 SpaceGroup.from_int_number(n).symbol 提取，
# 离线构建只需严格命中中最常见的三个空间群。
SPACE_GROUPS = {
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
            label = TABLE_LABELS.get(value, value)
            text = escape(str(label)).replace("\n", "<br>")
            if ident == "coreTable" and tag == "td" and column == 0:
                text = f"<span>{text}</span>"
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
    """Compare the three five-pool strategies at their common budget."""
    react = next(r for r in resources if r["arm"] == nollm_report.REACT)
    assert react["scope"] == "all" and data["usd"] == 0
    rows = []
    for arm in (nollm_report.OPEN, nollm_report.RULE, nollm_report.REACT):
        r = nollm_report.outcome(data, "all", arm)
        cost = react["usd"] if arm == nollm_report.REACT else data["usd"]
        # 空席只进入预算分母。模型费用按实际派发次数归一化。
        assert r["F"] + r["empty"] == r["budget"]
        rows.append(
            (
                arm,
                f"{r['F']:,} / {r['budget']:,}",
                r["E"],
                f"{r['T']}（{r['T'] / r['budget']:.1%}）",
                r["deep_T"],
                r["I"],
                r["TI_fill"],
                f"{1000 * cost / r['F']:.2f}",
            )
        )
    headers = (
        "策略",
        "正式评估 / 预算",
        "有效交付 $E$",
        "严格拓扑 $T$\n（预算产率）",
        "深稳 " + LABELS["deep_T"],
        "高置信 $I$",
        "填充相容 " + LABELS["TI_fill"],
        "模型费用\n（美元/千次评估）",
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
        singleDeep=pairs["deep_T"]["control"],
        loopDeep=pairs["deep_T"]["react"],
        singleI=pairs["I"]["control"],
        loopI=pairs["I"]["react"],
        poolSingle=t["control"],
        poolLoop=t["react"],
        singleRate=f"{t['control'] / t['control_F']:.1%}",
        loopRate=f"{t['react'] / t['react_F']:.1%}",
        freshCount=a["T_fresh"],
        highConfidence=a["I"],
        robustCount=a["Qrob"],
        newFrameworks=a["K"],
        deepCount=deep,
        shallowCount=shallow,
        deepRate=f"{deep / a['F']:.1%}",
        confidenceRate=f"{a['I'] / a['F']:.1%}",
        deepPct=f"{deep / a['T']:.1%}",
    )
    out["paired"] = grid(
        r"终点 单轮编辑 闭环编辑 $\Delta$(pp) 95%区间 双侧$p$ 胜/平/负",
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
        r"母体组 $F$ $E$ $T$ $T/F$ $T_{\mathrm{fresh}}$ $T_{\mathrm{deep}}$ $I$ $Q_{\mathrm{rob}}$ $\mathrm{TI}_{\mathrm{fill}}$ $K$",
        [
            (
                f"第 {r['scope'][-1]} 组",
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
        "能区 单轮·T 闭环·T ΔT 单轮·TSM 闭环·TSM ΔTSM ΔTI/TCI", energy, "energy"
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
        if k in {"R", "N"}:
            out["d" + k] = rows[-1][5]
        if k in {"F_i", "patch"}:
            out["d" + k] = y["T"] - x["T"]
        if k == "N":
            out["N"] = f"{z['T']}/{z['F']} = {z['T_rate']:.1%}"
    assert (out["dF_i"], out["dpatch"]) == (32, 39)
    source_labels = {
        "F_i": "历史子代 $F_i$",
        "R": "母体 R",
        "N": "新建 N",
        "draft": "首稿",
        "patch": "修订稿",
        "reserve": "备用稿",
    }
    rows = [(source_labels[r[0]], *r[1:]) for r in rows]
    out["source"] = grid(
        "来源 单轮·F 单轮·T 闭环·F 闭环·T 配对ΔT 5组合计·F 5组合计·T",
        rows,
        "sourceTable",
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
        "阶段 单轮·T/F 单轮产率 闭环·T/F 闭环产率 评估密度比",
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
                *[f"{i['pct']:.2f}%" for i in (x, y)],
                f"{y['pct'] / x['pct']:.1f}×",
            ]
        )
        out["repair" + ("MP" if key == "mp" else "Size")] = " 对 ".join(
            f"{i['fixed']}/{i['exposed']}" for i in (x, y)
        )
    out["repair"] = grid("首稿风险 自审修订 仪器辅助 比率", rows, "repair")
    out["holmTable"] = grid(
        "目标 对照 终点 配对母体数 各策略预算 差值(pp) 95%区间(pp) 原始$p$ Holm校正$p$",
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
        inc=f"{(b['T_rate'] - a['T_rate']) * 100:+.2f}",
        incT=b["T_unique"] - a["T_unique"],
    )
    assert [r["T"] for r in d["val"].values()] == [11, 17, 20]
    assert all(r["F"] == 96 for r in d["val"].values())
    assert [round(r["T_rate"] * 100, 2) for r in (a, b)] == [25.31, 30.56]
    out["evolution"] = grid(
        "策略 评估 严格命中率",
        [
            *[
                (EARLY_STRATEGIES[k], r["F"], f"{r['T_rate']:.2%}")
                for k, r in d["val"].items()
            ],
            ("v4 名额再分配", a["F"], f"{a['T_rate']:.2%} → {b['T_rate']:.2%}"),
            (
                "v5 闭环（5 组）",
                f"{d['total']['F']:,}",
                f"{d['total']['T_rate']:.1%}",
            ),
        ],
        "evolution",
    )
    out["v4table"] = grid(
        "策略 F E T T/F TSM I K 美元/千T",
        [
            (
                EARLY_STRATEGIES[k],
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
    assert len(ledger) == 13
    out = {
        "ledgerCount": len(ledger),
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
        "范围 策略 正式评估F API笔数 实付美元 美元/千F 美元/千去重T 缓存读 F/min",
        [
            (
                "第 3 组" if r["scope"] == "pool3" else "5 组合计",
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


# ===========================================================
#               Five-Pool Outcome Distributions
# ===========================================================
def overview(total, controls, seats):
    """Separate saved-cell classes, accepted structures and strict hits."""
    delivered = [s for s in seats if s["E"]]
    hits = [s for s in seats if s["T"]]
    official = nollm_report.outcome(controls, "all", nollm_report.REACT)
    assert len(seats) == total["F"] == official["budget"] == 1000
    assert all(
        s["seq"] == i % 200 and s["pool"] == f"pool{i // 200 + 1}"
        for i, s in enumerate(seats)
    )
    assert len(delivered) == total["E_unique"] == total["E"] == 980
    assert len(hits) == total["T_unique"] == total["T"] == 555
    assert (total["deep_T"], total["I"], total["TI_fill"]) == (234, 213, 103)
    assert (total["K"], official["Qrob"]) == (81, 70)
    classes = ("TI_or_TCI", "TSM", "trivial")
    counts = Counter(s["saved"] for s in seats)
    strict = Counter(s["saved"] for s in hits)
    assert [counts[k] for k in classes] == [156, 633, 211]
    assert [strict[k] for k in classes] == [104, 451, 0]
    assert sum(counts[k] for k in classes) == len(seats)
    assert strict[classes[0]] + strict["TSM"] == len(hits)
    output = {}
    for key, field in zip(classes, ("ti", "tsm", "trivial"), strict=True):
        output[field + "All"] = counts[key]
        output[field + "Share"] = f"{counts[key] / len(seats):.1%}"
        output[field + "Strict"] = strict[key]

    # final_formula 已按约化配比写入。不能按化学式合并同配比的不同结构。
    formulas = [len({s["final_formula"] for s in g}) for g in (seats, delivered, hits)]
    assert formulas == [997, 978, 555]
    both = sum(
        s["I"] and s["primitive"] == s["conventional"] == "TI_or_TCI" for s in hits
    )
    stable = sum(s["ed"] < 0 for s in delivered)
    assert (both, stable) == (28, 718)
    # 能量分布以全部正式派发为总体，区间相互包含，先判定再舍入。
    energy = [1000 * s["ed"] for s in seats]
    cuts = [
        sum(x <= -25 for x in energy),
        sum(x < 0 for x in energy),
        sum(x < 30 for x in energy),
    ]
    assert cuts == [330, 734, 1000]
    stats = [f"{fn(energy):.2f}" for fn in (mean, median, pstdev, min, max)]
    assert stats == ["-22.50", "-12.76", "36.40", "-430.51", "21.67"]
    return output | {
        "delivered": len(delivered),
        "formulas": formulas[0],
        "deliveredFormulas": formulas[1],
        "strictFormulas": formulas[2],
        "bothTI": both,
        "stableE": stable,
        "allDeep": cuts[0],
        "allStable": cuts[1],
        "under30": f"{cuts[2]:,}",
        "meanEd": stats[0],
        "medianEd": stats[1],
        "sdEd": stats[2],
        "minEd": stats[3],
        "maxEd": "+" + stats[4],
    }


def hit_positions(controls, seats):
    """Store one-based hit positions so the browser can draw exact step curves."""
    rows = table("seats", nollm_report.RUN)
    react, rule, opened = nollm_report.REACT, nollm_report.RULE, nollm_report.OPEN
    assert [s["id"] for s in rows if s["arm"] == react] == [s["id"] for s in seats]
    curves = {}
    for arm, totals in (
        (react, (555, 234, 213)),
        (rule, (264, 138, 117)),
        (opened, (183, 107, 96)),
    ):
        series = {k: [] for k in ("T", "deep_T", "I")}
        for pool in range(1, 6):
            name = f"pool{pool}"
            part = [s for s in rows if s["arm"] == arm and s["pool"] == name]
            outcome = nollm_report.outcome(controls, name, arm)
            # 保留表内正式派发顺序。rank 仅在母体内编号，空席留在池尾。
            assert outcome["budget"] == 200 and len(part) == outcome["F"]
            assert len(part) == (
                [200, 200, 194, 192, 191][pool - 1] if arm == rule else 200
            )
            offset = 200 * (pool - 1)
            for key, positions in series.items():
                hits = [offset + i for i, s in enumerate(part, 1) if s[key]]
                assert len(hits) == outcome[key]
                positions.extend(hits)
        assert tuple(map(len, series.values())) == totals
        curves[arm] = series
    return curves


# ===========================================================
#            Physical Characteristics & Comparisons
# ===========================================================
def distribution(labels, counts, total):
    """Render counts and shares on one common, zero-based scale."""
    assert all(0 <= n <= total for n in counts)
    return "".join(
        f'<div class="measure"><span>{label}</span>'
        f'<div aria-hidden="true"><i style="width:{n / total:.5%}"></i></div>'
        f"<b>{n:,}</b><small>{n / total:.1%}</small></div>"
        for label, n in zip(labels, counts, strict=True)
    )


def composition(cells):
    """Count distinct species per cell and order tied frequencies alphabetically."""
    species = [set(r["final"][1]) for r in cells]
    sizes = Counter(map(len, species))
    counts = Counter(el for elements in species for el in elements)
    assert sizes == {4: 514, 3: 324, 5: 159, 2: 3}
    assert len(counts) == 61 and counts.total() == sum(map(len, species))
    assert (counts["Sn"], counts["O"], counts["In"]) == (165, 97, 140)
    buttons = []
    for el, n in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])):
        assert re.fullmatch(r"[A-Z][a-z]?", el)
        band = sum(n >= floor for floor in (1, 10, 25, 50, 100, 150))
        buttons.append(
            f'<button data-element="{el}" data-band="{band}" aria-label="含 {el} 的结构 · {n} 个">'
            f"<strong>{el}</strong><span>{n}</span></button>"
        )
    return {
        "elements": "".join(buttons),
        "elementCount": len(counts),
        "components": "、".join(
            f"{'二三四五'[size - 2]}元 {n}" for size, n in sizes.most_common()
        ),
    }


def volume_profile(cells):
    """Compute the absolute scalar triple product per site before binning."""
    values = []
    for row in cells:
        lattice, elements, sites = row["final"]
        (a, b, c), (d, e, f), (g, h, i) = lattice
        assert len(elements) == len(sites) > 0
        # 同一晶胞的晶格行列式与位点数配对，不把约化化学式当作晶胞。
        volume = abs(a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g))
        values.append(volume / len(elements))
    edges = (5, 10, 15, 20, 25, 30, 50)
    labels, counts = [], []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        labels.append(f"{lo} 至 {hi}")
        counts.append(sum(lo <= x < hi or x == hi == 50 for x in values))
    assert counts == [5, 111, 247, 287, 142, 208] and sum(counts) == len(cells)
    # 样本数为偶数，取排序后中间两项的均值，再保留两位小数。
    stats = [f"{fn(values):.2f}" for fn in (min, median, max)]
    assert stats == ["9.47", "22.26", "40.34"]
    return {
        "volumeBars": distribution(labels, counts, len(cells)),
        "volumeRange": f"{stats[0]}–{stats[2]}",
        "medianVolume": stats[1],
    }


def cell_agreement(cells):
    """Cross-tabulate primitive and conventional predictions without pooling classes."""
    classes = ("TI_or_TCI", "TSM", "trivial")
    labels = ("TI/TCI", "TSM", "Trivial")
    pairs = Counter((r["primitive"], r["conventional"]) for r in cells)
    matrix = [[pairs[p, c] for c in classes] for p in classes]
    diagonal = [matrix[i][i] for i in range(len(classes))]
    assert sum(map(sum, matrix)) == len(cells) == 1000
    assert diagonal == [145, 571, 192]
    # 表示敏感性取三分类交叉表的非对角项，与非平庸概率阈值分开统计。
    changed = len(cells) - sum(diagonal)
    assert changed == 92
    differences = sum(r["saved"] != r["primitive"] for r in cells)
    assert differences == 1
    return {
        "cellMatrix": grid(
            ["原胞", *labels],
            [[label, *row] for label, row in zip(labels, matrix, strict=True)],
            "cellMatrix",
        ),
        "agreement": sum(diagonal),
        "agreementRate": f"{sum(diagonal) / len(cells):.1%}",
        "changedCells": changed,
        "changedRate": f"{changed / len(cells):.1%}",
        "savedDiff": differences,
    }


def physical_profile(records, controls):
    """Reconcile the physical distributions with both sealed competition scopes."""
    cells = [
        r
        for r in records["rows"]
        if r["stage"] == "终轮" and r["arm"] == nollm_report.REACT
    ]
    hits = [r for r in cells if r["T"]]
    official = nollm_report.outcome(controls, "all", nollm_report.REACT)
    assert len(cells) == official["F"] == 1000 and len(hits) == official["T"] == 555
    assert all(r["ed"] < 0 and r["deep"] == (r["ed"] <= -0.025) for r in hits)
    assert all(r["saved"] in ("TSM", "TI_or_TCI") for r in hits)
    result = []
    for name, deep in (("深稳区", True), ("浅稳区", False), ("全部", None)):
        group = [r for r in hits if deep is None or r["deep"] == deep]
        result.append(
            [
                name,
                len(group),
                sum(r["saved"] == "TSM" for r in group),
                sum(r["saved"] == "TI_or_TCI" for r in group),
                sum(r["TI_fill"] for r in group),
                sum(r["fmax"] <= 0.05 for r in group),
                sum(r["moment"] < 0.1 for r in group),
                sum(r["I"] for r in group),
                sum(r["Qrob"] for r in group),
            ]
        )
    assert result[-1][2:] == [451, 104, 103, 552, 540, 213, 69]
    groups = Counter(r["sg"] for r in hits)
    all_groups = {r["sg"] for r in cells}
    assert (len(groups), len(all_groups), sum(r["K"] for r in hits)) == (66, 83, 81)
    assert groups.most_common(3) == [(187, 48), (164, 45), (166, 43)]
    # 低磁矩与深稳分别从严格命中中筛选，不能把二者当作依次嵌套的集合。
    counts = [
        len(cells),
        sum(r["E"] for r in cells),
        sum(r["E"] and r["ed"] < 0 for r in cells),
        len(hits),
        result[-1][6],
        result[0][1],
        result[-1][7],
        official["Qrob"],
    ]
    assert counts == [1000, 980, 718, 555, 540, 234, 213, 70]
    labels = [
        "正式评估 $F$",
        "有效交付 $E$",
        r"交付中 $E_{\mathrm d}<0$",
        "严格拓扑 $T$",
        r"低磁矩 $T_{\mathrm{low}\text{-}\mu}$",
        r"深稳 $T_{\mathrm{deep}}$",
        "高置信 $I$",
        r"竞争稳健 $Q_{\mathrm{rob}}$",
    ]
    return (
        composition(cells)
        | volume_profile(cells)
        | cell_agreement(cells)
        | {
            "funnel": distribution(labels, counts, len(cells)),
            "depthTable": grid(
                r"能区 命中 TSM TI/TCI 填充相容 力收敛 低磁矩 $I$ 联合竞争$Q_{\mathrm{rob}}$",
                result,
                "depthTable",
            ),
            "deepTI": f"{result[0][3] / result[0][1]:.1%}",
            "shallowTI": f"{result[1][3] / result[1][1]:.1%}",
            "semiCount": result[-1][2],
            "insCount": result[-1][3],
            "forceCount": result[-1][5],
            "forceRate": f"{result[-1][5] / len(hits):.1%}",
            "momentCount": result[-1][6],
            "momentRate": f"{result[-1][6] / len(hits):.1%}",
            "ownQ": official["Qrob"],
            "spaceCount": len(groups),
            "allSpaceCount": len(all_groups),
            "topGroups": "、".join(
                f'<span class="space-group">{space_group(number)} {n} 个</span>'
                for number, n in groups.most_common(3)
            ),
        }
    )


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
        rows.append([pool, arm, *waves, r["F"], r["empty"]])
    assert len(dispatch) == len(rows) * 3
    baseline = pair(data, "all", open_arm, loop)
    single_gain = pair(data, "pool3", rule, single)
    loop_gain = pair(data, "pool3", single, loop)
    reference = outcome(data, "all", rule)
    pool_rows = [outcome(data, "pool3", arm) for arm in nollm_report.NAMES]
    assert [r["T"] for r in pool_rows] == [34, 58, 101, 136]
    assert [r["budget"] for r in pool_rows] == [200] * 4
    assert (baseline["control"], primary["control"], reference["K"]) == (183, 264, 3)
    assert (robust["control"], robust["react"]) == (61, 70)
    return {
        "poolOverview": grid(
            r"策略 评估 $T$ 产率 深稳 $I$ 填充 $K$",
            [
                [
                    nollm_report.NAMES[r["arm"]],
                    r["F"],
                    r["T"],
                    f"{r['T'] / r['budget']:.1%}",
                    r["deep_T"],
                    r["I"],
                    r["TI_fill"],
                    r["K"],
                ]
                for r in pool_rows
            ],
            "poolOverview",
        ),
        "openCount": baseline["control"],
        "openGain": f"{baseline['delta_pp']:+.2f}",
        "openP": probability_tex(baseline["p"]),
        "ruleCount": primary["control"],
        "extraHits": primary["react"] - primary["control"],
        "ruleK": reference["K"],
        "singleGain": f"{single_gain['delta_pp']:+.2f}",
        "singleP": probability_tex(single_gain["p"]),
        "loopGain": f"{loop_gain['delta_pp']:+.2f}",
        "loopP": probability_tex(loop_gain["p"]),
        "offp": probability_tex(primary["p"]),
        "ruleEffect": effect_tex(primary),
        "ruleRobust": robust["control"],
        "robustEffect": effect_tex(robust),
        "actualEffect": effect_tex(primary, actual=True),
        "loopEffect": effect_tex(loop_gain),
        "ruleSent": outcome(data, "pool3", rule)["F"],
        "waveSummary": grid(
            "母体组 策略 第一轮 第二轮 第三轮 正式评估 空缺名额", rows, "waveSummary"
        ),
    }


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
    assert families == {"p30075": 10, "p30238": 1}
    assert len(d["audits"]) == 5
    assert all(
        len(audit["checks"]) == 5 and not any(audit["checks"].values())
        for audit in d["audits"]
    )
    assert d["audits"][-1]["n"] == 257 and round(d["audits"][-1]["auc"], 4) == 0.9518
    # 直方图采用原终轮模型，与检视器一致。联合盲评仅用于跨轨比较。
    edges = (0, 0.1, 0.2, 0.5, 1)
    labels, counts = [], []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        labels.append(f"[{lo:.1f}, {hi:.1f}{']' if hi == 1 else ')'}")
        counts.append(sum(lo <= x["G_eval"] < hi or x["G_eval"] == hi == 1 for x in ti))
    assert counts == [82, 4, 6, 11] and sum(counts) == len(ti)
    out["bins"] = distribution(labels, counts, len(ti))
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
    seats = [s for s in table("seats") if s["arm"] == nollm_report.REACT]
    parts = (
        overview(d["total"], controls, seats)
        | cards(d)
        | {"coreTable": core_table(controls, d["resources"])}
        | earlier(d)
        | costs(d)
        | blind(d, cs)
        | physical_profile(cs, controls)
        | comparisons(controls)
        | nollm_report.cards(controls, grid)
    )
    # 附录沿用原来的标签。下拉菜单的文字只在报告端转换，选项值保持不变。
    parts["offoptions"] = parts["offoptions"].replace(
        nollm_report.LABELS["Qrob"], "单策略竞争稳健候选"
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
            | {"controls": controls, "hits": hit_positions(controls, seats)},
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
        help="Build only the HTML before browser tests.",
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
