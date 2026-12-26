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
def architecture(mobile):
    """Draw one closed editing cycle, reversing the lower row on wide screens."""
    steps = [
        ("表征母体晶胞", "读取晶格、元素与分数坐标", "识别对称等价位点和局部配位"),
        ("编写编辑程序", "每个母体提出十个首稿", "可替换位点、改变晶格或新建晶胞"),
        (
            "诊断与静态预测",
            "四种仪器核对几何、配比与相图",
            "再预测静态能量和三种晶胞分类",
        ),
        ("选择性复审", "保留满足静态保护条件的首稿", "每次复审最多改写三个候选"),
        (
            "分配正式评估席",
            "同波候选按静态结果共同排序",
            "约一成用于探索，每个母体至多四席",
        ),
        ("弛豫与反馈", "记录能量、力及对称性分类", "下波可从母体或已弛豫子代续编"),
    ]
    cols = 1 if mobile else 3
    parts = []
    for i, (title, a, b) in enumerate(steps):
        col = i % cols if i < cols else cols - 1 - i % cols
        x = 2 + col * 364
        y = 2 + i // cols * 186
        tint = RUST if i in (1, 3, 5) else INK
        fill = "#fbefe9" if tint == RUST else "#f5f4ee"
        parts.extend(
            [
                f'<rect x="{x}" y="{y}" width="328" height="150" rx="12" fill="{fill}"/>',
                f'<circle cx="{x + 37}" cy="{y + 38}" r="17" fill="{tint}"/>',
                label(x + 37, y + 43, str(i + 1), 15, "#ffffff", True, "middle"),
                label(x + 68, y + 46, title, 21, INK, True),
                label(x + 22, y + 88, a, 16, "#3d3d3a"),
                label(x + 22, y + 118, b, 16, "#3d3d3a"),
            ]
        )
        if mobile and i == 5:
            continue
        if mobile or i == 2:
            path = f"M{x + 164} {y + 155}v24m-6 -6l6 6 6 -6"
        elif i < 2:
            path = f"M{x + 333} {y + 75}h25m-6 -6l6 6 -6 6"
        elif i == 5:
            path = f"M{x + 164} {y - 6}v-24m-6 6l6 -6 6 6"
        else:
            path = f"M{x - 5} {y + 75}h-25m6 -6l-6 6 6 6"
        stroke = RUST if i == 5 else "#8c8275"
        parts.append(
            f'<path d="{path}" fill="none" stroke="{stroke}" stroke-linecap="round" stroke-width="2"/>'
        )
    return svg(
        "母体晶胞编辑、评估与跨波反馈",
        332 if mobile else 1060,
        1084 if mobile else 340,
        parts,
    )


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
            "五池 T/F",
            [
                (
                    f"池 {r['scope'][-1]}",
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
    rows = [
        r
        for r in db["sim"]
        if r["scope"] == "pool3"
        and r["rule"] in ("fast_only", "wave_w2", "wave_w3", "wave_w23", "deep_react")
    ]
    yield (
        "speed",
        bars(
            "池 3 相对单轮模型的端到端吞吐率",
            [
                (
                    r["rule"],
                    100 * r["F_min"] / db["resources"][0]["F_min"],
                    f"{r['F_min']:.2f} F/min    {r['F_min'] / db['resources'][0]['F_min']:.3f}×",
                    INK if r["rule"] == "deep_react" else RUST,
                )
                for r in rows
            ],
        ),
    )
