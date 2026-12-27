"""Public summaries only. Tie every control comparison back to the post-seal tables."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from collections import Counter
from itertools import groupby

from editor_data import EXP, table


# ===========================================================
#                    Control Labels & Paths
# ===========================================================
RUN = EXP / "editor_v5_nollm_1000f"
OPEN, RULE, BASE, REACT = "no_llm_open", "no_llm_rule", "v4_clean", "v5_react"
NAMES = {OPEN: "开放启发式", RULE: "化学替位", BASE: "单轮编辑", REACT: "闭环编辑"}
LABELS = {
    "T": "严格命中 T",
    "deep_T": "深稳 T",
    "I": "高置信候选 I",
    "Qrob": "单轨竞争稳健候选",
    "TI_fill": "填充相容候选",
    "K": "新骨架代表 K",
    "E": "有效交付 E",
    "T_fresh": "历史几何新颖候选",
    "G20": "带隙评分阈值 0.20",
    "G50": "带隙评分阈值 0.50",
}


# ===========================================================
#                    Public Outcome Tables
# ===========================================================
def source(meta):
    """Load public control summaries and reconcile their denominators."""
    data = dict(meta)
    for file, field in (
        ("paired", "pairs"),
        ("dispersion", "rates"),
        ("summary", "summary"),
    ):
        data[field] = [
            {k: v for k, v in r.items() if v is not None} for r in table(file, RUN)
        ]
    assert data["requests"] == data["usd"] == 0 and not any(data["checks"].values())
    assert len(data["checks"]) == 5 and all(
        s["active"] == [0, 0] for s in data["sessions"]
    )
    assert data["empty"] == sum(r["empty"] for r in data["costs"])
    original = {r["id"]: r for r in table("seats")}
    counts = {}
    invalid = []
    for row in table("seats", RUN):
        if row["arm"] in (BASE, REACT):
            old = original.pop(row["id"])
            # The joint fit changes G_eval and the competition set for Qrob.
            for key in (
                "pool",
                "arm",
                "root",
                "T",
                "T_fresh",
                "E",
                "I",
                "K",
                "TI_fill",
                "ed",
            ):
                assert old[key] == row[key]
        if not row["valid"]:
            invalid.append(row["id"])
            assert not row["T"] and not row["E"]
        assert row["deep_T"] == (row["T"] and row["ed"] <= -0.025)
        for k, threshold in (("G20", 0.2), ("G50", 0.5)):
            assert row[k] == (row["TI_fill"] and row["G_eval"] >= threshold)
        flags = {k: row[k] for k in (*LABELS, "Qrob_pooled")}
        flags["F"] = 1
        for pool in [row["pool"]] if row["arm"] == BASE else [row["pool"], "all"]:
            counts.setdefault((pool, row["arm"]), Counter()).update(flags)
    assert not original and invalid == ["val_no_llm_open_p30235_3_f2"]
    assert len(counts) == len(data["summary"]) == 19
    for r in data["summary"]:
        assert r["F"] + r["empty"] == r["budget"]
        assert dict(counts[r["pool"], r["arm"]]) == {
            k: v for k, v in r.items() if k not in ("pool", "arm", "budget", "empty")
        }
    for p in data["pairs"]:
        assert p["roots"] == p["wins"] + p["losses"] + p["ties"]
        for col, key in (("left", "control"), ("right", "react")):
            assert p[key] == counts[p["scope"], p[col]][p["field"]]
    assert len(data["pairs"]) == 21 * len(LABELS)
    return data


def outcome(data, pool, arm):
    """Find a single pool and arm summary."""
    return next(x for x in data["summary"] if (x["pool"], x["arm"]) == (pool, arm))


def contrast(data, scope, left, right, field="T"):
    """Look up a paired effect in its published comparison direction."""
    return next(
        p
        for p in data["pairs"]
        if (p["scope"], p["left"], p["right"], p["field"])
        == (scope, left, right, field)
    )


# ===========================================================
#                      Effect Formatting
# ===========================================================
def signed(value):
    """Format a signed difference."""
    return f"{value:+.2f}"


def probability(value):
    """Format a probability for display."""
    return f"{value:.3g}" if 0 < value < 1e-5 else f"{value:.6f}"


def effect(r):
    """Render the paired effect and its interval."""
    return f"{signed(r['delta_pp'])} pp，95% CI [{signed(r['lo'])}, {signed(r['hi'])}]，双侧 p = {probability(r['p'])}"


# ===========================================================
#                     Diagnostics & Costs
# ===========================================================
def guardrails(data):
    """Collect the guardrail endpoints for the matched comparisons."""
    base, react = [outcome(data, "all", a) for a in (RULE, REACT)]
    checks = [contrast(data, "all", RULE, REACT, k) for k in ("Qrob", "G20", "G50")]
    assert all(x["lo"] <= 0 <= x["hi"] for x in checks)
    return (
        f"按每千个预算席计算，闭环比化学替位多得到 {react['T'] - base['T']} 个 T，其中深稳 T 净增 "
        f"{react['deep_T'] - base['deep_T']} 个。新骨架代表 K 从 {base['K']} 增至 {react['K']}，"
        f"单轨独立竞争下的 Qrob 从 {base['Qrob']} 增至 {react['Qrob']}。Qrob 和两档 G_eval 达标率按母体配对的差值区间均含零。"
    )


def signal(data, scope, arm):
    """Look up the diagnostic signal for an arm and scope."""
    r = outcome(data, scope, arm)
    return f"{r['T']}/{r['budget']}（{r['T'] / r['budget']:.1%}，派发 {r['F']}）"


def cost_table(data):
    """Format the per-arm cost comparisons."""
    for r in data["costs"]:
        yield (
            r["arm"],
            r["batches"],
            r["origins"].get("broad_substitution", 0),
            r["static"],
            r["static_archived"],
            r["static_internal"],
            r["static_new"],
            r["formal"],
            r["formal_archived"],
            r["formal_internal"],
            r["formal_new"],
            f"{r['seconds']:.1f}",
        )


def adjusted(data):
    """Summarize the dispatched-seat sensitivity analysis."""
    for w in data["adjusted"]:
        yield [
            w["pool"],
            w["arm"],
            w["wave"],
            w["initial"],
            w["extra_batches"],
            w["extra_static"],
            w["extra_formal"],
            w["formal"],
            w["empty"],
        ]


# ===========================================================
#                  Comparisons & Report Cards
# ===========================================================
def ladder(data, scope):
    """Build the comparison ladder for the chosen scope."""
    items = []
    for arm, label in NAMES.items():
        if arm == BASE and scope == "all":
            continue
        r = outcome(data, scope, arm)
        f = r["T"] / r["budget"]
        items.append(
            f'<div class="rung {arm}"><span>{label}</span><div><i style="width:{f:.5%}"></i></div>'
            f"<strong>{f:.1%}</strong><small>{r['T']}/{r['budget']}</small></div>"
        )
    return "".join(items)


def cards(data, grid):
    """Render control results as report cards and tables."""
    approved = data["purge"]
    val = data["validation"]
    per = contrast(data, "all", RULE, REACT)
    rule = outcome(data, "all", RULE)
    open_arm = outcome(data, "all", OPEN)

    def table_rows():
        """Yield the table rows in report order."""
        for r in data["summary"]:
            yield [
                "五池" if r["pool"] == "all" else r["pool"][-1],
                r["arm"],
                r["budget"],
                r["F"],
                r["empty"],
                r["T"],
                f"{r['T'] / r['budget']:.1%}",
                f"{r['T'] / r['F']:.1%}",
                *[
                    r[k]
                    for k in (
                        "deep_T",
                        "I",
                        "TI_fill",
                        "K",
                        "E",
                        "T_fresh",
                        "Qrob",
                        "G20",
                        "G50",
                    )
                ],
            ]

    return {
        "off3": ladder(data, "pool3"),
        "offrule": f"{rule['T'] / rule['budget']:.1%}",
        "offreal": f"{rule['T'] / rule['F']:.1%}",
        "offf": rule["F"],
        "offopen": f"{open_arm['T'] / open_arm['budget']:.1%}",
        "offgain": f"{per['delta_pp']:.2f}",
        "panelSize": per["roots"],
        "offci": f"[{per['lo']:+.2f}, {per['hi']:+.2f}]",
        "offpoolp": f"{per['pool_p']:.4f}",
        "offempty": data["empty"],
        "offextra": sum(x["extra_static"] for x in data["costs"]),
        "offactual": 2000 - data["empty"],
        "offwaves": grid(
            "池 策略 波 初选 补批 追加静态 补批入选 派发 空席",
            adjusted(data),
            "offwaves",
        ),
        "off5": ladder(data, "all"),
        "offoptions": "".join(
            f'<option value="{k}">{v}</option>' for k, v in LABELS.items()
        ),
        "offtable": grid(
            r"池 策略 预算 派发 空席 $T$ $T/B$ $T/F$ $T_{\mathrm{deep}}$ $I$ $\mathrm{TI}_{\mathrm{fill}}$ $K$ $E$ $T_{\mathrm{fresh}}$ $Q_{\mathrm{rob}}$ G20 G50",
            table_rows(),
            "offsummary",
        ),
        "offpurge": f"{approved['removed_components']} 组、{approved['removed_rows']:,} 行",
        "offretained": f"{approved['retained']:,}",
        "offvalid": f"{approved['final_valid']:,}",
        "offauc": f"{val['auroc']:.4f}",
        "offtest": val["n"],
        "offcu": f"{data['cu']:.2f}" if data["cu"] is not None else "未能单独估计",
        "offtime": f"{data['host_seconds'] / 60:.1f}",
        "offcost": grid(
            "轨道 批次 补位 静态 历史复用 同轮复用 新计算 F 历史复用 同轮复用 新计算 秒",
            cost_table(data),
            "offbill",
        ),
    }


# ===========================================================
#               Markdown Tables & Documentation
# ===========================================================
def mdtable(labels, rows):
    """Format a Markdown table with a header row."""

    def line(values):
        """Render one Markdown row."""
        return "| " + " | ".join(map(str, values)) + " |"

    return "\n".join(
        [line(labels), line(["---"] * len(labels)), *[line(r) for r in rows]]
    )


def docs(d):
    """Build the standalone control comparison document."""
    p = d["purge"]
    v = d["validation"]
    arm3 = contrast(d, "pool3", RULE, BASE)
    arm5 = contrast(d, "all", RULE, REACT)
    step = contrast(d, "pool3", BASE, REACT)
    cu = f"{d['cu']:.5f} CU" if d["cu"] is not None else "费率增量无法核定"
    text = [
        "# CrystalEditor · 关闭 LLM 后的同面板对照",
        (
            f"在五个池、240 个母体的等预算对照中，开放启发式的严格命中为 **{signal(d, 'all', OPEN)}**，"
            f"化学替位为 **{signal(d, 'all', RULE)}**，闭环编辑为 **{signal(d, 'all', REACT)}**。"
            f"从化学替位到闭环编辑，差值 {effect(arm5)}。五池中有 {arm5['pools_won']} 池差值为正。"
        ),
        (
            f"只有池 3 有四轨实测。化学替位到单轮编辑为 {effect(arm3)}。"
            f"单轮编辑到闭环编辑为 {effect(step)}。这两个差值不能外推至另外四池。"
        ),
        (
            f"若固定各轨实际派发数，化学替位到闭环的产率差为 {signed(arm5['actual_delta_pp'])} pp，"
            f"按母体配对的 95% CI [{signed(arm5['actual_lo'])}, {signed(arm5['actual_hi'])}]。"
            f"同预算比较的整池双侧 p = {arm5['pool_p']:.4f}。五个重复池尚不足以在 5% 水平确认整池差异。"
        ),
        guardrails(d),
        "## 设计与归因",
        (
            "使用原终轮完整匿名面板，五池各 48 个母体，A、B、C 分别为 22、3、23 个母体。每臂每池三波预算 96、52、52 席。"
            "每条轨道重建独立配额与历史。直接调用 v4_select 的 schedule、prepare、allocate，初始活跃母体数依次为 48、26、26。"
            "容量不足则按原顺序每次增加两个母体。探索优先分配 10、5、5 席，其余按主序与探索补足。每个母体每波最多 4 席，骨架预扣上限 5。"
            "负能、有效、质量合格且保存胞非平庸的强子代在占用 4 席时可解锁。同一母体不得重复派发相同的原始几何。"
        ),
        (
            "开放轨调用 rules.broad，在 62 元素域内优先相似整轨替换和双轨价态补偿，并尝试扩胞删位、平移、加位和空位。"
            "沿用原规则的 B 层重构开关。化学轨对 rules.rule_catalog 的整轨、双轨、单点替换应用 rules.score。"
            "排序分数取相对共价半径差、0.12 倍电负性差、−0.00095 倍原子序数增量和异族惩罚 0.045 的均值，"
            "再加每个额外轨道 0.018、单点 0.06 的惩罚。目录耗尽时仅从同一母体按相似度扩展整轨替位，另列数量。"
        ),
        (
            "两轨都用 edits.build 从头执行程序。W2、W3 优先选同一母体历波有效、保存胞非平庸且分解能最低的弛豫子代，平局按派发顺序，再试 R。"
            "排除与母体相同、已试过、批内重复或已在 MP all_entries 中出现的约化配比。每批最多测 10 次静态，无复审、无 LLM 备用稿、无新建 N。"
            "搜索时屏蔽模型凭据、历史标签、参考库和盲评文件。历史实验共用同一母体面板，按计算种类、完整晶格、元素顺序和分数坐标精确匹配并复用物理回执。"
        ),
        (
            "无 LLM 轨反映母体、分席器和具体启发式的联合作用。两条基线的差别可显示对提案规则的敏感性。"
            "单轮与闭环还改变了静态复审、支系可见性和新建晶胞权限。各轨共用正式评估预算 B 与分席规则，不能单独识别语言模型权重、控制器或母体的因果贡献。"
            "所有命中均按 CHGNet 和 XBERT 的代理预测及封存后的盲评规则计数。"
        ),
        "## 容量不足与盲态修订",
        (
            "池 3 化学替位已派发 148 席后，第三波用完 48 个母体、480 个静态候选仍只能分出 42 席。"
            "原控制器的探索和主序分别分出 11 与 31 席。此时已有 21 个满额宽骨架，另有 121 个静态候选同时不满足主序和探索准入。"
            "首台定向关停后，核对 33 个物理请求包，在未揭盲时登记修订方案并获准单机续跑。"
        ),
        (
            "两轨统一在全部母体耗尽仍不足时，按原配额试排。仅对未达 4 席且首选子代或母体仍有骨架余量的母体追加一次排序纯替位，"
            "每批至多 10 个，更早波次和同波首批已试配比都排除。两批合并按同一母体同波重新分席，保留 52 席波的 5 席优先探索目标。"
            "补批入选数可能包括替换原有入选的方案，不能等同于净增席数。"
            f"两个无模型对照共计追加 {sum(r['extra_static'] for r in d['costs'])} 次静态测量，正式派发 {2000 - d['empty']:,} 席，空缺 {d['empty']} 席。"
            "预算产率 T/B 的分母计入空席，实际派发产率以正式派发数 F 为分母，包含评估失败的席位。两次会话的时间、消耗均计入总数。"
        ),
        mdtable(
            [
                "池",
                "策略",
                "波",
                "初选",
                "补批",
                "追加静态",
                "补批入选",
                "派发",
                "空席",
            ],
            adjusted(d),
        ),
        (
            "开放轨池 5 第三波的 `val_no_llm_open_p30235_3_f2` 因资源保护返回无效终态。"
            "这次派发计入分母，计零命中。没有用其他结构顶替，无法从该回执判断材料是否稳定。"
        ),
        "## 逐池及合计",
        (
            "各列为席数。深稳 T 要求分解能 ≤ −25 meV/atom。K 按池内每臂派发顺序取新骨架代表。"
            "本对照的 Qrob 采用池内单轨独立竞争口径（Qown），原终轮表按同池联合竞争统计。"
            "G20、G50 限 TI_fill，分别要求重拟合的 G_eval ≥ 0.2、0.5。旧版 v4_clean 只有池 3，五池总数不插补。"
        ),
        mdtable(
            ["池", "轨道", "预算", "派发 F", "空席", "T/预算", "T/F", *LABELS],
            (
                [
                    r["pool"],
                    r["arm"],
                    r["budget"],
                    r["F"],
                    r["empty"],
                    f"{r['T'] / r['budget']:.1%}",
                    f"{r['T'] / r['F']:.1%}",
                    *[r[k] for k in LABELS],
                ]
                for r in d["summary"]
            ),
        ),
        "## 五池间变异",
        "每池同为 200 席预算。按池等权求百分比均值与样本标准差，单位为百分点。末两列改按派发 F 计算。",
        mdtable(
            ["轨道", "终点", "均值", "SD", "最低", "最高", "派发均值", "派发 SD"],
            (
                [
                    r["arm"],
                    r["metric"],
                    *[
                        f"{r[k]:.2f}"
                        for k in (
                            "mean",
                            "sd",
                            "min",
                            "max",
                            "actual_mean",
                            "actual_sd",
                        )
                    ],
                ]
                for r in d["rates"]
            ),
        ),
        "## 定向配对差值",
        (
            f"差值取右轨减左轨。配对统计计入未获席母体，分母始终为原预算，空席贡献零命中。按池与 A/B/C 层内有放回重采样 {d['resamples']:,} 次，种子 {d['seed']}。"
            "派发口径作为敏感性分析。每个母体的贡献除以本轨固定的派发总数，再按相同层次重采样和翻转符号。派发数量依赖提案器，不能视为随机缺失。"
            "区间是按母体配对的百分位 95% CI，p 是对各母体贡献差的双侧精确符号翻转。另按五个完整池进行双侧精确翻转，最小非零双侧 p 为 0.0625。"
            "同波分席使母体间存在竞争，差值符号的可交换性有限。预算产率 T/B 以外的比较作为探索性分析，未做多重检验校正。"
        ),
    ]
    for scope, group in groupby(d["pairs"], key=lambda r: r["scope"]):
        text.extend(
            [
                "### " + ("全部 240 个母体" if scope == "all" else scope),
                mdtable(
                    [
                        "左轨",
                        "右轨",
                        "终点",
                        "左",
                        "右",
                        "派发 Δ pp",
                        "派发 95% CI",
                        "派发母体 p",
                        "预算 Δ pp",
                        "95% CI",
                        "母体 p",
                        "胜/平/负",
                        "池 p",
                    ],
                    (
                        [
                            r["left"],
                            r["right"],
                            r["field"],
                            r["control"],
                            r["react"],
                            signed(r["actual_delta_pp"]),
                            f"[{signed(r['actual_lo'])}, {signed(r['actual_hi'])}]",
                            probability(r["actual_p"]),
                            signed(r["delta_pp"]),
                            f"[{signed(r['lo'])}, {signed(r['hi'])}]",
                            probability(r["p"]),
                            f"{r['wins']}/{r['ties']}/{r['losses']}",
                            probability(r["pool_p"]) if "pool_p" in r else "—",
                        ]
                        for r in group
                    ),
                ),
            ]
        )
    text.extend(
        [
            "## 联合盲评与历史新颖性",
            (
                f"封存后对 {p['panel']} 个母体及新旧 {p['final_valid']:,} 个有效终态按配比与双向宽骨架取去污染并集。"
                f"从原可用记录中移除 {p['removed_components']} 个连通组的 {p['removed_rows']} 行，保留 {p['retained']:,} 行，"
                f"验证集 {v['n']} 行，校准 AUROC {v['auroc']:.4f}。终态配比、两个方向匿名结构、母体配比及母体宽族五项交集均为零。"
            ),
            (
                "旧轨复用原封存的几何和物理分片，单次联合重拟合 G_eval。四轨 T_fresh 共用原终轮之前的 92,686 条历史曝光，不让对照互相污染。"
                "按约简配比筛选，再双向检查保留物种的几何。仅有配比的历史记录不足以证明几何重复。原 1,200 席的非 G 终点和历史新颖性逐席对照原账本。"
            ),
            "## 资源与复核",
            mdtable(
                ["会话", "机型", "进程", "分钟", "估计 CU", "两次 Active"],
                (
                    [
                        i,
                        s["runtime"],
                        s["workers"],
                        f"{s['seconds'] / 60:.1f}",
                        f"{s['cu_estimate']:.5f}"
                        if s["cu_estimate"] is not None
                        else "未核定",
                        s["active"],
                    ]
                    for i, s in enumerate(d["sessions"], 1)
                ),
            ),
            (
                f"模型请求 {d['requests']} 次，API 费用 $0.00。两次专属 x86 CPU 会话依次占用共计 {d['host_seconds'] / 60:.1f} 分钟，估计 {cu}。"
                "每次会话定向关停后两次检查本次实例均为 0。表中秒数合计各波计时，池 3 规则第三波只计续跑段，不含前置生成、主机准备或离线结算。"
                "补位是同一母体扩展整轨替换的个数。旧复用来自已封存的静态或弛豫回执，内复用来自本轮先前的完全相同几何。"
            ),
            mdtable(
                [
                    "轨道",
                    "批数",
                    "补位",
                    "静态",
                    "旧复用",
                    "内复用",
                    "新算",
                    "F",
                    "旧复用",
                    "内复用",
                    "新算",
                    "秒",
                ],
                cost_table(d),
            ),
            "[六张公开表](../experiments/editor_v5_nollm_1000f/tables/)包含各席位、母体、波次与母体池的记录，以及离散度和配对结果。在项目根目录运行 `bash generate.sh --verify` 可核对这些表和[交互报告](../report.html)。",
            "[项目概览](../README.md#results)汇总三种策略在 5 组母体上的结果。本对照复用了[原终轮](EDITOR_V5_FINAL.md)的部分物理回执。完整回执和联合盲评的数据划分未随仓发布，详见[公开数据边界](USAGE.md#公开数据边界)。",
        ]
    )
    return "\n\n".join(text) + "\n"
