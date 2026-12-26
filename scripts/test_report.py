"""Offline regression tests for the Editor report, including local file downloads."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
import unittest
from importlib.util import find_spec
from math import isclose

import html5lib
from playwright.sync_api import sync_playwright

from build_report import SPACE_GROUPS, math_markup, products, table_probability
from editor_data import ROOT, table


# ===========================================================
#                   Report Paths & Viewports
# ===========================================================
REPORT = ROOT / "report.html"
WIDTHS = (1440, 1366, 1280, 1024, 880, 768, 600, 430, 390, 360, 320)
VIEWS = ("overview", "method", "physics", "experiments", "summary")
TITLES = ("结果与指标", "系统架构", "理化特征", "实验对比", "局限与展望")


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

    def test_local_links(self):
        """Resolve every internal link and validate document identifiers."""
        text = REPORT.read_text()
        self.assertNotIn("@@", text)
        self.assertNotIn("$", text)
        self.assertNotIn("\\", text)
        self.assertIn("connect-src 'none'", text)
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
        self.assertEqual(sum(r["T"] for r in seats if r["arm"] == "v5_react"), 555)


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
  const boxes = kind => [...figure.querySelectorAll(kind)].map(e => {
    const r = e.getBoundingClientRect();
    return {label:e.textContent,x:r.left,y:r.top,w:r.width,h:r.height};
  });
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
  figure.remove();
  return failures;
}"""


# ===========================================================
#                  Offline Browser Regression
# ===========================================================
class BrowserTests(unittest.TestCase):
    """Exercise the offline report at desktop and mobile widths."""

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
              const p = h.nextElementSibling;
              if (!p?.matches("p") || prose(p) < 25) failures.push(["lead", h.textContent]);
            }
            if (!i) continue;
            const r = document.createRange();
            r.setStartAfter(headings[i-1]);
            r.setEndBefore(h);
            const between = r.cloneContents();
            const evidence = between.querySelector(
              "table tbody tr,figure img,.equation .katex,.chain button,canvas,.metrics,.rung"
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
                ".defs, .breakdown, .metrics:not(.physical), .metrics.physical, #coreTable, .scope-note",
            ),
            ("method", "#flow, #modules, #isolation"),
            ("physics", "#viewer, #blind, #inspector, #depthTable"),
            (
                "experiments",
                "#scope, #estimate, #endpoint, #offscope, #offfield, #ledger, #offcost, #armCost",
            ),
            ("summary", "#reproduce"),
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
        self.assertEqual(page.locator(".defs article").count(), 10)
        self.assertEqual(page.locator(".defs article .katex-display").count(), 10)
        self.assertEqual(page.locator(".defs article h3 .katex").count(), 10)
        self.assertEqual(page.locator(".rule-block > .equation + p").count(), 4)
        return formulas[:2]

    def check_layout(self, page):
        """Detect clipped paragraphs and overflowing formulas inside the active view."""
        failures = page.evaluate("""() => {
          const view = document.querySelector("main>section:not([hidden])");
          return [...view.querySelectorAll(
            "h1,h2,h3,h4,article,p,figcaption,summary,.intro,.metric,.rung,.legend>div," +
            ".controls,.panel,.examples button,.sample-head,.sample-id,.criteria dl,.equation,.links,.facts"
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
          for (const eq of view.querySelectorAll(".defs .equation")) {
            const rows = eq.querySelectorAll(".katex-mathml mtr");
            if (rows.length && (rows.length !== 2 || !eq.querySelector(".col-align-l")))
              issues.push(eq.dataset.tex);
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
            if (e.closest("#coreTable")) {
              // 总表中文策略名和实验代号各占一行，分别核查实际排版。
              const parts = e.matches("td") ? [...e.children] : [e];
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

    def overview(self, page, width):
        """Check fonts, navigation and the depth partition at the rendered width."""
        self.assertEqual(page.locator("#toggle").is_visible(), width <= 760)
        self.assertEqual(page.locator("#nav").is_visible(), width > 760)
        fonts = page.evaluate("""() => [...document.fonts]
          .filter(f => f.status === "loaded").map(f => f.family)""")
        self.assertTrue({"Lora", "Poppins"} <= set(fonts))
        self.assertEqual(page.locator(".defs .equation .katex").count(), 10)
        row = self.final
        self.assertEqual(
            page.inner_text(".breakdown-total strong"), f"{row['T'] / row['F']:.1%}"
        )
        self.assertEqual(
            page.inner_text(".breakdown-total > span"), f"{row['T']} / {row['F']:,} F"
        )
        self.assertEqual(
            page.locator(".metrics:not(.physical) b").all_text_contents(),
            [str(row[k]) for k in ("E_unique", "T_unique", "T_fresh")],
        )
        own = self.off_rates["all", "v5_react"]
        self.assertEqual(
            page.locator(".physical .metric b").all_text_contents(),
            [str(own[k]) for k in ("I", "TI_fill", "K", "Qrob")] + ["18.3%", "26.4%"],
        )
        counts = [row["deep_T"], row["T"] - row["deep_T"]]
        self.assertEqual(
            page.locator(".legend b").all_text_contents(), list(map(str, counts))
        )
        self.assertEqual(
            page.locator(".legend small").all_text_contents(),
            [f"{n / row['T']:.1%}" for n in counts],
        )
        widths = page.locator(".composition i").evaluate_all(
            """bars => bars.map(b => b.getBoundingClientRect().width /
              b.parentElement.getBoundingClientRect().width)"""
        )
        for actual, count in zip(widths, counts, strict=True):
            self.assertAlmostEqual(actual, count / row["T"], delta=0.0001)

    def ladders(self, page):
        """Verify the published comparison ladders."""
        bars = page.evaluate("""() => [...document.querySelectorAll('.rung')].map(r => {
          const [label,area,percent,counts]=r.children;
          const boxes=[...r.children].map(x=>x.getBoundingClientRect());
          const overlaps=boxes.some((a,i)=>boxes.slice(i+1).some(b=>
            a.left<b.right && b.left<a.right && a.top<b.bottom && b.top<a.bottom));
          const fraction=area.firstElementChild.getBoundingClientRect().width/
                         area.getBoundingClientRect().width;
          return [r.classList[1],counts.textContent,percent.textContent,fraction,overlaps];
        })""")
        self.assertEqual(len(bars), 7)
        for i, (arm, counts, percent, fraction, overlaps) in enumerate(bars):
            row = self.off_rates["all" if i < 3 else "pool3", arm]
            self.assertEqual(counts, f"{row['T']}/{row['budget']}")
            self.assertEqual(percent, f"{row['T'] / row['budget']:.1%}")
            self.assertAlmostEqual(fraction, row["T"] / row["budget"], delta=0.001)
            self.assertFalse(overlaps)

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
          r => [r.querySelector("code").textContent, ...[...r.cells].slice(1).map(x=>x.textContent)]
        )""")
        names = ("no_llm_open", "no_llm_rule", "v5_react")
        self.assertEqual([cells[0] for cells in actual], list(names))
        for arm, cells in zip(names, actual, strict=True):
            row = self.off_rates["all", arm]
            self.assertEqual(
                cells[1:],
                [
                    f"{row['budget']:,}",
                    f"{row['F']:,}",
                    str(row["empty"]),
                    f"{row['T']}（{row['T'] / row['budget']:.1%}）",
                    f"{row['T'] / row['F']:.1%}",
                    *[
                        str(row[k])
                        for k in ("T_fresh", "deep_T", "I", "TI_fill", "Qrob", "K")
                    ],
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
        self.assertEqual(page.inner_text("#offrates .current .pill-yes"), "闭环 LLM")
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
            self.assertEqual(page.evaluate(CHECK_FIGURE, [xml, name]), [], name)

    def simulation(self, page):
        """Exercise the replay controls and verify the resulting values."""
        values = page.evaluate("""() => {
          const result=[];
          for(const s of scope.options) for(const e of endpoint.options) for(const m of estimate.options) {
            for(const opt of [s,e,m]) {opt.selected=true;opt.parentElement.dispatchEvent(new Event('change'));}
            result.push([s.value,e.value,m.value,[...sim.tBodies[0].rows].map(tr=>
              [tr.cells[0].textContent,tr.cells[8].textContent])]);
          }
          return result;
        }""")
        self.assertEqual(len(values), 36)
        for scope, endpoint, mode, rows in values:
            self.assertEqual(len(rows), 8)
            for rule, displayed in rows:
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
        """Verify the measured fractions and the inline trajectory card headings."""
        self.assertEqual(
            page.locator(".criteria dd").all_text_contents(),
            [
                "552 / 555 99.5%",
                "540 / 555 97.3%",
                "单轨 70 / 555 12.6%",
                "同池联合 69 / 555 12.4%",
            ],
        )
        snapshots = page.locator(".examples [data-id]").evaluate_all("""items => items.map(x => {
          const head=x.querySelector(".sample-head");
          const label=head.querySelector("small").getBoundingClientRect();
          const formula=head.querySelector("b").getBoundingClientRect();
          return [x.dataset.id, x.querySelector(".sample-id [data-tex]").dataset.tex,
                  x.querySelector(".sample-id").textContent, formula.right<=label.left,
                  Math.abs(formula.top+formula.bottom-label.top-label.bottom)<2];
        })""")
        self.assertEqual(len(snapshots), 6)
        for key, symbol, caption, separate, centered in snapshots:
            number = self.records[key]["sg"]
            self.assertIn(f"第 {number} 号", caption)
            self.assertEqual(symbol, SPACE_GROUPS[number].replace("-3", r"\bar{3}"))
            self.assertTrue(separate and centered, key)

    def viewer(self, page):
        """Exercise structure selection, rotation and reset."""
        samples = page.locator(".examples [data-id]")
        self.assertEqual(samples.count(), 6)
        for i, formula in enumerate(
            ("SiGe7Te16", "Sn5Ge3Te16", "Y2SiI2", "Y(BRh)2", "PdAuSe2", "In2AgAu5")
        ):
            samples.nth(i).click()
            self.assertEqual(page.text_content("#formula"), formula)
            self.assertIn(
                (
                    "F1",
                    "F5",
                    "sub Ge Si",
                    "等价轨道拆分、磁性位点风险",
                    "原子半径失配",
                    "N lat",
                )[i],
                page.text_content("#trace"),
            )
            self.fit(page)
        samples.nth(1).click()
        child = self.records[page.input_value("#choice")]
        page.click("#parent")
        self.assertEqual(page.input_value("#choice"), child["parent"])
        page.select_option("#flag", "T_fresh")
        self.assertEqual(page.locator('#facts [data-flag="T_fresh"]').count(), 1)
        page.select_option("#flag", "branch")
        page.select_option("#run", "终轮")
        page.fill("#query", "p30075")
        self.assertFalse(page.locator("#choice").is_disabled())
        page.select_option("#choice", index=0)
        self.assertIn("p30075", page.text_content("#detail"))
        first = page.input_value("#choice")
        page.locator('#family button[aria-pressed="false"]').first.click()
        self.assertNotEqual(first, page.input_value("#choice"))
        self.assertIn("p30075", page.text_content("#detail"))
        page.select_option("#flag", "Qrob")
        self.assertEqual(page.locator('#facts [data-flag="Qrob"]').count(), 1)
        page.fill("#query", "no-such-crystal")
        self.assertTrue(page.locator("#inspector").is_hidden())
        page.click("#reset")
        self.assertEqual(page.text_content("#formula"), "SiGe7Te16")
        self.assertEqual(page.text_content("#found"), "1496 席")
        self.assertIn("池 2", page.text_content("#detail"))
        page.fill("#query", "pool3")
        self.assertEqual(page.locator("#choice option").count(), 400)
        page.click("#reset")
        record = self.records[page.input_value("#choice")]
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

    def check_width(self, browser, width):
        """Open an isolated offline page and check every report view."""
        errors = []
        page = browser.new_page(
            offline=True,
            viewport={"width": width, "height": 940},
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
            page.goto(REPORT.as_uri())
            page.evaluate("document.fonts.ready")
            self.narrative(page)
            count, blocks = self.mathematics(page)
            self.assertTrue(
                page.evaluate(
                    "[...document.images].every(e=>e.complete && e.naturalWidth)"
                )
            )
            for view in VIEWS:
                self.navigate(page, view)
                self.check_layout(page)
                if view == "overview":
                    self.overview(page, width)
                    self.ladders(page)
                    self.core_table(page, width)
                if view == "method":
                    self.assertEqual(
                        page.evaluate(
                            "document.querySelector('picture img').currentSrc.endsWith('-mobile.svg')"
                        ),
                        width <= 820,
                    )
                    self.figures(page, ("architecture", "architecture-mobile"))
                elif view == "experiments":
                    self.controls(page)
                    self.figures(page, ("pools", "cache", "speed"))
                    self.simulation(page)
                elif view == "physics":
                    self.physical_panels(page)
                    self.viewer(page)
                self.check_layout(page)
                self.mathematics(page)
            links = page.locator('a[href^="#"]').evaluate_all(
                "els=>[...new Set(els.map(a=>a.hash))]"
            )
            for link in links:
                page.evaluate(
                    "hash=>document.querySelector('a[href=\"'+hash+'\"]').click()", link
                )
                page.wait_for_function(
                    """hash=>{const el=document.querySelector(hash);
                  const b=el.getBoundingClientRect();
                  return location.hash===hash && b.height>0 && b.top<innerHeight &&
                    b.top>=document.querySelector('header').getBoundingClientRect().bottom-1;}""",
                    arg=link,
                )
                self.fit(page)
            self.assertEqual(errors, [])
            print(
                f"Editor offline {width}px: 5 tabs, {len(links)} links, 5 SVG, {count} formulas ({blocks} display), 60 comparisons, 36 simulations, 3 downloads OK",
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
