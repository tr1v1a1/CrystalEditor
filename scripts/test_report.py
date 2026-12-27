"""Offline regression tests for the Editor report, including local file downloads."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import csv
import json
import unittest
from collections import Counter
from importlib.util import find_spec
from math import acos, degrees, dist, hypot, isclose

import html5lib
from playwright.sync_api import sync_playwright

from build_report import SPACE_GROUPS, math_markup, products, table_probability
from editor_data import ROOT, table
from nollm_report import NAMES, RUN


# ===========================================================
#                   Report Paths & Viewports
# ===========================================================
REPORT = ROOT / "report.html"
WIDTHS = (1440, 1366, 1280, 1024, 880, 768, 600, 430, 390, 360, 320)
VIEWS = ("overview", "method", "physics", "experiments")
TITLES = ("结果与指标", "系统架构", "理化特征", "实验对比")
INTERNAL_TERMS = (
    r"池|席|轨|波|派发|派工|实派|封存|展望|预选面板|高能尾部连续会话复核|"
    r"\bR4\b|pool[1-5]|v\d+_[a-z]+|no_llm_|fast_only|wave_w\d+|deep_react|"
    r"editor_v\d+|ti_focused|单轮 LLM|闭环 LLM"
)
EXCLUDED_CLAIMS = (
    r"DFT|SOC|第一性原理|密度泛函|PBE|HSE06|Wannier|Wilson|声子|自旋轨道|"
    r"能带计算|待.*复核|动力学稳定|磁序|拓扑不变量|偶然能带|"
    r"常规胞|加严候选|加严筛选|加严双表示|高置信拓扑候选|单轮 LLM|闭环 LLM"
)
REPLAY_NAMES = {
    "fast_only": "仅用首稿",
    "A": "自适应策略 A",
    "B": "自适应策略 B",
    "C": "自适应策略 C",
    "wave_w23": "第二、三轮复审",
    "wave_w2": "仅第二轮复审",
    "wave_w3": "仅第三轮复审",
    "deep_react": "闭环编辑（实测）",
}


def setUpModule():
    """Explain how to build the local HTML when invoking unittest directly."""
    if not REPORT.is_file():
        raise RuntimeError(
            "Missing report.html. Run bash generate.sh --test-report to build and test it."
        )


# ===========================================================
#                 Public Data & Receipt Checks
# ===========================================================
def payload(name):
    """Read an embedded report payload without running JavaScript."""
    text = (ROOT / f"data/{name}.js").read_text()
    return json.loads(
        text.removeprefix(f"window.{name.upper()} = ").removesuffix(";\n")
    )


def record_label(r):
    """Recover the reader-facing identifier from the original public record key."""
    strategy = "仪器辅助" if r["arm"] == "v4_tools" else NAMES[r["arm"]]
    root, wave, rank = r["id"].removeprefix(f"val_{r['arm']}_").split("_")
    return f"{strategy} {root}-{wave}-{rank.removeprefix('f')}"


class ReceiptTests(unittest.TestCase):
    """Check the generated files, local links and published seat records."""

    def test_reproducible(self):
        """Require byte-for-byte regeneration and clean blind audits."""
        for name, generated in products():
            self.assertEqual((ROOT / name).read_bytes(), generated.encode(), name)
        audits = payload("editor")["audits"][-2:]
        self.assertEqual([round(r["auc"], 4) for r in audits], [0.9514, 0.9518])
        for r in audits:
            self.assertEqual(len(r["checks"]), 5)
            self.assertFalse(any(r["checks"].values()))

    def test_readme(self):
        """Keep the public overview concise and send implementation details to the guide."""
        readme = (ROOT / "README.md").read_text()
        self.assertNotRegex(readme, INTERNAL_TERMS)
        self.assertNotRegex(readme, r"\bv\d+(?:\.\d+)?\b|--track|--allow-paid")
        self.assertNotRegex(
            readme,
            r"(?i)[$＄]|美元|美金|费用|价格|计费|付费|收费|开销|成本|费率|单价|支出|账单|"
            r"usd|dollars?|pricing|prices?|costs?|billing|"
            r"14\.98|15\.03|5\.33|13\.76|11\.37|46\.61|16\.04",
        )
        lines = readme.splitlines()
        self.assertLessEqual(len(lines), 100)
        self.assertEqual(
            [line[3:] for line in lines if line.startswith("## ")],
            [
                "Introduction",
                "Architecture",
                "Results",
                "Interactive Report",
                "Quick Start",
                "Documentation & Structure",
                "References",
                "License",
            ],
        )
        self.assertIn("[CrystalScout](https://github.com/tr1v1a1/CrystalScout)", readme)
        self.assertIn('src="assets/architecture.svg"', readme)
        # GitHub 在平板宽度也会显示侧栏，正文最窄时只剩约 406 px。
        self.assertIn(
            'media="(max-width: 1023px)" srcset="assets/architecture-mobile.svg"',
            readme,
        )
        self.assertIn("bash generate.sh --demo", readme)
        results = readme.split("## Results\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(sum(line.startswith("|") for line in lines), 5)
        self.assertEqual(results.count("\n- "), 3)
        guide = (ROOT / "docs/USAGE.md").read_text()
        matrix = guide.split("## 复现范围\n", 1)[1].split("\n## ", 1)[0]
        for task in ("产物核验", "报告重建", "工作流重跑", "历史精确复现"):
            self.assertIn(f"| {task}（", matrix)
            self.assertNotIn(f"| {task}（", readme)

    def test_local_links(self):
        """Resolve every internal link and validate document identifiers."""
        text = REPORT.read_text()
        self.assertNotIn("@@", text)
        self.assertNotIn("$", text)
        self.assertNotIn("\\", text)
        self.assertIn("connect-src 'none'", text)
        # 同步检查报告、动态文案、生成源和公开附录，避免重建后旧术语回流。
        for path in (
            REPORT,
            ROOT / "README.md",
            ROOT / "scripts/report.html.in",
            ROOT / "scripts/build_report.py",
            ROOT / "scripts/editor_figures.py",
            ROOT / "scripts/nollm_report.py",
            ROOT / "assets/editor.js",
            ROOT / "assets/editor.css",
            *sorted((ROOT / "assets").glob("*.svg")),
            *sorted((ROOT / "docs").glob("*.md")),
        ):
            with self.subTest(report_source=path.name):
                self.assertNotRegex(path.read_text(), EXCLUDED_CLAIMS)
        readme = (ROOT / "README.md").read_text()
        self.assertIn("[本地离线报告](report.html)", readme)
        report_intro = readme.split("## Interactive Report", 1)[1].split("\n## ", 1)[0]
        self.assertIn("、".join(TITLES) + "四个页面", report_intro)
        for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
            self.assertNotRegex(path.read_text(), r"局限与展望|#summary\b|TopoMatAgent")
        self.assertNotIn("github.io", readme)
        for phrase in (
            "死 A 根",
            "切挡",
            "慢审",
            "快挡短卡",
            "锁槽",
            "仪器 OG",
            "零代理罗盘",
            "每根",
            "同根",
            "逐根",
            "本根",
            "一根",
            "按根",
            "整根",
            "配对根数",
            "根级",
        ):
            self.assertNotIn(phrase, text)
        doc = html5lib.HTMLParser(strict=True, namespaceHTMLElements=False).parse(text)
        self.assertNotRegex("".join(doc.itertext()), INTERNAL_TERMS)
        self.assertNotIn('id="summary"', text)
        self.assertNotIn('href="#summary"', text)
        ids = [e.get("id") for e in doc.iter() if "id" in e.attrib]
        self.assertEqual(len(ids), len(set(ids)))
        costs = doc.find(".//table[@id='armCost']/tbody")
        self.assertEqual(
            [[td.text for td in row][2:6] for row in costs],
            [
                ["200", "123", "1.0659608", "5.33"],
                ["200", "177", "3.0066456", "15.03"],
                ["1000", "917", "14.9765632", "14.98"],
            ],
        )
        for el in doc.iter():
            for attr in ("href", "src", "srcset"):
                url = el.get(attr)
                if url:
                    if url.startswith("#"):
                        self.assertIn(url[1:], ids)
                    else:
                        self.assertTrue((ROOT / url).is_file(), url)
                        self.assertTrue((ROOT / url).resolve().is_relative_to(ROOT))

    def test_scientific_labels(self):
        """Check crystallographic notation, table probabilities and reported costs."""
        doc = html5lib.HTMLParser(strict=True, namespaceHTMLElements=False).parse(
            REPORT.read_text()
        )
        self.assertEqual(
            [
                s.get("data-tex")
                for s in doc.findall(".//span[@class='space-group']/span")
            ],
            [r"P\bar{6}m2", r"P\bar{3}m1", r"R\bar{3}m"],
        )
        # 只在有科学依赖的环境中回查对称性库，轻量报告验收仍可独立执行。
        if find_spec("pymatgen") is not None:
            from pymatgen.symmetry.groups import SpaceGroup

            for number, symbol in SPACE_GROUPS.items():
                self.assertEqual(SpaceGroup.from_int_number(number).symbol, symbol)
        pairs = doc.find(".//table[@id='pairTable']/tbody")
        self.assertEqual(
            [r[0][0].get("data-tex") for r in pairs],
            [
                "T",
                r"T_{\mathrm{fresh}}",
                r"\mathrm{TI}_{\mathrm{fill}}",
                "I",
                "K",
                "E",
                r"Q_{\mathrm{rob}}",
                r"T_{\mathrm{deep}}",
            ],
        )
        self.assertEqual(pairs[0][5][0].get("data-tex"), r"9.38 \times 10^{-4}")
        self.assertEqual(pairs[2][5].text, "1.000")
        self.assertEqual(table_probability(0.0625), "0.0625")
        self.assertEqual(table_probability(0.125), "0.125")
        self.assertEqual(table_probability(0.001), "0.001")
        self.assertEqual(table_probability(0.015625), "0.01563")
        ledger = payload("editor")["ledger"]
        cost_section = (
            REPORT.read_text().split('id="budget">', 1)[1].split("</p>", 1)[0]
        )
        self.assertIn(f"{sum(r['usd'] for r in ledger):.2f} 美元", cost_section)
        self.assertIn(f"约 {sum(r['cu'] for r in ledger):.2f} 个计算单元", cost_section)
        self.assertIn("16.04 美元，消耗约 1.22 CU", cost_section)
        details = doc.find(".//table[@id='ledgerTable']/tbody")
        for cells, r in zip(details, ledger, strict=True):
            self.assertEqual(cells[2].text, f"{r['usd']:.7f}")
            self.assertEqual(cells[4].text, f"{r['cu']:.2f}")

    def test_markdown_math(self):
        """Check display and inline math handling before any scripts execute."""
        rendered = math_markup(r"段落 $a < b$。$$x=0.5\\y=50%$$")
        self.assertIn('class="math" data-tex="a &lt; b"', rendered)
        self.assertIn('class="equation math"', rendered)
        for invalid in ("$x", "$$x$", "10 美元$$", r"未解析的 \alpha"):
            with self.subTest(source=invalid), self.assertRaises(ValueError):
                math_markup(invalid)

    def test_seats_and_ancestry(self):
        """Reconcile formal seats and their parent chains."""
        data = payload("crystals")
        by_id = {x["id"]: x for x in data["rows"]}
        self.assertEqual(len(by_id), len(data["rows"]))
        self.assertEqual(len(by_id), 1200 + 200 + 96)
        for row in by_id.values():
            if row["parent"]:
                ancestor = by_id[row["parent"]]
                for key in ("stage", "root", "arm"):
                    self.assertEqual(row[key], ancestor[key])
                self.assertLess(ancestor["wave"], row["wave"])
                if row["arm"] == "v5_react":
                    self.assertEqual("F" + str(ancestor["number"]), row["source"])
            for matrix, species, coords in (
                data["roots"][row["root"]],
                row["raw"],
                row["final"],
            ):
                self.assertEqual(len(matrix), 3)
                self.assertEqual(len(species), len(coords))
                self.assertTrue(all(len(v) == 3 for v in matrix + coords))
        # 独立重建每个预算席的命中序列，验证空席未挪到下一池。
        controls = table("seats", RUN)
        for arm, curves in payload("editor")["hits"].items():
            for key, positions in curves.items():
                expected = []
                for i in range(5):
                    group = [
                        r
                        for r in controls
                        if r["arm"] == arm and r["pool"] == f"pool{i + 1}"
                    ]
                    expected.extend(row[key] for row in group)
                    expected.extend([False] * (200 - len(group)))
                self.assertEqual(
                    positions, [j for j, flag in enumerate(expected, 1) if flag]
                )
        seats = table("seats")
        self.assertEqual(
            {r["id"] for r in seats},
            {k for k, r in by_id.items() if r["stage"] == "终轮"},
        )
        for s in seats:
            r = by_id[s["id"]]
            self.assertRegex(r["pool"], r"^pool[1-5]$")
            for k in (
                "pool",
                "arm",
                "wave",
                "root",
                "rank",
                "ed",
                "fmax",
                "saved",
                "primitive",
                "conventional",
                "G_eval",
                "final_formula",
                "T",
                "I",
                "TI_fill",
                "K",
                "Qrob",
            ):
                self.assertEqual(r[k], s[k], (s["id"], k))
            self.assertEqual(r["deep"], s["deep_T"])
            self.assertEqual(r["T_fresh"], s["T_fresh"])
        for arm, counts in (
            ("v4_clean", (101, 51, 48, 22)),
            ("v5_react", (136, 52, 49, 12)),
        ):
            group = [r for r in seats if r["arm"] == arm and r["pool"] == "pool3"]
            self.assertEqual(len(group), 200)
            self.assertEqual(
                tuple(sum(s[k] for s in group) for k in ("T", "deep_T", "I", "Qrob")),
                counts,
            )
        loop = [r for r in seats if r["arm"] == "v5_react"]
        self.assertEqual(sum(r["T"] for r in loop), 555)
        # 高置信条件允许两种非平庸类别不同，不能将其收窄为分类相同。
        high = [r for r in loop if r["I"]]
        self.assertEqual(len(high), 213)
        for row in high:
            self.assertTrue(row["T"] and row["deep_T"] and row["fmax"] <= 0.05)
            for view in ("primitive", "conventional"):
                self.assertIn(row[view], ("TI_or_TCI", "TSM"))
        self.assertTrue(any(r["primitive"] != r["conventional"] for r in high))
        self.assertEqual(
            sum(r["primitive"] == r["conventional"] == "TI_or_TCI" for r in high), 28
        )
        self.assertEqual(sum(r["Qrob"] for r in loop), 69)
        self.assertEqual(sum(r["Qrob"] for r in controls if r["arm"] == "v5_react"), 70)


# ===========================================================
#                    SVG Layout Diagnostics
# ===========================================================
# SVG loaded via img has no accessible contentDocument. Measure an identical
# DOM copy at the rendered size using Chromium's font shaping and screen CTM.
CHECK_FIGURE = """([xml, name]) => {
  const figure = new DOMParser().parseFromString(xml, 'image/svg+xml').documentElement;
  const img = [...document.images].find(x=>x.currentSrc.endsWith('/'+name+'.svg'));
  const w = img ? img.getBoundingClientRect().width : innerWidth*.9;
  figure.style.cssText='position:fixed;left:0;top:0;visibility:hidden;height:auto;width:'+w+'px';
  document.body.append(figure);
  const bounds = figure.getBoundingClientRect();
  const box = e => {
    const r = e.getBoundingClientRect();
    return {label:e.textContent,x:r.left,y:r.top,w:r.width,h:r.height};
  };
  const boxes = kind => [...figure.querySelectorAll(kind)].map(box);
  const contains = (a,b)=> b.x>=a.x-.1 && b.y>=a.y-.1 &&
       b.x+b.w<=a.x+a.w+.1 && b.y+b.h<=a.y+a.h+.1;
  const intersects = (a,b)=> a.x<b.x+b.w && b.x<a.x+a.w && a.y<b.y+b.h && b.y<a.y+a.h;
  const text=boxes('text'), rects=boxes('rect'), failures=[];
  if (!text.length || !w) failures.push('empty');
  text.forEach((t,i)=>{
    if (!t.w || !t.h || !contains({x:bounds.x,y:bounds.y,w:bounds.width,h:bounds.height},t))
      failures.push(['viewport',t]);
    for (const other of text.slice(i+1))
      if (intersects(t,other)) failures.push(['collision',t,other]);
    if (name.startsWith('architecture') ? !rects.some(r=>contains(r,t)) :
        rects.some(r=>intersects(r,t))) failures.push(['rect',t]);
  });
  if (name.startsWith('architecture')) {
    const groups = figure.querySelectorAll('g.step, g.memory');
    const wanted = name==='architecture' ? '0 0 1152 532' : '0 0 378 1128';
    if (groups.length!==6 || figure.getAttribute('viewBox')!==wanted ||
        figure.querySelectorAll('g.step > g[transform]').length!==4 ||
        figure.querySelectorAll('path[marker-end="url(#back)"]').length!==4 ||
        figure.querySelectorAll('path[marker-end="url(#go)"]').length!==3 ||
        figure.querySelectorAll(':scope > rect[fill="#f5f3ed"]').length!==1)
      failures.push('architecture');
    const scale = bounds.width / figure.viewBox.baseVal.width;
    const pad = (r,p) => ({x:r.x-p, y:r.y-p, w:r.w+2*p, h:r.h+2*p});
    const headings = boxes('svg > g > text');
    for (const group of groups) {
      const frame = box(group.querySelector('rect'));
      const icon = group.querySelector('g[transform]');
      if (icon && !contains(frame,box(icon))) failures.push(['icon',box(icon)]);
      for (const title of headings)
        if (intersects(pad(frame,scale),title)) failures.push(['heading',title]);
      for (const label of group.querySelectorAll('text')) {
        if (!contains(pad(frame,-scale),box(label))) failures.push(['module',label.textContent]);
        if (icon && intersects(pad(box(icon),scale),box(label))) failures.push(['icon label',label.textContent]);
      }
    }
    // 在原图坐标下检查连线。按 1 像素采样，计入半线宽、采样误差和箭头范围。
    const labels = [...figure.querySelectorAll('text')].map(el=>({
      label:el.textContent, rect:el.getBBox()
    }));
    const touches = (pt,r,p)=>pt.x>=r.x-p && pt.x<=r.x+r.width+p &&
                                pt.y>=r.y-p && pt.y<=r.y+r.height+p;
    for (const path of figure.querySelectorAll('path[marker-end]')) {
      const length = path.getTotalLength(), stroke = Number(path.getAttribute('stroke-width'));
      const marker = figure.querySelector(path.getAttribute('marker-end').slice(4,-1));
      const radius = stroke * Math.max(marker.markerWidth.baseVal.value,marker.markerHeight.baseVal.value);
      const tip = path.getPointAtLength(length);
      for (const {label,rect} of labels)
        if (touches(tip,rect,radius)) failures.push(['arrow',label]);
      for (let i=0; i<=length; i++) {
        const pt = path.getPointAtLength(i);
        const hit = labels.find(t=>touches(pt,t.rect,stroke/2+.5));
        if (hit) { failures.push(['connector',hit.label]); break; }
      }
    }
    const note = labels.find(t=>t.label.startsWith('虚线'));
    if (!note) failures.push('missing feedback label');
    else if (name==='architecture') {
      // 两条竖直虚线之间的净距从笔画内缘算起，不能用背景色遮挡碰撞。
      const sides = [...figure.querySelectorAll('path[stroke-dasharray]')]
        .filter(p=>p.getBBox().width===0).sort((a,b)=>a.getBBox().x-b.getBBox().x);
      if (sides.length!==2) failures.push('feedback lines');
      else {
        const [left,right] = sides.map((p,i)=>p.getBBox().x +
          (i ? -1 : 1) * Number(p.getAttribute('stroke-width'))/2);
        const a = note.rect.x-left, b = right-note.rect.x-note.rect.width;
        // GitHub 在 1024 px 视口中图宽为 582 px，按更窄的半幅图检查。
        if (Math.min(a,b)/2<24 || Math.abs(a-b)>1) failures.push(['feedback gaps',a,b]);
      }
    }
  }
  figure.remove();
  return failures;
}"""


# ===========================================================
#                  Offline Browser Regression
# ===========================================================
class BrowserTests(unittest.TestCase):
    """Exercise the offline report at desktop and mobile widths."""

    def reader_text(self, page):
        """Scan rendered text, option labels and accessible descriptions, never data keys."""
        text = page.evaluate("""() => {
          const labels = [...document.querySelectorAll("title, option")].map(el => el.textContent);
          for (const attr of ["alt", "title", "aria-label", "placeholder"])
            for (const el of document.querySelectorAll("[" + attr + "]")) labels.push(el.getAttribute(attr));
          return [document.body.innerText, ...labels].join("\\n");
        }""")
        self.assertNotRegex(text, INTERNAL_TERMS)
        self.assertNotRegex(text, EXCLUDED_CLAIMS)

    def narrative(self, page):
        """Require evidence between adjacent headings and a paragraph after every major one."""
        labels = page.locator("#nav button").all_text_contents()
        self.assertEqual(labels, list(TITLES))
        self.assertEqual(
            page.locator("main > section").evaluate_all("xs => xs.map(e => e.id)"),
            list(VIEWS),
        )
        self.assertEqual(page.locator(".date,.eyebrow,.subtitle").count(), 0)
        problems = page.evaluate("""() => {
          const failures = [];
          const all = selector => [...document.querySelectorAll(selector)];
          const headings = all("main :is(h1,h2,h3,h4,h5,h6)");
          const prose = node => node.textContent.replace(/\\s+/g, "").length;
          for (const section of all("main>section")) {
            if (section.querySelectorAll("h1").length !== 1) failures.push(section.id);
          }
          for (const [i, h] of headings.entries()) {
            if (h.matches("h1,h2")) {
              let p = h.nextElementSibling;
              if (h.matches(".hero-head h1") && p?.matches("p.hero-sub"))
                p = h.parentElement.nextElementSibling?.firstElementChild;
              if (!p?.matches("p") || prose(p) < 25) failures.push(["lead", h.textContent]);
            }
            if (!i) continue;
            const r = document.createRange();
            r.setStartAfter(headings[i-1]);
            r.setEndBefore(h);
            const between = r.cloneContents();
            const evidence = between.querySelector(
              "table tbody tr,figure img,.equation .katex,.chain button,canvas,.kpi-grid,.rung"
            );
            if (!evidence && ![...between.querySelectorAll("p,li,dd")].some(p => prose(p) >= 12))
              failures.push(["adjacent", headings[i-1].textContent, h.textContent]);
          }
          return failures;
        }""")
        self.assertEqual(problems, [])
        for view, selectors in (
            (
                "overview",
                ".defs, .breakdown, .kpi-grid, #coreTable, .callout, #viewer, #inspector, #cumulative",
            ),
            ("method", "#flow, #modules, #memory, #isolation"),
            ("physics", "#elementGrid, #blind, #depth, #depthTable, #matrix"),
            (
                "experiments",
                "#scope, #estimate, #endpoint, #offscope, #offfield, #ledger, #offcost, #armCost, details#reproduce:last-child, #sources",
            ),
        ):
            for selector in selectors.split(", "):
                self.assertEqual(
                    page.locator(f"#{view} {selector}").count(), 1, selector
                )

    def mathematics(self, page):
        """Check every dynamic or static expression, including the display modes."""
        formulas = page.evaluate("""() => {
          const all = selector => [...document.querySelectorAll(selector)];
          const nodes = all(".math");
          return [
            all("[data-tex]").length, all(".equation").length,
            nodes.filter(e => !e.querySelector(".katex-html") ||
              e.classList.contains("equation") !== !!e.querySelector(".katex-display")
            ).map(e => e.dataset.tex || e.textContent),
            all(".katex-error").length, document.body.textContent.includes("$$"),
            document.body.textContent.includes(String.fromCharCode(92)),
          ];
        }""")
        self.assertGreater(formulas[0], 100)
        self.assertGreaterEqual(formulas[1], 14)
        self.assertEqual(formulas[2:], [[], 0, False, False])
        self.assertEqual(page.locator(".defs .equation .katex-display").count(), 6)
        self.assertEqual(page.locator(".rule-block > .equation + p").count(), 2)
        self.assertEqual(page.locator(".diagnosis .equation + p").count(), 4)
        return formulas[:2]

    def definition_cards(self, page):
        """Keep the six overview definitions aligned and the other criteria in context."""
        cards = page.locator("#overview #definitions ~ .defs > article")
        self.assertEqual(cards.count(), 6)
        self.assertEqual(
            cards.evaluate_all("""items => items.map(card =>
          [...card.children].map(e=>e.matches(".equation")?"equation":e.localName))"""),
            [["h3", "p", "equation"]] * 6,
        )
        self.assertEqual(cards.locator(".equation").count(), 6)
        self.assertEqual(cards.locator("h3 .katex").count(), 6)
        self.assertEqual(
            cards.locator("h3").evaluate_all("""titles => titles.map(t =>
          t.textContent.split("（")[0])"""),
            [
                "有效交付与热力学稳定",
                "严格拓扑 S.U.N.",
                "深稳拓扑候选",
                "高置信候选",
                "填充相容绝缘体候选",
                "低磁矩严格拓扑",
            ],
        )
        self.assertEqual(
            cards.locator("a").evaluate_all("links => links.map(a=>a.hash)"),
            ["#blind", "#depth"],
        )
        equations = cards.locator(".equation").evaluate_all(
            "nodes => nodes.map(e => e.dataset.tex)"
        )
        self.assertIn(r"c_{s,j}\in\mathcal N", equations[1])
        self.assertIn(
            "原胞与惯用胞均判为非平庸", cards.nth(3).locator("p").inner_text()
        )
        for term in (
            r"j\in\mathcal T_{\mathrm{deep}}",
            r"f_{\max,j}\le0.05",
            r"c_{p,j},c_{c,j}\in\mathcal N",
            r"p_{c,j}\ge0.80",
        ):
            self.assertIn(term, equations[3])
        self.assertIn(r"c_{s,j}=\mathrm{TI/TCI}", equations[4])
        self.assertIn(r"\phi_j=1", equations[4])
        self.assertIn(r"j\in\mathcal T:", equations[5])
        self.assertIn(r"|\mu|_{\max,j}<0.10\,\mu_{\mathrm B}", equations[5])
        # 每条补充判据都应在对应小节内排版，不能只留符号或跨节链接。
        for section, heading, target, symbols in (
            ("physics", "depth", "robustness", [r"Q_{\mathrm{rob}}="]),
            ("physics", "blind", "gap-score", [r"G_{\mathrm{eval}}("]),
            ("experiments", "nollm", "novelty", ["K=", r"T_{\mathrm{fresh}}="]),
        ):
            block = page.locator(f"#{section} #{target}")
            self.assertEqual(
                block.evaluate("""node=>{
              let h=node.previousElementSibling;
              while (h && !h.matches("h2")) h=h.previousElementSibling;
              return h?.id;
            }"""),
                heading,
            )
            equations = block.locator(".equation")
            self.assertEqual(equations.count(), len(symbols))
            self.assertEqual(equations.locator(".katex-display").count(), len(symbols))
            for i, token in enumerate(symbols):
                self.assertIn(token, equations.nth(i).get_attribute("data-tex"))

    def check_layout(self, page):
        """Detect clipped paragraphs and overflowing formulas inside the active view."""
        failures = page.evaluate("""() => {
          const view = document.querySelector("main>section:not([hidden])");
          return [...view.querySelectorAll(
            "h1,h2,h3,h4,article,p,figcaption,summary,.intro,.hero,.hero-head,.breakdown,.breakdown-bottom,.evaluation-protocol,.protocol-heading,.kpi-grid,.rung,.class-rows>div,.curve-switch,.curve-legend>div,.stats td," +
            ".controls,.viewer-filters,.viewer-actions,.viewer-pager,.panel,.measure,.switches,.counts,.experiment-key>div,.equation,.links,.facts"
          )].filter(e => e.clientWidth && e.scrollWidth > e.clientWidth+1)
          .map(e => [e.className || e.tagName,e.innerText.slice(0,40),e.clientWidth,e.scrollWidth]);
        }""")
        self.assertEqual(failures, [])
        rules = page.evaluate("""() => {
          const view = document.querySelector("main>section:not([hidden])");
          const issues = [];
          for (const box of view.querySelectorAll(".rule-block")) {
            const eq = box.querySelector(".equation");
            const formula = eq.getBoundingClientRect(), note = box.querySelector("p").getBoundingClientRect();
            if (Math.abs(formula.width-box.clientWidth) > 1 || Math.abs(note.width-formula.width) > 1 ||
                formula.bottom >= note.top || eq.scrollWidth > eq.clientWidth + 1)
              issues.push(eq.dataset.tex);
            if (innerWidth > 600 && eq.querySelector(".katex-mathml mtable"))
              issues.push("wrapped on desktop");
          }
          const equations = [...view.querySelectorAll(".defs .equation")];
          for (const [i,eq] of equations.entries()) {
            const style=getComputedStyle(eq);
            if (eq.querySelector(".katex-mathml mtable") || style.borderTopWidth!=="1px" ||
                style.backgroundColor!=="rgba(0, 0, 0, 0)" || style.backgroundImage!=="none" ||
                style.paddingTop!=="17px" || style.borderRadius!=="0px")
              issues.push(["definition style", i]);
            if (innerWidth > 920 && i%2) {
              const a=equations[i-1].getBoundingClientRect(), b=eq.getBoundingClientRect();
              if (Math.abs(a.top-b.top)>1 || Math.abs(a.bottom-b.bottom)>1)
                issues.push(["misaligned pair",i,a.top,b.top]);
            }
          }
          // 空间群与编号保持在一行，行内公式后的中文标点不能单独落到下一行。
          const range = document.createRange();
          for (const el of view.querySelectorAll("p span.math, p .space-group, p strong")) {
            // 同行的 KaTeX 与中文会返回不同的矩形，按纵坐标判断换行。
            const boxes = el.getClientRects();
            if (!boxes.length) continue;
            const last = boxes[boxes.length - 1];
            if (el.matches(".space-group") && last.top > boxes[0].top + 1)
              issues.push(["wrapped group", el.innerText]);
            const mark = el.nextSibling;
            if (mark?.nodeType !== Node.TEXT_NODE || !/^[。，、]/.test(mark.data)) continue;
            range.setStart(mark, 0);
            range.setEnd(mark, 1);
            if (range.getBoundingClientRect().left + 1 < last.right)
              issues.push(["detached punctuation", el.innerText]);
          }
          return issues;
        }""")
        self.assertEqual(rules, [])
        # 窄屏宽表保留完整行名，在表内滚动，防止每行只剩一个汉字或字母。
        wrapped = page.evaluate("""() => {
          const cells = document.querySelectorAll("main>section:not([hidden]) tr > :first-child");
          return [...cells].filter(e => {
            if (e.closest("#coreTable,.stats,#candidates")) {
              // 中文策略名和候选化学式均须保持一行。
              const parts = e.matches("#coreTable td,#candidates td") ? [...e.children] : [e];
              return parts.some(part => {
                const range = document.createRange();
                range.selectNodeContents(part);
                return range.getBoundingClientRect().height > 1.5*parseFloat(getComputedStyle(part).lineHeight);
              });
            }
            const style = getComputedStyle(e);
            const height = e.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
            return height > 1.5 * parseFloat(style.lineHeight);
          }).map(e => e.textContent.slice(0,20));
        }""")
        self.assertEqual(wrapped, [])

    def abstract_and_protocol(self, page, width):
        """Match the rendered abstract to the README and locate its evaluation protocol."""
        self.assertEqual(
            page.locator(
                ".hero > .hero-head:first-child + .intro + figure.breakdown:last-child"
            ).count(),
            1,
        )
        self.assertEqual(page.inner_text(".hero-head h1"), "CrystalEditor")
        self.assertEqual(page.locator(".hero-head > h1 + .hero-sub").count(), 1)
        self.assertEqual(
            page.inner_text(".hero-sub"), "物理反馈驱动的大语言模型拓扑晶体设计"
        )
        self.assertEqual(page.locator(".intro > p").count(), 3)
        self.assertEqual(page.locator(".intro > :last-child.links").count(), 1)
        self.assertEqual(page.locator(".intro code").count(), 0)
        paragraphs = page.locator(".intro > .abstract-text")
        self.assertEqual(paragraphs.count(), 3)
        rendered = paragraphs.all_inner_texts()
        readme = (ROOT / "README.md").read_text()
        introduction = readme.split("## Introduction\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(rendered, introduction.strip().replace("**", "").split("\n\n"))
        for phrase, paragraph in (
            ("拓扑晶体的逆向设计", 0),
            ("可执行的离散编辑程序", 1),
            ("240 个母体晶体", 2),
            ("1,000 次正式评估预算", 2),
            ("单轮与多轮编辑的配对实验", 2),
            ("接近热力学稳定性阈值", 2),
        ):
            self.assertIn(phrase, rendered[paragraph])
        self.assertEqual(
            page.locator(".intro strong").all_inner_texts(),
            ["555", "55.5%", "29.10 个百分点"],
        )
        self.assertNotRegex(
            "\n".join(rendered),
            r"v5_react|v4_clean|no_llm_rule|五池共|正式派发封存|29\.10 pp",
        )
        self.assertEqual(
            page.locator(".intro .links a").evaluate_all(
                "items => items.map(a=>[a.hash,a.textContent])"
            ),
            [
                ["#definitions", "指标定义 →"],
                ["#benchmark", "基准对照 →"],
                ["#viewer", "晶胞检视 →"],
            ],
        )
        # 窄屏完整显示摘要，桌面双栏从第一段到导航下沿对齐。
        self.assertTrue(
            paragraphs.evaluate_all("""ps => ps.every(p =>
              p.clientHeight > 0 && p.scrollHeight <= p.clientHeight + 1 &&
              [...p.querySelectorAll("strong")].every(s => s.getClientRects().length === 1)
            )""")
        )
        intro = page.locator(".intro").bounding_box()
        head = page.locator(".hero-head").bounding_box()
        first = paragraphs.first.bounding_box()
        links = page.locator(".intro .links").bounding_box()
        card = page.locator(".breakdown").bounding_box()
        mix = page.locator(".hit-mix").bounding_box()
        bottom = page.locator(".breakdown-bottom").bounding_box()
        gap = bottom["y"] - (mix["y"] + mix["height"])
        self.assertAlmostEqual(
            first["y"] - head["y"] - head["height"], 28 if width > 940 else 24, delta=1
        )
        self.assertTrue(
            page.locator(".class-rows > div").evaluate_all("""rows => {
            const range = document.createRange();
            return rows.length === 3 && rows.every(row => {
              const parts = [...row.children].map(c => {
                range.selectNodeContents(c);
                return range.getBoundingClientRect();
              });
              return parts.length === 3 && parts.every((p,i) =>
                p.height < 1.5 * parseFloat(getComputedStyle(row).lineHeight) &&
                (!i || p.left >= parts[i-1].right));
            });
        }""")
        )
        if width > 940:
            self.assertAlmostEqual(first["y"], card["y"], delta=2)
            self.assertAlmostEqual(
                links["y"] + links["height"], card["y"] + card["height"], delta=2
            )
            self.assertGreaterEqual(card["width"], 340)
            self.assertGreaterEqual(gap, 0)
            self.assertLessEqual(gap, 140)
        else:
            self.assertAlmostEqual(card["x"], intro["x"], delta=1)
            self.assertAlmostEqual(
                card["y"] - links["y"] - links["height"], 24, delta=1
            )
            self.assertAlmostEqual(gap, 24, delta=1)
            self.assertAlmostEqual(
                card["y"] + card["height"] - (bottom["y"] + bottom["height"]),
                page.locator(".breakdown").evaluate(
                    "e=>parseFloat(getComputedStyle(e).paddingBottom)"
                ),
                delta=1,
            )
        protocol = page.locator(".evaluation-protocol")
        self.assertEqual(protocol.count(), 1)
        self.assertEqual(
            page.locator(
                "#overview > .kpi-grid + aside#evaluation-protocol + h2#benchmark"
            ).count(),
            1,
        )
        self.assertEqual(protocol.get_attribute("aria-labelledby"), "protocol-title")
        self.assertEqual(
            protocol.locator("#protocol-title [lang=en]").inner_text(),
            "Evaluation Protocol",
        )
        self.assertEqual(protocol.locator("p").count(), 4)
        text = protocol.inner_text()
        for phrase in (
            "评估协议",
            "CHGNet 0.4.2 软件包",
            "MPtrj 上预训练的 0.3.0 权重",
            "Materials Project（MP）",
            "XBERT",
            "TI/TCI、TSM 和 Trivial",
            "候选名单冻结后，使用 5,000 条参考记录",
            "保存胞的拓扑预测为非平庸",
            "核心命中率以正式评估预算为分母，未通过交付检查的评估仍计入预算",
            "稳定性与拓扑分类均基于代理模型预测",
        ):
            self.assertIn(phrase, text)
        core = readme.split("## Results\n", 1)[1].split("\n## ", 1)[0]
        for phrase in (
            "代理评估",
            "chgnet==0.4.2",
            "CHGNet 0.3.0 权重",
            "固定的 Materials Project（MP）相图",
            "XBERT",
            "拓扑三分类",
            "冻结后使用 5,000 条参考记录核验新颖性",
        ):
            self.assertIn(phrase, core)

    def curve_axis(self, page, selector, field):
        """Check tick clearance and the common 1,000-count scale against actual hits."""
        ticks, left, gap, ends = page.locator(selector).evaluate("""svg => {
          const labels = [...svg.querySelectorAll('text[text-anchor="end"]')]
            .map(t => ({text: t.textContent, box: t.getBoundingClientRect()}))
            .sort((a, b) => b.box.top - a.box.top);
          const grid = [...svg.querySelectorAll("line:not(.boundary)")];
          const origin = grid[0].getBoundingClientRect();
          const height = origin.top - grid.at(-1).getBoundingClientRect().top;
          return [
            labels.map(t => t.text),
            Math.min(...labels.map(t => t.box.left)) - svg.getBoundingClientRect().left,
            origin.left - Math.max(...labels.map(t => t.box.right)),
            [...svg.querySelectorAll("circle")].map(c => {
              const r = c.getBoundingClientRect();
              return [c.dataset.arm, (origin.top - (r.top + r.bottom) / 2) / height];
            })
          ];
        }""")
        self.assertEqual(ticks, ["0", "200", "400", "600", "800", "1,000"])
        self.assertGreaterEqual(left, 0)
        self.assertGreater(gap, 0)
        self.assertEqual(len(ends), 3)
        # 用端点在网格中的相对高度核对命中率，防止只改刻度文字。
        for arm, fraction in ends:
            hits = self.off_rates["all", arm][field]
            self.assertAlmostEqual(fraction, hits / 1000, delta=0.0001)

    def overview(self, page, width):
        """Check fonts, navigation, topology classes, indicators and benchmark panels at the rendered width."""
        self.assertEqual(page.locator("#toggle").is_visible(), width <= 760)
        self.assertEqual(page.locator("#nav").is_visible(), width > 760)
        fonts = page.evaluate("""() => [...document.fonts]
          .filter(f => f.status === "loaded").map(f => f.family)""")
        self.assertTrue({"Lora", "Poppins"} <= set(fonts))
        self.definition_cards(page)
        self.assertEqual(page.locator("figure.breakdown p").count(), 0)
        self.assertEqual(
            page.locator(
                "figure.breakdown > .breakdown-bottom:last-child > .class-rows:last-child"
            ).count(),
            1,
        )
        row = self.final
        self.assertEqual(page.title(), "CrystalEditor · 大语言模型闭环晶体编辑")
        self.abstract_and_protocol(page, width)
        self.assertEqual(
            page.inner_text(".class-label"), "全部 1,000 个评估结构的保存胞分类"
        )
        self.assertIn(
            "去污染独立验证集（257 条）", page.inner_text("#overview .callout")
        )
        self.assertEqual(
            page.locator("#overview h2").all_text_contents(),
            [
                "基准对照与热力学分布",
                "统一评估指标与物理判据",
                "候选结构检索与三维晶胞检视",
            ],
        )
        self.assertEqual(page.inner_text(".breakdown-total strong"), str(row["T"]))
        self.assertEqual(page.inner_text(".breakdown-total > span"), f"/ {row['F']:,}")
        self.assertEqual(page.inner_text(".breakdown figcaption small"), "55.5%")
        self.assertEqual(
            page.locator(".kpi-grid b").all_text_contents(),
            [str(row[k]) for k in ("E", "T", "deep_T", "I", "TI_fill")] + ["540"],
        )
        self.assertEqual(
            page.inner_text(".kpi-grid article:nth-child(2) small"), "核心指标"
        )
        self.assertEqual(page.locator(".defs article:nth-child(2).def-core").count(), 1)
        columns = page.evaluate("""() => [".kpi-grid",".result-pair",".defs"].map(sel =>
          getComputedStyle(document.querySelector(sel)).gridTemplateColumns.split(" ").length)""")
        self.assertEqual(
            columns,
            [
                3 if width > 980 else 2 if width > 640 else 1,
                2 if width > 980 else 1,
                2 if width > 920 else 1,
            ],
        )
        counts = [156, 633, 211]
        self.assertEqual(
            page.locator(".class-rows > div").all_text_contents(),
            [
                f"{k}{n}（{n / row['F']:.1%}）严格命中 {t}"
                for k, n, t in zip(
                    ("TI/TCI", "TSM", "Trivial（平庸）"),
                    counts,
                    (104, 451, 0),
                    strict=True,
                )
            ],
        )
        widths = page.locator(".composition i").evaluate_all(
            """bars => bars.map(b => b.getBoundingClientRect().width /
              bars.reduce((sum,el) => sum+el.getBoundingClientRect().width,0))"""
        )
        for actual, count in zip(widths, counts, strict=True):
            self.assertAlmostEqual(actual, count / row["F"], delta=0.0001)
        self.assertEqual(
            page.locator("#deliveryStats td").all_text_contents(),
            [
                "1,000 / 1,000",
                "980 / 1,000",
                "997 有效交付中 978",
                "734 / 1,000 有效交付中 718",
                "555 / 1,000（55.5%）",
            ],
        )
        self.assertEqual(
            page.locator("#energyStats td").all_text_contents(),
            [
                "330 / 1,000",
                "-22.50",
                "734 / 1,000",
                "-12.76",
                "1,000 / 1,000",
                "36.40",
                "-430.51",
                "+21.67",
            ],
        )
        headers = page.locator("#coreTable thead th").all_text_contents()
        self.assertEqual(len(headers), 8)
        self.assertEqual(headers[1].replace(" ", ""), "正式评估/预算")
        self.assertEqual(headers[-1], "模型费用（美元/千次评估）")
        # 窄屏允许置信区间整体换行，左括号须与公式同行。
        self.assertTrue(
            page.locator(".benchmark .interval").evaluate("""e => {
          const r = document.createRange();
          r.selectNodeContents(e.firstChild);
          const mark = r.getBoundingClientRect();
          const formula = e.querySelector(".math").getClientRects()[0];
          return mark.right <= formula.left + 1 && mark.bottom >= formula.top;
        }""")
        )
        self.assertEqual(page.locator("#cumulative .boundary").count(), 4)
        names = ("v5_react", "no_llm_rule", "no_llm_open")
        for field in ("T", "deep_T", "I"):
            button = page.locator(f'button[data-metric="{field}"]')
            button.click()
            self.assertEqual(button.get_attribute("aria-pressed"), "true")
            self.curve_axis(page, "#cumulative", field)
            expected = [self.off_rates["all", name][field] for name in names]
            self.assertEqual(
                page.locator(".curve-legend b").all_text_contents(),
                list(map(str, expected)),
            )
            paths = page.locator("#cumulative path").evaluate_all("""els => els.map(e => {
              const r = e.getBBox(), s = e.ownerSVGElement.viewBox.baseVal;
              const end = e.getPointAtLength(e.getTotalLength());
              return [e.dataset.arm, e.getAttribute("d").split("V").length-1,
                r.x>=0 && r.y>=0 && r.x+r.width<=s.width && r.y+r.height<=s.height &&
                Math.abs(end.x-r.x-r.width)<0.1 && Math.abs(end.y-r.y)<0.1];
            })""")
            self.assertEqual(
                paths, [[arm, n, True] for arm, n in zip(names, expected, strict=True)]
            )
        page.click('.intro a[href="#viewer"]')
        self.arrived(page, "viewer")

    def arrived(self, page, ident):
        """Wait for smooth scrolling to finish before testing the next interaction."""
        page.wait_for_function(
            """id => {
          const y = document.getElementById(id).getBoundingClientRect().top;
          return location.hash === "#"+id && !document.getElementById("overview").hidden &&
            y >= document.querySelector("header").getBoundingClientRect().bottom-1 &&
            Math.abs(y-parseFloat(getComputedStyle(document.getElementById(id)).scrollMarginTop))<=1;
        }""",
            arg=ident,
        )
        self.assertEqual(
            page.locator('[aria-current="page"]').get_attribute("data-view"), "overview"
        )
        self.fit(page)

    def ladders(self, page):
        """Cross-check all ten comparisons and the independent cumulative chart."""
        self.assertEqual(page.inner_text("#experiments h1"), "实验对比")
        self.assertEqual(page.locator(".comparison-visuals").count(), 2)
        self.assertEqual(
            page.locator(".counts strong").all_text_contents(),
            ["+37.20 pp", "+29.10 pp", "81 vs 3"],
        )
        self.assertEqual(page.locator(".split-tables table").count(), 2)
        for ident in ("poolOverview", "repair", "evolution"):
            self.assertTrue(
                page.locator("#" + ident).evaluate(
                    "t=>t.parentElement.scrollWidth<=t.parentElement.clientWidth+1"
                )
            )
        self.assertEqual(
            page.locator("#repair td:last-child").all_text_contents(),
            ["21.0×", "46.3×"],
        )
        self.assertEqual(
            page.locator("#evolution td:last-child").all_text_contents(),
            ["11.46%", "17.71%", "20.83%", "25.31% → 30.56%", "55.5%"],
        )
        combos = page.evaluate("""() => {
          const data=[];
          for (const scope of groupScope.children) {
            scope.click();
            for (const btn of groupMetric.children) {
              btn.click();
              const bars = [...armBars.querySelectorAll("[data-group]:not([hidden]) .rung")].map(r => {
                const [label,area,percent,counts]=r.children;
                const boxes=[...r.children].map(x=>x.getBoundingClientRect());
                const overlap=boxes.some((a,i)=>boxes.slice(i+1).some(b=>
                  a.left<b.right && b.left<a.right && a.top<b.bottom && b.top<a.bottom));
                const fraction=area.firstElementChild.getBoundingClientRect().width/
                               area.getBoundingClientRect().width;
                return [r.classList[1],label.textContent,counts.textContent,
                        percent.textContent,fraction,overlap];
              });
              data.push([scope.dataset.range,btn.dataset.field,bars,groupSummary.textContent,
                         scope.ariaPressed,btn.ariaPressed]);
            }
          }
          return data;
        }""")
        self.assertEqual(len(combos), 10)
        self.assertEqual(
            {(scope, field) for scope, field, *_ in combos},
            {
                (s, f)
                for s in ("all", "pool3")
                for f in ("T", "deep_T", "I", "TI_fill", "K")
            },
        )
        for scope, field, bars, note, active, selected in combos:
            self.assertEqual((active, selected), ("true", "true"))
            self.assertEqual(
                [r[0] for r in bars],
                [arm for pool, arm in self.off_rates if pool == scope],
            )
            for arm, label, counts, percent, fraction, overlap in bars:
                self.assertEqual(label, NAMES[arm])
                row = self.off_rates[scope, arm]
                self.assertEqual(counts, f"{row[field]} / {row['budget']:,}")
                self.assertEqual(percent, f"{row[field] / row['budget']:.1%}")
                self.assertAlmostEqual(
                    fraction, row[field] / row["budget"], delta=0.001
                )
                self.assertFalse(overlap)
            base = "no_llm_rule" if scope == "all" else "v4_clean"
            gain = (
                self.off_rates[scope, "v5_react"][field]
                - self.off_rates[scope, base][field]
            )
            self.assertIn(f"多得到 {gain} 个" if gain else "均得到 25 个", note)
            self.assertNotRegex(note, INTERNAL_TERMS)
        for field in ("T", "deep_T", "I"):
            button = page.locator(f'[data-curve="{field}"]')
            button.click()
            self.assertEqual(button.get_attribute("aria-pressed"), "true")
            self.curve_axis(page, "#experimentCurve", field)
            # 两页曲线共用席位序列，切换实验页时不能覆盖主页当前指标。
            self.assertEqual(
                page.get_attribute('[data-metric="I"]', "aria-pressed"), "true"
            )
            chart = page.locator("#experimentCurve path").evaluate_all(
                """ps=>ps.map(p=>[p.dataset.arm,p.getAttribute("d").split("V").length-1])"""
            )
            expected = [
                [arm, self.off_rates["all", arm][field]]
                for arm in ("v5_react", "no_llm_rule", "no_llm_open")
            ]
            self.assertEqual(chart, expected)
            self.assertEqual(
                page.locator(".experiment-key b").all_text_contents(),
                [str(n) for _, n in expected],
            )
        for name, tables in (
            ("summary", {"poolOverview": 4}),
            ("endpoints", {"pairTable": 8}),
            ("parts", {"energy": 2, "sourceTable": 6}),
        ):
            page.click(f'#pairMode [data-pair="{name}"]')
            self.assertEqual(page.locator("[data-review]:visible").count(), 1)
            for table_id, count in tables.items():
                rows = page.locator(
                    f'[data-review="{name}"]:visible #{table_id} tbody tr'
                )
                self.assertEqual(rows.count(), count)
            self.reader_text(page)
            self.check_layout(page)
        self.assertEqual(
            page.locator("#poolOverview tbody td:nth-child(4)").all_text_contents(),
            ["17.0%", "29.0%", "50.5%", "68.0%"],
        )
        self.assertEqual(
            page.locator("#sourceTable tbody td:nth-child(6)").all_text_contents()[1:5],
            ["+32", "+2", "-2", "+39"],
        )

    def probability(self, displayed, expected):
        """Reconcile the visible rounded probability with the exact paired test."""
        if expected < 0.001:
            self.assertEqual(displayed, f"{expected:.2e}".replace("e-0", "e-"))
            self.assertGreater(float(displayed), 0)
        else:
            self.assertEqual(displayed, table_probability(expected))
        self.assertTrue(isclose(float(displayed), expected, rel_tol=0.005))

    def core_table(self, page, width):
        """Compare the three five-pool strategies against the post-seal results."""
        actual = page.locator("#coreTable tbody tr").evaluate_all("""rows => rows.map(
          r => [...r.cells].map(x => x.textContent)
        )""")
        names = ("no_llm_open", "no_llm_rule", "v5_react")
        self.assertEqual([cells[0] for cells in actual], [NAMES[arm] for arm in names])
        for arm, cells in zip(names, actual, strict=True):
            row = self.off_rates["all", arm]
            self.assertEqual(
                cells[1:],
                [
                    f"{row['F']:,} / {row['budget']:,}",
                    str(row["E"]),
                    f"{row['T']}（{row['T'] / row['budget']:.1%}）",
                    *[str(row[k]) for k in ("deep_T", "I", "TI_fill")],
                    "14.98" if arm == "v5_react" else "0.00",
                ],
            )
        if width >= 1024:
            self.assertTrue(
                page.locator("#coreTable").evaluate(
                    "e => e.clientWidth <= e.parentElement.clientWidth"
                )
            )

    def controls(self, page):
        """Exercise control filters and their displayed denominators."""
        combos = page.evaluate("""() => {
          const data=[];
          const values=id=>[...id.querySelectorAll('tbody tr')].map(r=>
              [...r.cells].map(c=>c.querySelector("[data-value]")?.dataset.value || c.textContent));
          for (const s of offscope.options) for (const f of offfield.options) {
            for (const opt of [s,f]) {
              opt.selected=true;
              opt.parentElement.dispatchEvent(new Event('change'));
            }
            data.push([s.value,f.value,values(offrates),values(offpairs)]);
          }
          return data;
        }""")
        self.assertEqual(len(combos), 60)
        self.assertEqual(page.locator("#offrates .baseline").count(), 2)
        self.assertEqual(page.inner_text("#offrates .current .pill-yes"), "闭环编辑")
        self.assertEqual(
            page.locator("#offrates th").all_text_contents()[3:5],
            ["正式评估 F", "实际产率"],
        )
        self.assertEqual(
            page.locator("#offpairs th").all_text_contents()[6:9],
            ["实际产率差 / pp", "实际产率差 95% CI", "实际产率差 p"],
        )
        self.assertEqual(page.locator("#offsummary .current").count(), 6)
        self.assertEqual(page.locator("#offsummary .baseline").count(), 12)
        for scope, field, rates, pairs in combos:
            self.assertEqual(len(rates), 4 if scope == "pool3" else 3)
            self.assertEqual(len(pairs), 6 if scope == "pool3" else 3)
            for displayed, row in zip(
                rates,
                (r for (p, _), r in self.off_rates.items() if p == scope),
                strict=True,
            ):
                self.assertEqual(displayed[0], NAMES[row["arm"]])
                self.assertEqual(displayed[1], f"{row[field]} / {row['budget']}")
                self.assertAlmostEqual(
                    float(displayed[2][:-1]),
                    100 * row[field] / row["budget"],
                    delta=0.0501,
                )
                self.assertEqual(int(displayed[3]), row["F"])
                self.assertAlmostEqual(
                    float(displayed[4][:-1]), 100 * row[field] / row["F"], delta=0.0501
                )
            for displayed, pair in zip(
                pairs, self.off_pairs[scope, field], strict=True
            ):
                self.assertEqual(
                    displayed[:2], [NAMES[pair["left"]], NAMES[pair["right"]]]
                )
                self.assertAlmostEqual(
                    float(displayed[2]), pair["delta_pp"], delta=0.00501
                )
                self.probability(displayed[4], pair["p"])
                self.assertAlmostEqual(
                    float(displayed[6]), pair["actual_delta_pp"], delta=0.00501
                )
                self.probability(displayed[8], pair["actual_p"])
                if scope == "all":
                    self.probability(displayed[-1], pair["pool_p"])
            self.assertNotRegex(str(rates + pairs), "NaN|undefined|Infinity")
        self.fit(page)

    def fit(self, page):
        """Check that the document fits the viewport."""
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth<=innerWidth"),
            page.evaluate(
                "[location.hash,innerWidth,document.documentElement.scrollWidth]"
            ),
        )

    def navigate(self, page, view):
        """Navigate to a view and verify its active state."""
        if page.locator("#toggle").is_visible():
            page.click("#toggle")
        page.click(f'[data-view="{view}"]')
        page.wait_for_function(
            "id=>document.querySelector('main>section:not([hidden])').id===id", arg=view
        )
        self.assertEqual(page.locator("main>section:visible").count(), 1)
        self.assertEqual(
            page.locator('[aria-current="page"]').get_attribute("data-view"), view
        )
        self.assertEqual(page.evaluate("location.hash"), "#" + view)
        page.evaluate("document.querySelectorAll('details').forEach(d=>d.open=true)")
        self.fit(page)

    def figures(self, page, names):
        """Check visible SVG labels for collisions and clipping."""
        for name in names:
            xml = (ROOT / f"assets/{name}.svg").read_text()
            self.assertNotRegex(xml, INTERNAL_TERMS)
            self.assertNotRegex(xml, EXCLUDED_CLAIMS)
            self.assertEqual(page.evaluate(CHECK_FIGURE, [xml, name]), [], name)

    def simulation(self, page):
        """Exercise the replay controls and verify the resulting values."""
        values = page.evaluate("""() => {
          const result=[];
          for(const s of scope.options) for(const e of endpoint.options) for(const m of estimate.options) {
            for(const opt of [s,e,m]) {opt.selected=true;opt.parentElement.dispatchEvent(new Event('change'));}
            result.push([s.value,e.value,m.value,[...sim.tBodies[0].rows].map(tr=>
              [tr.dataset.rule, tr.cells[0].textContent,tr.cells[8].textContent])]);
          }
          return result;
        }""")
        self.assertEqual(len(values), 36)
        for scope, endpoint, mode, rows in values:
            self.assertEqual(len(rows), 8)
            self.assertEqual({row[0] for row in rows}, REPLAY_NAMES.keys())
            for rule, label, displayed in rows:
                self.assertEqual(label, REPLAY_NAMES[rule])
                s = self.science[scope, rule, endpoint]
                wanted = s["discount"] / s["F"] * 100 if mode == "discount" else s[mode]
                self.assertAlmostEqual(float(displayed[:-1]), wanted, delta=0.00501)
        for scope, price in (("final", "23.47"), ("pool3", "19.59")):
            page.select_option("#scope", scope)
            row = page.locator("#sim .highlight td").all_text_contents()
            self.assertEqual(row[5], price)
            if scope == "final":
                self.assertEqual(row[4], "11.37")
        self.fit(page)

    def physical_panels(self, page):
        """Check physical distributions, every species count and exact viewer filters."""
        rows = [
            r
            for r in self.records.values()
            if r["stage"] == "终轮" and r["arm"] == "v5_react"
        ]
        self.assertEqual(page.inner_text("#physics h1"), "理化特征")
        self.assertEqual(page.locator(".diagnosis > figure.panel").count(), 4)
        self.assertEqual(page.locator(".diagnosis .equation").count(), 4)
        gap = page.get_attribute("#gap-score .equation", "data-tex")
        self.assertIn(r"\forall\tau:\ n_e(\tau)\in2\mathbb Z", gap)
        self.assertIn(r"\exists\tau:\ n_e(\tau)\in\mathcal F(g_\tau)", gap)
        self.assertIn("空间群 220 的四电子填充", page.inner_text("#purging"))
        self.assertIn(
            "单策略独立竞争保留 70 个，同组联合竞争保留 69 个",
            page.inner_text("#robustness p"),
        )
        self.assertIn("9.2% 的末态（92/1,000）", page.inner_text("#matrix + p"))
        self.assertEqual(page.locator("#audit tbody tr").count(), 5)
        self.assertEqual(page.locator("#purge tbody tr").count(), 3)
        self.assertEqual(
            page.locator("#depthTable tbody tr").last.locator("td").all_text_contents(),
            ["全部", "555", "451", "104", "103", "552", "540", "213", "69"],
        )
        for selector, counts in (
            ("gapScores", [82, 4, 6, 11]),
            ("volumes", [5, 111, 247, 287, 142, 208]),
            ("funnel", [1000, 980, 718, 555, 540, 234, 213, 70]),
        ):
            total = 103 if selector == "gapScores" else 1000
            bars = page.locator(f"#{selector} .measure").evaluate_all("""bars => bars.map(bar => {
              const [,area,count,pct] = bar.children;
              return [count.textContent, pct.textContent,
                area.firstChild.getBoundingClientRect().width/area.getBoundingClientRect().width];
            })""")
            for (count, percent, fraction), n in zip(bars, counts, strict=True):
                self.assertEqual(count, f"{n:,}")
                self.assertEqual(percent, f"{n / total:.1%}")
                self.assertAlmostEqual(fraction, n / total, delta=0.001)
        self.assertEqual(
            page.locator("#matrix thead th").all_text_contents(),
            ["原胞", "TI/TCI", "TSM", "Trivial"],
        )
        matrix = page.locator("#matrix tbody tr").evaluate_all(
            "rs=>rs.map(r=>[...r.cells].slice(1).map(c=>Number(c.textContent)))"
        )
        self.assertEqual(matrix, [[145, 5, 5], [27, 571, 36], [6, 13, 192]])
        self.assertEqual(sum(map(sum, matrix)), 1000)
        counts = Counter(el for row in rows for el in set(row["final"][1]))
        buttons = page.locator("#elementGrid button")
        self.assertEqual(buttons.count(), 61)
        self.assertEqual(
            buttons.evaluate_all("""bs=>bs.map(b=>[b.dataset.element,
                b.querySelector("strong").textContent, Number(b.querySelector("span").textContent)])"""),
            [
                [el, el, n]
                for el, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))
            ],
        )
        for i, (element, count) in enumerate((("Sn", 165), ("O", 97), ("In", 140))):
            if i:
                self.navigate(page, "physics")
            expected = [r for r in rows if element in r["final"][1]]
            self.assertEqual(len(expected), count)
            page.click(f'#elementGrid [data-element="{element}"]')
            self.arrived(page, "viewer")
            self.assertEqual(page.input_value("#run"), "v5_react")
            for control in ("cls", "flag", "query", "sort"):
                self.assertEqual(page.input_value("#" + control), "")
            self.assertEqual(page.text_content("#elementChip"), f"元素：{element} ×")
            self.candidate_page(page, expected)
            self.assertEqual(self.selected_candidate(page), expected[0])
            # 跨页逐条核对结构号，防止 O 与 Co、Mo 等部分字符串误匹配。
            ids = page.evaluate("""() => {
              const ids=[];
              do {
                ids.push(...[...document.querySelectorAll("#candidates tbody tr")].map(r=>r.dataset.record));
                if (nextPage.disabled) return ids;
                nextPage.click();
              } while (ids.length < 1500);
            }""")
            self.assertEqual(ids, [r["id"] for r in expected])
            page.click("#elementChip" if element == "In" else "#reset")
            self.assertEqual(page.locator("#elementChip").count(), 0)
            self.candidate_page(page, rows)
            self.assertEqual(self.selected_candidate(page), rows[0])

    def selected_candidate(self, page):
        """Ensure the unique highlighted row, its button and the cell panel agree."""
        row = page.locator("#candidates tbody tr.current")
        self.assertEqual(row.count(), 1)
        record = self.records[row.get_attribute("data-record")]
        self.assertEqual(row.locator("button").get_attribute("aria-pressed"), "true")
        self.assertEqual(page.text_content("#formula"), record["final_formula"])
        self.assertEqual(page.get_attribute("#detail", "data-record"), record["id"])
        self.assertIn(record_label(record), page.text_content("#detail"))
        self.assertNotRegex(page.inner_text("#inspector"), INTERNAL_TERMS)
        return record

    def candidate_page(self, page, records, number=1):
        """Check pagination and source order independently of the JS implementation."""
        start = (number - 1) * 8
        group = records[start : start + 8]
        total = len(records)
        self.assertEqual(
            page.locator("#candidates tbody tr").evaluate_all(
                "rs=>rs.map(r=>r.dataset.record)"
            ),
            [r["id"] for r in group],
        )
        self.assertEqual(
            page.locator("#candidates tbody td:nth-child(2)").all_text_contents(),
            [record_label(r) for r in group],
        )
        self.assertEqual(
            page.text_content("#found"),
            f"第 {start + 1}–{start + len(group)} 条，共 {total:,} 条",
        )
        self.assertEqual(
            page.text_content("#pageNumber"), f"{number} / {(total + 7) // 8}"
        )
        self.assertEqual(page.is_disabled("#prevPage"), number == 1)
        self.assertEqual(page.is_disabled("#nextPage"), start + 8 >= total)

    def candidate_csv(self, page, records):
        """Compare every CSV column, including flags absent from earlier experiments."""
        with page.expect_download() as captured:
            page.click("#exportCsv")
        download = captured.value
        self.assertEqual(download.suggested_filename, "CrystalEditor-candidates.csv")
        with download.path().open(encoding="utf-8-sig", newline="") as stream:
            exported = list(csv.DictReader(stream))
        fields = ("id", "final_formula", "stage", "arm", "pool", "root", "sg", "saved")
        flags = ("E", "T", "T_fresh", "deep", "I", "TI_fill", "Qrob", "K")
        self.assertEqual(len(exported), len(records))
        for line, record in zip(exported, records, strict=True):
            expected = {key: str(record[key]) for key in fields}
            for key in flags:
                value = record[key]
                expected[key] = "" if value is None else str(int(value))
            for column, key, scale in (
                ("ed_meV_atom", "ed", 1000),
                ("fmax_eV_A", "fmax", 1),
                ("moment_mu_B", "moment", 1),
            ):
                self.assertEqual(float(line.pop(column)), record[key] * scale)
            self.assertEqual(line, expected, record["id"])

    def candidate_filters(self, page):
        """Exercise filters, sorting, keyboard selection, empty results and CSV export."""
        rows = list(self.records.values())
        core = [r for r in rows if r["stage"] == "终轮" and r["arm"] == "v5_react"]
        self.assertEqual(len({record_label(r) for r in rows}), len(rows))
        self.assertEqual(len(core), 1000)
        self.assertEqual(page.locator("#choice").count(), 0)
        self.assertEqual(page.locator("#candidates th").count(), 9)
        self.assertEqual(page.input_value("#run"), "v5_react")
        self.candidate_page(page, core)
        self.assertEqual(self.selected_candidate(page), core[0])
        page.click("#nextPage")
        self.candidate_page(page, core, 2)
        page.click("#prevPage")
        self.candidate_page(page, core)
        first_page = page.locator("#candidates tbody tr")
        first_page.nth(1).locator("td").nth(1).click()
        self.assertEqual(self.selected_candidate(page), core[1])
        first_page.nth(2).locator("button").press("Enter")
        self.assertEqual(self.selected_candidate(page), core[2])
        for run, count in (
            ("v4_clean", 200),
            ("阶段 2", 200),
            ("v4 新面板", 96),
            ("", 1496),
        ):
            page.select_option("#run", run)
            group = [
                r
                for r in rows
                if not run or (r["arm"] if r["stage"] == "终轮" else r["stage"]) == run
            ]
            self.assertEqual(len(group), count)
            self.candidate_page(page, group)
        self.candidate_csv(page, rows)
        page.fill("#query", "pool3")
        self.candidate_page(page, [r for r in rows if r["pool"] == "pool3"])
        page.fill("#query", "第 3 组")
        self.candidate_page(page, [r for r in rows if r["pool"] == "pool3"])
        page.click("#reset")
        for key in ("T", "deep", "I", "TI_fill", "Qrob", "K", "T_fresh"):
            page.select_option("#flag", key)
            self.candidate_page(page, [r for r in core if r[key]])
        page.select_option("#flag", "")
        for cls, count in (("trivial", 211), ("TSM", 633), ("TI_or_TCI", 156)):
            page.select_option("#cls", cls)
            group = [r for r in core if r["saved"] == cls]
            self.assertEqual(len(group), count)
            self.candidate_page(page, group)
            label = {"trivial": "Trivial", "TSM": "TSM", "TI_or_TCI": "TI/TCI"}[cls]
            self.assertEqual(
                first_page.first.locator("td").nth(4).text_content(), label
            )
            self.assertIn(
                "保存胞、原胞、惯用胞　" + label, page.text_content("#ancestry")
            )
        page.select_option("#flag", "T")
        strict = [r for r in group if r["T"]]
        self.assertEqual(len(strict), 104)
        self.candidate_page(page, strict)
        page.select_option("#flag", "")
        for key in ("moment", "fmax", "ed"):
            page.select_option("#sort", key)
            ordered = sorted(group, key=lambda r: r[key])
            self.candidate_page(page, ordered)
            cells = first_page.first.locator("td").all_text_contents()
            r = ordered[0]
            self.assertEqual(
                cells[:6],
                [
                    r["final_formula"],
                    record_label(r),
                    r["root"],
                    str(r["sg"]),
                    "TI/TCI",
                    f"{r['ed'] * 1000:+.2f}",
                ],
            )
            for k, text in zip(("fmax", "moment"), cells[6:8], strict=True):
                self.assertEqual(
                    text, "< 0.0001" if 0 < r[k] < 0.00005 else f"{r[k]:.4f}"
                )
        page.click("#nextPage")
        self.candidate_page(page, ordered, 2)
        # 从第 2 页下载也必须包含全部匹配项，并保持排序和未舍入的物理量。
        self.candidate_csv(page, ordered)
        page.click("#reset")
        for query, key in (
            ("p30075", "root"),
            ("SiGe7Te16", "final_formula"),
            (core[0]["id"], "id"),
        ):
            page.fill("#query", query)
            self.candidate_page(page, [r for r in core if r[key] == query])
        page.fill("#query", record_label(core[0]))
        self.candidate_page(page, [core[0]])
        page.fill("#query", "空间群 164")
        self.candidate_page(page, [r for r in core if r["sg"] == 164])
        page.fill("#query", "no-such-crystal")
        self.assertTrue(page.is_hidden("#inspector"))
        self.assertTrue(page.is_visible("#empty"))
        self.assertTrue(page.is_disabled("#exportCsv"))
        self.assertEqual(first_page.count(), 0)
        page.click("#reset")
        self.candidate_page(page, core)
        self.assertEqual(self.selected_candidate(page), core[0])
        # 留下互斥条件，验证跨页选中会清除整组筛选。
        page.select_option("#run", "v4_clean")
        page.select_option("#cls", "trivial")
        page.select_option("#flag", "I")
        page.select_option("#sort", "moment")
        page.fill("#query", "no-such-crystal")

    def verify_cif(self, download, name, matrix, species, xyz):
        """Check P1, six cell parameters and every fractional site in a downloaded CIF."""
        self.assertEqual(download.suggested_filename, name + ".cif")
        lines = download.path().read_text().splitlines()
        self.assertEqual(lines[0], "data_" + name)
        self.assertIn("_symmetry_space_group_name_H-M 'P 1'", lines)
        self.assertIn("_symmetry_Int_Tables_number 1", lines)
        self.assertIn("'x,y,z'", lines)
        params = dict(line.split() for line in lines if line.startswith("_cell_"))
        lengths = [hypot(*v) for v in matrix]
        for axis, length in zip("abc", lengths, strict=True):
            self.assertAlmostEqual(
                float(params["_cell_length_" + axis]), length, places=9
            )
        # 用余弦定理由向量端点距离独立复核 α、β、γ 的顺序。
        for angle, i, j in (("alpha", 1, 2), ("beta", 2, 0), ("gamma", 0, 1)):
            a, b = lengths[i], lengths[j]
            cosine = (a * a + b * b - dist(matrix[i], matrix[j]) ** 2) / (2 * a * b)
            self.assertAlmostEqual(
                float(params["_cell_angle_" + angle]), degrees(acos(cosine)), places=8
            )
        start = lines.index("_atom_site_label")
        self.assertEqual(
            lines[start : start + 6],
            [
                "_atom_site_" + f
                for f in (
                    "label",
                    "type_symbol",
                    "fract_x",
                    "fract_y",
                    "fract_z",
                    "occupancy",
                )
            ],
        )
        atoms = lines[start + 6 :]
        self.assertEqual(len(atoms), len(species))
        for i, (line, symbol, point) in enumerate(
            zip(atoms, species, xyz, strict=True), 1
        ):
            site = line.split()
            self.assertEqual(site[:2], [symbol + str(i), symbol])
            self.assertEqual(float(site[-1]), 1.0)
            for value, expected in zip(site[2:-1], point, strict=True):
                self.assertAlmostEqual(float(value), expected, places=10)

    def viewer(self, page):
        """Follow a parent from a filtered row, rotate the model and check downloads."""
        self.assertEqual(
            page.locator("#formula").evaluate(
                """node=>{
                  const s=getComputedStyle(node);
                  return [s.fontSize, s.marginTop, s.marginBottom];
                }"""
            ),
            ["22px" if page.viewport_size["width"] <= 370 else "29px", "0px", "0px"],
        )
        page.fill("#query", "Sn5Ge3Te16")
        self.assertIn("F5", page.text_content("#trace"))
        child = self.selected_candidate(page)
        page.click("#parent")
        self.assertEqual(self.selected_candidate(page)["id"], child["parent"])
        page.select_option("#run", "v5_react")
        page.select_option("#flag", "T_fresh")
        self.assertEqual(page.locator('#facts [data-flag="T_fresh"]').count(), 1)
        page.select_option("#flag", "branch")
        page.fill("#query", "p30075")
        self.assertIn("p30075", page.text_content("#detail"))
        first = self.selected_candidate(page)
        page.locator('#family button[aria-pressed="false"]').first.click()
        self.assertNotEqual(first["id"], self.selected_candidate(page)["id"])
        self.assertIn("p30075", page.text_content("#detail"))
        page.select_option("#flag", "Qrob")
        self.assertEqual(page.locator('#facts [data-flag="Qrob"]').count(), 1)
        page.click("#reset")
        page.fill("#query", "SiGe7Te16")
        record = self.selected_candidate(page)
        self.assertEqual(record["final_formula"], "SiGe7Te16")
        self.assertIn("第 2 组", page.text_content("#detail"))
        quote = page.locator('#trace q[lang="en"]')
        self.assertEqual(quote.text_content(), record["why"])
        self.assertEqual(quote.evaluate("e => getComputedStyle(e).fontStyle"), "italic")
        for key in ("root", "raw", "final"):
            page.click(f'[data-cell="{key}"]')
            matrix, species, xyz = (
                self.roots[record["root"]] if key == "root" else record[key]
            )
            self.assertEqual(page.locator("#coords tbody tr").count(), len(species))
            self.assertEqual(page.locator("#lattice tbody tr").count(), 3)
            self.assertEqual(
                page.locator("#coords tbody tr")
                .first.locator("td")
                .all_text_contents(),
                ["0 " + species[0], *[f"{v:.6f}" for v in xyz[0]]],
            )
            with page.expect_download() as captured:
                page.click("#downloadCif")
            self.verify_cif(
                captured.value, record["id"] + "-" + key, matrix, species, xyz
            )
            with page.expect_download() as captured:
                page.click("#download")
            download = captured.value
            self.assertEqual(
                download.suggested_filename, record["id"] + "-" + key + ".json"
            )
            obj = json.loads(download.path().read_text())
            self.assertEqual(obj["cell"], key)
            self.assertEqual(obj["pool"], record["pool"])
            self.assertEqual(
                [
                    obj[k]
                    for k in ("lattice_angstrom", "species", "fractional_coordinates")
                ],
                [matrix, species, xyz],
            )
            self.fit(page)
        page.evaluate("window.initial=model.toDataURL()")
        page.press("#model", "ArrowRight")
        self.assertTrue(page.evaluate("initial!==model.toDataURL()"))
        page.click("#home")
        self.assertTrue(page.evaluate("initial===model.toDataURL()"))

    def check_anchor(self, page, link):
        """Check that a fragment is visible below the sticky navigation bar."""
        page.wait_for_function(
            """hash=>{const el=document.querySelector(hash);
          const b=el.getBoundingClientRect();
          return location.hash===hash && b.height>0 && b.top<innerHeight &&
            b.top>=document.querySelector('header').getBoundingClientRect().bottom-1;}""",
            arg=link,
        )
        self.fit(page)

    def check_width(self, browser, width):
        """Open an isolated offline page and check every report view."""
        errors = []
        page = browser.new_page(
            offline=True,
            viewport={"width": width, "height": 1000 if width > 940 else 844},
            accept_downloads=True,
        )
        page.set_default_timeout(5000)
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on(
            "console",
            lambda msg: errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("requestfailed", lambda req: errors.append(req.url))
        page.on(
            "request",
            lambda req: (
                None
                if req.url.startswith(("file:", "data:", "blob:"))
                else errors.append(req.url)
            ),
        )
        try:
            page.goto(REPORT.as_uri() + "#summary")
            self.assertEqual(page.evaluate("location.hash"), "#overview")
            self.assertTrue(page.is_visible("#overview"))
            self.assertEqual(
                page.locator("#summary, .prospect, .source-links").count(), 0
            )
            page.evaluate("document.fonts.ready")
            self.narrative(page)
            self.assertFalse(page.locator("#reproduce").evaluate("e=>e.open"))
            count, blocks = self.mathematics(page)
            self.assertTrue(
                page.evaluate(
                    "[...document.images].every(e=>e.complete && e.naturalWidth)"
                )
            )
            for view in VIEWS:
                self.navigate(page, view)
                self.check_layout(page)
                self.reader_text(page)
                if view == "overview":
                    self.overview(page, width)
                    self.core_table(page, width)
                    self.candidate_filters(page)
                if view == "method":
                    self.assertEqual(
                        page.evaluate(
                            "document.querySelector('picture img').currentSrc.endsWith('-mobile.svg')"
                        ),
                        width <= 800,
                    )
                    self.assertEqual(page.locator("#flow.panel").count(), 0)
                    self.assertEqual(
                        page.get_attribute("#flow source", "media"),
                        "(max-width: 800px)",
                    )
                    self.assertEqual(page.inner_text("#method h1"), "系统架构")
                    lead = page.inner_text("#method .lead")
                    self.assertIn("大语言模型直接编写晶体编辑程序", lead)
                    self.assertIn("CrystalScout", lead)
                    self.assertEqual(
                        page.text_content("#flow figcaption"),
                        "编辑程序生成、诊断修订与跨轮反馈 每组 48 个母体，三轮分别评估 96 / 52 / 52 次",
                    )
                    self.assertEqual(
                        page.locator("#method h2").all_text_contents(),
                        [
                            "编辑程序与静态诊断",
                            "首稿保护、谱系记忆与预算分配",
                            "搜索阶段的数据隔离与最终评估",
                        ],
                    )
                    self.assertEqual(page.locator(".modules .path").count(), 6)
                    self.assertTrue(
                        page.locator("#flow figcaption").evaluate("""caption => {
                      const r = document.createRange();
                      r.selectNodeContents(caption.firstChild);
                      const title = r.getBoundingClientRect();
                      const note = caption.querySelector("small").getBoundingClientRect();
                      return note.top > title.bottom || note.left > title.right + 8;
                    }""")
                    )
                    self.assertEqual(page.locator(".instrument dt").count(), 4)
                    self.figures(page, ("architecture", "architecture-mobile"))
                elif view == "experiments":
                    self.assertIn("291 个严格命中", page.inner_text("#experiments"))
                    details = page.locator("#experiments details#reproduce")
                    self.assertEqual(
                        details.locator("summary").inner_text(), "离线构建与费用记录"
                    )
                    bills = details.locator("#sources li")
                    ledger = payload("editor")["ledger"]
                    self.assertEqual(
                        bills.evaluate_all("items=>items.map(li=>li.dataset.run)"),
                        [r["run"] for r in ledger],
                    )
                    self.assertEqual(
                        bills.all_text_contents(),
                        [
                            f"{label} · {r['requests']} 次请求 · {r['usd']:.7f} 美元"
                            for label, r in zip(
                                page.locator(
                                    "#ledgerTable tbody td:first-child"
                                ).all_text_contents(),
                                ledger,
                                strict=True,
                            )
                        ],
                    )
                    details.locator("summary").click()
                    self.assertFalse(details.locator("#sources").is_visible())
                    details.locator("summary").click()
                    self.assertTrue(details.locator("#sources").is_visible())
                    self.assertEqual(
                        page.get_attribute("footer a", "href"), "#overview"
                    )
                    self.ladders(page)
                    self.controls(page)
                    self.figures(page, ("pools", "cache", "speed"))
                    self.simulation(page)
                elif view == "physics":
                    self.physical_panels(page)
                    self.viewer(page)
                self.check_layout(page)
                self.mathematics(page)
            # 兼容旧书签，并在减少动态效果时验证从首页跳到检视器的行为。
            page.emulate_media(reduced_motion="reduce")
            page.evaluate("location.hash = '#summary'")
            page.wait_for_function(
                "location.hash === '#overview' && !document.querySelector('#overview').hidden"
            )
            page.click('.intro a[href="#viewer"]')
            self.arrived(page, "viewer")
            page.emulate_media(reduced_motion="no-preference")
            links = page.locator('a[href^="#"]').evaluate_all(
                "els=>[...new Set(els.map(a=>a.hash))]"
            )
            for link in links:
                page.evaluate(
                    "hash=>document.querySelector('a[href=\"'+hash+'\"]').click()", link
                )
                if link == "#viewer":
                    self.arrived(page, "viewer")
                self.check_anchor(page, link)
            # 刷新会收起附录并重新加载字体，配对结果和检视器都须留在导航栏下方。
            page.evaluate(
                """document.querySelectorAll("#experiments details").forEach(d => d.open = true)"""
            )
            for link in ("#paired", "#viewer"):
                page.evaluate("hash => location.hash = hash", link)
                self.check_anchor(page, link)
                page.evaluate("document.fonts.ready")
                page.reload()
                page.evaluate("document.fonts.ready")
                self.check_anchor(page, link)
            self.assertEqual(errors, [])
            print(
                f"Editor offline {width}px: 4 tabs, {len(links)} links, 5 SVG, 61 elements, 10 strategy charts, 3 paired views, {count} formulas ({blocks} display), 60 comparisons, 36 simulations, 8 downloads (2 CSV + 3 CIF + 3 JSON) OK",
                flush=True,
            )
        finally:
            page.close()

    def test_offline_chromium(self):
        """Run all layout and interaction checks in headless Chromium."""
        controls = payload("editor")["controls"]
        self.final = next(
            row
            for row in table("pools")
            if row["arm"] == "v5_react" and row["scope"] == "all"
        )
        self.off_rates = {(r["pool"], r["arm"]): r for r in controls["summary"]}
        self.off_pairs = {}
        for r in controls["pairs"]:
            self.off_pairs.setdefault((r["scope"], r["field"]), []).append(r)
        self.science = {
            (s["scope"], s["rule"], s["field"]): s
            for s in table("editor_v6_science", ROOT)
        }
        data = payload("crystals")
        self.roots = data["roots"]
        self.records = {r["id"]: r for r in data["rows"]}
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for width in WIDTHS:
                    with self.subTest(width=width):
                        self.check_width(browser, width)
                        print(
                            f"{width}px OK: offline, no errors, overflow or SVG collisions",
                            flush=True,
                        )
            finally:
                browser.close()
