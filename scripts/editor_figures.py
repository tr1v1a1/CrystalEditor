"""Deterministic SVG figures with dedicated text lanes in user coordinates."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from html import escape


# ===========================================================
#                        Figure Palette
# ===========================================================
INK = "#141413"
RUST = "#b4532f"
SLATE = "#475f6c"


# ===========================================================
#                        SVG Primitives
# ===========================================================
def label(x, y, text, size=15, color=INK, bold=False, anchor="start"):
    """Render an SVG text label at a fixed anchor."""
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{650 if bold else 400}" text-anchor="{anchor}">{escape(str(text))}</text>'


def svg(title, w, h, parts):
    """Wrap a collection of shapes in a named SVG view box."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="Arial,Noto Sans CJK SC,sans-serif"><title>{escape(title)}</title>'
        + "".join(parts)
        + "</svg>\n"
    )


# ===========================================================
#                     Editor Architecture
# ===========================================================
BLUE = "#255476"
CLAY = "#a54829"
STEPS = (
    (
        "编辑程序提案",
        "读取母体与其弛豫记录",
        "LLM 直接编写十个编辑首稿",
        "修改占位、坐标、晶格或建胞",
    ),
    (
        "程序执行与修订",
        "九种编辑原语执行结构变换",
        "四项静态诊断检查编辑风险",
        "保护合格首稿并修订问题稿",
    ),
    (
        "静态筛选与排序",
        "CHGNet · XBERT 静态评分",
        "同轮候选统一分配评估名额",
        "约一成探索 · 每母体限四次",
    ),
    (
        "弛豫与终评",
        "CHGNet 弛豫与单点力核验",
        "MP 分解能与磁矩诊断",
        "名单冻结后核验两类新颖性",
    ),
)
MEMORY = (
    (
        "纵向记忆　同一策略与母体",
        "保存母体 R 与历史子代的弛豫终态",
        "回传分解能、受力、配位距离与三种晶胞分类",
        "同一母体可回到起点或沿已有子代继续编辑",
    ),
    (
        "组内配额与数据隔离",
        "同组同策略下每种匿名骨架至多评估 5 次",
        "搜索使用固定 MP 相图，隔离其他策略记录",
        "名单冻结后接入 5,000 条参考记录与带隙模型",
    ),
)
ICONS = (
    '<path d="M1 13 15 2 30 12 15 26Z M1 13 15 15 30 12 M15 2V26"/><circle cx="1" cy="13" r="3"/><circle cx="15" cy="2" r="3"/><circle cx="30" cy="12" r="3"/><circle cx="15" cy="26" r="3"/>',
    '<path d="M0 8 19 8 29 1 11 1Z M0 8V27H19L29 20V1 M19 8V27 M6 4V15 M1 10 6 15 11 10"/><circle cx="18" cy="17" r="4" fill="#c96c49"/>',
    '<path d="M0 1V28H31 M6 23V14H10V23Z M15 23V8H19V23Z M24 23V1H28V23Z"/>',
    '<rect x="4" y="3" width="23" height="22" rx="4"/><path d="M10 3V0 M15 3V0 M21 3V0 M10 25V29 M15 25V29 M21 25V29 M0 9H4 M0 14H4 M0 19H4 M27 9H31 M27 14H31 M27 19H31 M10 10H21V18H10Z"/>',
)


def caption(x, y, text, size, color, *, bold=False, right=False):
    """Place one diagram label at its reference baseline."""
    anchor = ' text-anchor="end"' if right else ""
    return (
        f'<text x="{x}" y="{y}"{anchor} fill="{color}" font-size="{size}" '
        f'font-weight="{600 if bold else 400}">{escape(text)}</text>'
    )


def connector(path, feedback=False):
    """Separate within-wave decisions from the information carried to the next wave."""
    color, marker = (CLAY, "back") if feedback else (BLUE, "go")
    dash = ' stroke-dasharray="6 5"' if feedback else ""
    return (
        f'<path d="{path}" fill="none" stroke-width="2" stroke-linejoin="round" '
        f'stroke="{color}"{dash} marker-end="url(#{marker})"/>'
    )


def architecture(mobile):
    """Draw the same four decisions and two memory boundaries on either canvas."""
    width, height = (378, 1128) if mobile else (1152, 532)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-labelledby="t d">',
        '<title id="t">CrystalEditor 晶体编辑与跨轮反馈</title>',
        '<desc id="d">5 个母体组共 240 个母体，每组三轮分别安排 96、52、52 次评估。模型直接编写并修订编辑程序，搜索反馈仅在同一策略内传递，名单冻结后独立盲评。</desc>',
        "<defs>",
        '<marker id="go" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 7 3.5 0 7Z" fill="#255476"/></marker>',
        '<marker id="back" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 7 3.5 0 7Z" fill="#a54829"/></marker>',
        '</defs><rect width="100%" height="100%" rx="16" fill="#f5f3ed"/>',
        '<g font-family="Arial, Noto Sans CJK SC, sans-serif" text-rendering="geometricPrecision">',
        caption(32, 34, "01   /   模型直接编辑、诊断与评估", 16, BLUE, bold=True),
    ]
    if not mobile:
        parts.append(
            caption(
                1119,
                34,
                "5 个母体组共 240 个母体 · 每组三轮 96 / 52 / 52 次评估",
                15,
                BLUE,
                right=True,
            )
        )
    for i, (heading, *lines) in enumerate(STEPS):
        x, y, w, h = (
            (39, 53 + 166 * i, 299, 137) if mobile else (27 + 280 * i, 58, 252, 182)
        )
        parts.extend(
            [
                f'<g class="step"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#ffffff" stroke="#bdcdd8"/>',
                f'<g transform="translate({x + 18} {y + 14})" fill="white" stroke="{BLUE}" stroke-width="1.9" '
                f'stroke-linejoin="round" stroke-linecap="round">{ICONS[i]}</g>',
                caption(x + 63, y + 36, heading, 20, BLUE, bold=True),
            ]
        )
        for j, line in enumerate(lines):
            baseline = y + (66 + 25 * j if mobile else 81 + 33 * j)
            parts.append(
                caption(x + 18, baseline, line, 15 if mobile else 16, "#343f45")
            )
        parts.append("</g>")
        if i < 3:
            parts.append(
                connector(f"M188 {y + h}v26" if mobile else f"M{x + w} 149h25")
            )

    parts.append(
        caption(
            39 if mobile else 27,
            737 if mobile else 316,
            "02   /   跨轮记忆更新与盲评隔离",
            16,
            CLAY,
            bold=True,
        )
    )
    for i, (heading, *lines) in enumerate(MEMORY):
        x, y, w, h = (
            (39, 758 + 171 * i, 299, 144) if mobile else (27 + 560 * i, 337, 532, 164)
        )
        parts.extend(
            [
                f'<g class="memory"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#fff9f4" stroke="#dcb8a4"/>',
                caption(x + 16, y + 34, heading, 17 if mobile else 20, CLAY, bold=True),
            ]
        )
        for j, line in enumerate(lines):
            baseline = y + (65 + 27 * j if mobile else 71 + 32 * j)
            parts.append(
                caption(x + 16, baseline, line, 12.8 if mobile else 17, "#53382e")
            )
        parts.append("</g>")

    # 跨桥表示通路相交但不合流。右侧注记处留出断口，避免虚线穿字。
    if mobile:
        paths = (
            "M188 688V706H352V823H339",
            "M352 823V1000H339",
            "M39 823H12V118H37",
            "M39 1001H24V451H37",
        )
    else:
        paths = (
            "M1049 240V266H726Q716 247 706 266H486V334",
            "M1049 266V334",
            "M406 337V266H115V243",
            "M716 337V243",
        )
    parts.extend(connector(path, True) for path in paths)
    notice = "虚线仅传递同一策略的反馈，名单冻结前不读新颖性参考库"
    if mobile:
        parts.append(caption(27, 1104, notice, 12.4, CLAY))
    else:
        parts.extend(
            [
                '<path d="M1049 300v22" stroke="#f5f3ed" stroke-width="5"/>',
                caption(1119, 316, notice, 15, CLAY, right=True),
            ]
        )
    parts.append("</g></svg>")
    return "\n".join(parts) + "\n"


# ===========================================================
#              Comparison Bars & Figure Assembly
# ===========================================================
def bars(title, rows, limit=100):
    """Draw a labeled horizontal comparison chart."""
    parts = []
    for i, (name, n, caption, color) in enumerate(rows):
        y = 10 + i * 46
        parts.extend(
            [
                label(4, y + 16, name, 16, INK, True),
                label(392, y + 16, caption, 16, color, True, "end"),
                f'<rect x="4" y="{y + 24}" width="388" height="8" rx="4" fill="#e5e2d8"/>',
                f'<rect x="4" y="{y + 24}" width="{388 * n / limit:.4f}" height="8" rx="4" fill="{color}"/>',
            ]
        )
    return svg(title, 396, len(rows) * 46 + 6, parts)


def figures(db):
    """Build the named report figures from the aggregated results."""
    yield "architecture", architecture(False)
    yield "architecture-mobile", architecture(True)
    yield (
        "pools",
        bars(
            "5 个母体组的严格命中率 T/F",
            [
                (
                    f"第 {r['scope'][-1]} 组",
                    r["T_rate"] * 100,
                    f"{r['T']} / {r['F']}    {r['T_rate']:.1%}",
                    RUST if r["scope"] == "pool3" else SLATE,
                )
                for r in db["pools"]
            ],
        ),
    )
    yield (
        "cache",
        bars(
            "输入 token 中的缓存读取比例",
            [
                (label, v * 100, f"{v:.2%}", INK if i < 3 else RUST)
                for i, (label, v) in enumerate(
                    [("单条文本请求", db["old"]["read"])]
                    + [
                        (r["label"], r["read"])
                        for r in db["ledger"]
                        if r["label"]
                        in ("v2 · 配对", "v3.1 · 确认", "v4 · 新面板", "v5 · 终轮")
                    ]
                )
            ],
        ),
    )
    strategies = {
        "fast_only": "仅用首稿",
        "wave_w2": "仅第二轮复审",
        "wave_w3": "仅第三轮复审",
        "wave_w23": "第二、三轮复审",
        "deep_react": "闭环编辑（实测）",
    }
    rows = [r for r in db["sim"] if r["scope"] == "pool3" and r["rule"] in strategies]
    yield (
        "speed",
        bars(
            "第 3 组相对单轮编辑的端到端吞吐率",
            [
                (
                    strategies[r["rule"]],
                    100 * r["F_min"] / db["resources"][0]["F_min"],
                    f"{r['F_min']:.2f} F/min    {r['F_min'] / db['resources'][0]['F_min']:.3f}×",
                    INK if r["rule"] == "deep_react" else RUST,
                )
                for r in rows
            ],
        ),
    )
