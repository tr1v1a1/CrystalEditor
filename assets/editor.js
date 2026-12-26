"use strict";
(() => {


  // ===========================================================
  //                 Report Data & Table Helpers
  // ===========================================================
  const $ = id => document.getElementById(id);
  const all = selector => [...document.querySelectorAll(selector)];
  const { rows, roots } = window.CRYSTALS;
  const index = new Map(rows.map(row => [row.id, row]));
  const fixed = (value, places = 2) => Number(value).toFixed(places);
  const tex = String.raw;

  function renderMath(node, formula) {
    katex.render(formula, node, {
      displayMode: node.classList.contains("equation"),
      strict: "error", throwOnError: true, trust: false,
    });
    // 保留可访问的 MathML 和可视排版，移除重复的 TeX 源文注解。
    node.querySelector("annotation")?.remove();
    return node;
  }

  function inline(formula) {
    const node = document.createElement("span");
    node.className = "math";
    return renderMath(node, formula);
  }

  function make(tag, text) {
    const e = document.createElement(tag);
    e.textContent = text;
    return e;
  }
  const pressed = (e, state) => e.setAttribute("aria-pressed", String(state));

  function table(id, headers, records, arms = []) {
    const t = document.createElement("table");
    const head = t.createTHead().insertRow();
    headers.forEach(x => head.append(make("th", x)));
    fill(t.createTBody(), records, arms);
    $(id).className = "scroll";
    $(id).tabIndex = 0;
    $(id).replaceChildren(t);
  }

  function fill(body, records, arms = []) {
    body.replaceChildren(...records.map((values, index) => {
      const tr = document.createElement("tr");
      const arm = arms[index];
      if (arm === "v5_react") tr.className = "current";
      if (arm === "no_llm_open" || arm === "no_llm_rule") tr.className = "baseline";
      values.forEach((value, column) => {
        const td = make("td", "");
        if (value instanceof Node) td.append(value);
        else td.textContent = value;
        if (arm === "v5_react" && column === 0) {
          const label = make("span", value);
          label.className = "pill-yes";
          td.replaceChildren(label);
        }
        tr.append(td);
      });
      return tr;
    }));
  }


  // ===========================================================
  //                       Replay Estimates
  // ===========================================================
  function simulate() {
    const endpoint = $("endpoint").value;
    const est = $("estimate").value;
    const scope = $("scope").value;
    const records = EDITOR.sim.filter(r => r.scope === scope);
    $("metric").textContent = $("endpoint").selectedOptions[0].text + (est === "observed_pct" ? " / 实测" : " / F");
    const body = $("sim").tBodies[0];
    fill(body, records.map(r => {
      const v = r.science[endpoint];
      const hit = est === "discount" ? v.discount / r.F * 100 : v[est];
      const cache = r.rule === "deep_react" ? r.read_pct : r.compact_read_pct;
      return [
        r.rule, r.requested, fixed(r.first), fixed(r.F_min),
        fixed(r.net_with_extra_per_k), fixed(r.net_with_extra_per_k_T),
        fixed(cache) + "%", fixed(r.unmeasured_pct, 1) + "%",
        fixed(hit) + "%", v.lower + "–" + v.upper + " / " + r.F,
      ];
    }));
    for (const tr of body.rows) {
      tr.classList.toggle("highlight", tr.cells[0].textContent === "wave_w2");
      tr.classList.toggle("measured", tr.cells[0].textContent === "deep_react");
    }
  }

  for (const id of ["scope", "estimate", "endpoint"]) $(id).onchange = simulate;
  simulate();


  // ===========================================================
  //                     Control Comparisons
  // ===========================================================
  const labels = {
    no_llm_open: "开放启发式",
    no_llm_rule: "化学替位",
    v4_clean: "单轮 LLM",
    v5_react: "闭环 LLM",
  };
  const signed = x => (x > 0 ? "+" : "") + fixed(x);
  const prob = x => {
    if (x === 1) return "1.000";
    if (x >= 0.001 || x === 0) return String(Number(x.toPrecision(4)));
    const [factor, exponent] = x.toExponential(2).split("e");
    const node = inline(factor + tex`\times 10^{` + Number(exponent) + "}");
    node.dataset.value = x.toExponential(2);
    return node;
  };

  function compareControls() {
    const { summary, rates, pairs } = EDITOR.controls;
    const scope = $("offscope").value, field = $("offfield").value;
    const pooled = scope === "all";
    const kind = $("offfield").selectedOptions[0].textContent;
    const arms = summary.filter(r => r.pool === scope);
    const tests = pairs.filter(p => p.scope === scope && p.field === field);

    table("offrates", [
      "提案策略", kind + " / 预算", "预算产率", "实派 F", "实派产率",
      ...(pooled ? ["五池均值", "SD / pp", "池间范围"] : []),
    ], arms.map(r => {
      const row = [
        labels[r.arm], r[field] + " / " + r.budget,
        fixed(100 * r[field] / r.budget, 1) + "%",
        r.F, fixed(100 * r[field] / r.F, 1) + "%",
      ];
      if (pooled) {
        const s = rates.find(x => x.arm === r.arm && x.metric === field);
        row.push(fixed(s.mean, 1) + "%", fixed(s.sd), fixed(s.min, 1) + "–" + fixed(s.max, 1) + "%");
      }
      return row;
    }), arms.map(r => r.arm));

    table("offpairs", [
      "左轨", "右轨", "预算差 / pp", "95% CI / pp", "母体级 p", "胜 / 平 / 负",
      "实派差 / pp", "实派 95% CI", "实派 p",
      ...(pooled ? ["胜池", "差值 SD", "池级 p"] : []),
    ], tests.map(p => [
      labels[p.left], labels[p.right], signed(p.delta_pp),
      "[" + signed(p.lo) + ", " + signed(p.hi) + "]", prob(p.p),
      [p.wins, p.ties, p.losses].join(" / "), signed(p.actual_delta_pp),
      "[" + signed(p.actual_lo) + ", " + signed(p.actual_hi) + "]", prob(p.actual_p),
      ...(pooled ? [p.pools_won + " / 5", fixed(p.pool_sd), prob(p.pool_p)] : []),
    ]));
  }

  if (EDITOR.controls) {
    for (const id of ["offscope", "offfield"]) $(id).onchange = compareControls;
    compareControls();
  }
  for (const item of EDITOR.ledger) $("sources").append(make("li", item.label + " · " + item.run));


  // ===========================================================
  //             Lattice Projection & Depth Ordering
  // ===========================================================
  // 从真实晶格与分数坐标作正交投影，按深度由远及近绘制。
  let cell, selected, mode = "final", az, el;
  const canvas = $("model");
  const ctx = canvas.getContext("2d");
  const colors = ["#b4532f", "#356f72", "#445d93", "#915576", "#89701e"];
  const elements = xyz => [...new Set(xyz[1])].sort();

  function paint() {
    const [lattice, species, xyz] = cell;
    const types = elements(cell);
    const cos = Math.cos, sin = Math.sin;
    // 细长超胞沿画布对角线展开，只旋转观察方向，三个晶轴使用相同的缩放倍数。
    const lengths = lattice.map(v => Math.hypot(...v));
    const roll = Math.max(...lengths) > 3 * Math.min(...lengths) ? 0.82 : 0;
    const project = pos => {
      const [x, y, z] = [0, 1, 2].map(i => lattice.reduce((s, r, j) => s + (pos[j] - 0.5) * r[i], 0));
      const h = y * cos(az) + x * sin(az);
      const u = x * cos(az) - y * sin(az);
      const v = h * sin(el) - z * cos(el);
      return [u * cos(roll) - v * sin(roll), u * sin(roll) + v * cos(roll), z * sin(el) + h * cos(el)];
    };
    const corners = Array.from({ length: 8 }, (_, i) => project([i & 1, (i >> 1) & 1, (i >> 2) & 1]));
    const atoms = xyz.map((p, i) => [...project(p.map(v => v - Math.floor(v))), species[i]]);
    const scale = Math.min(...corners.map(([x, y]) => Math.min(378 / Math.abs(x), 278 / Math.abs(y))));
    const px = ([x, y]) => [440 + scale * x, 340 + scale * y];
    ctx.clearRect(0, 0, 880, 680);
    for (let i = 0; i < 8; i++)
      for (const mask of [1, 2, 4]) {
        if (i & mask) continue;
        ctx.strokeStyle = i === 0 ? "#50493f" : "#a79e90";
        ctx.lineWidth = i === 0 ? 4 : 2.5;
        ctx.beginPath();
        ctx.moveTo(...px(corners[i]));
        ctx.lineTo(...px(corners[i | mask]));
        ctx.stroke();
      }
    const r = Math.max(12, Math.min(38, 112 / Math.sqrt(atoms.length), scale * 1.24));
    for (const point of atoms.sort((a, b) => a[2] - b[2])) {
      const [x, y] = px(point);
      const color = colors[types.indexOf(point[3]) % colors.length];
      const gradient = ctx.createRadialGradient(x - r * 0.38, y - r * 0.45, r * 0.06, x, y, r);
      gradient.addColorStop(0, "#ffffff");
      gradient.addColorStop(0.48, color);
      gradient.addColorStop(1, color.replace(/[0-9a-f]{2}/g, channel =>
        Math.round(parseInt(channel, 16) * 0.72).toString(16).padStart(2, "0")
      ));
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 2 * Math.PI);
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
    }
  }


  // ===========================================================
  //                 Pointer & Keyboard Controls
  // ===========================================================
  function resetView() {
    az = 0.55;
    el = 0.43;
    paint();
  }

  let drag;
  canvas.onpointerdown = e => {
    drag = [e.clientX, e.clientY];
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = e => {
    if (!drag) return;
    az += (e.clientX - drag[0]) / 100;
    el += (e.clientY - drag[1]) / 100;
    drag = [e.clientX, e.clientY];
    paint();
  };
  canvas.onlostpointercapture = () => {
    drag = null;
  };
  canvas.onkeydown = e => {
    if (!e.key.startsWith("Arrow")) return;
    e.preventDefault();
    az += 0.16 * ((e.key === "ArrowRight") - (e.key === "ArrowLeft"));
    el += 0.16 * ((e.key === "ArrowDown") - (e.key === "ArrowUp"));
    paint();
  };
  $("home").onclick = resetView;


  // ===========================================================
  //                   Cell Views & JSON Export
  // ===========================================================
  function showCell(key) {
    mode = key;
    cell = key === "root" ? roots[selected.root] : selected[key];
    all("[data-cell]").forEach(b => pressed(b, b.dataset.cell === key));
    const [matrix, species, xyz] = cell;
    table("lattice", ["矢量", "x", "y", "z"],
      matrix.map((p, i) => ["abc"[i], ...p.map(n => fixed(n, 5))]));
    table("coords", ["位点", "a", "b", "c"],
      xyz.map((p, i) => [i + " " + species[i], ...p.map(n => fixed(n, 6))]));
    $("elements").replaceChildren(...elements(cell).map((e, i) => {
      const label = make("span", e + " × " + species.filter(s => s === e).length);
      const icon = document.createElement("i");
      icon.style.background = colors[i % colors.length];
      label.prepend(icon);
      return label;
    }));
    resetView();
  }

  all("[data-cell]").forEach(b => b.onclick = () => showCell(b.dataset.cell));
  $("download").onclick = () => {
    const [lattice, species, fractional] = cell;
    const payload = {
      id: selected.id, root: selected.root, arm: selected.arm, stage: selected.stage,
      pool: selected.pool, cell: mode, lattice_angstrom: lattice, species, fractional_coordinates: fractional,
    };
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
    a.download = selected.id + "-" + mode + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };


  // ===========================================================
  //                 Candidate Details & Ancestry
  // ===========================================================
  const poolLabel = r => r.pool.startsWith("pool") ? "池 " + r.pool.slice(4) : r.stage;
  const info = r => [r.final_formula, poolLabel(r), r.arm, r.root, "第 " + r.wave + " 波 #" + r.rank].join(" · ");
  const warnings = {
    M: "MP 已知配比", X: "重复结构", D: "局部结构断连", R: "原子半径失配",
    Y: "对称性降低", O: "等价轨道拆分", L: "离子性宽带隙风险", G: "磁性位点风险",
  };
  const diagnostic = code => {
    if (!code || ["-", "—"].includes(code)) return "未记录风险";
    if (/^[MXDRYOLG]+$/.test(code)) return [...code].map(k => warnings[k]).join("、");
    return "程序或几何检查未通过";
  };
  const category = name => ({ TI_or_TCI: "TI/TCI", TSM: "TSM", trivial: "平庸" })[name] || name;
  const flags = {
    E: "有效交付", T: "严格命中", T_fresh: "历史新颖", deep: "深稳",
    I: "高置信", TI_fill: "填充相容", Qrob: "竞争相稳健", K: "新骨架",
  };

  function display(r) {
    selected = r;
    $("inspector").hidden = false;
    const formula = $("formula");
    formula.replaceChildren(...r.final_formula.split(/(\d+)/).map(t =>
      /^\d+$/.test(t) ? make("sub", t) : document.createTextNode(t)
    ));
    $("detail").textContent = [
      poolLabel(r), r.arm, "母体 " + r.root, r.scene + " 层", "第 " + r.wave + " 波", "第 " + r.rank + " 席", r.id,
    ].join("  ·  ");
    const facts = $("facts");
    facts.replaceChildren();
    for (const [label, value, places, units] of [
      [tex`E_{\mathrm d}`, r.ed * 1000, 2, tex`\,\mathrm{meV/atom}`],
      [tex`G_{\mathrm{eval}}`, r.G_eval, 4, ""],
      [tex`f_{\max}`, r.fmax, 3, tex`\,\mathrm{eV/\mathring A}`],
      [tex`|\mu|_{\max}`, r.moment, 3, tex`\,\mu_{\mathrm B}`],
    ]) {
      if (value !== null) facts.append(inline(label + "=" + fixed(value, places) + units));
    }
    facts.append(make("span", "空间群 " + r.sg + " 号"));
    for (const [key, name] of Object.entries(flags)) {
      if (!r[key]) continue;
      const item = make("span", name);
      item.dataset.flag = key;
      facts.append(item);
    }

    const family = rows.filter(x => x.root === r.root && x.arm === r.arm && x.stage === r.stage);
    $("family").replaceChildren(...family.map(x => {
      const b = make("button",
        "W" + x.wave + " · " + (x.arm === "v5_react" ? "F" + x.number : "#" + x.rank)
        + " " + x.final_formula
      );
      pressed(b, x.id === r.id);
      b.onclick = () => selectId(x.id);
      return b;
    }));

    const origin = r.parent ? index.get(r.parent).final_formula : r.source === "N" ? "新建晶胞" : "原母体";
    $("ancestry").textContent =
      "编辑来源 " + r.source + " · " + origin + " → " + r.final_formula +
      "　/　保存胞、原胞、常规胞　" + [r.saved, r.primitive, r.conventional].map(category).join(" · ");
    if (r.parent) {
      const parent = make("button", "查看来源 " + r.source + " · " + origin);
      parent.id = "parent";
      parent.onclick = () => selectId(r.parent);
      $("ancestry").append("　", parent);
    }

    const trace = $("trace");
    trace.replaceChildren();
    if (r.patch) {
      const draft = make("p", "首稿　");
      draft.append(make("code", r.before), "　诊断结果为" + diagnostic(r.warning) + "。");
      trace.append(draft);
    }
    const p = make("p", r.patch ? "修订程序　" : "入选程序　");
    p.append(make("code", r.edit));
    trace.append(p);
    if (r.why) {
      const hypothesis = make("p", "");
      hypothesis.className = "hypothesis";
      const source = make("q", r.why);
      source.lang = "en";
      hypothesis.append(make("span", "模型提出的假设"), source);
      trace.append(hypothesis);
    }
    if (r.static !== null) {
      const change = make("p", "静态与弛豫后的分解能　");
      change.append(inline(fixed(r.static * 1000) + tex`\to ` + fixed(r.ed * 1000) + tex`\,\mathrm{meV/atom}`));
      trace.append(change);
    }
    all("[data-id]").forEach(b => pressed(b, b.dataset.id === r.id));
    showCell("final");
  }


  // ===========================================================
  //                Candidate Filters & Selection
  // ===========================================================
  function filter(id) {
    const query = $("query").value.trim().toLowerCase();
    const run = $("run").value, f = $("flag").value;
    const found = rows.filter(r =>
      (!run || r.stage === run) &&
      (!f || (
        f === "N" ? r.source === "N" :
        f === "branch" ? r.source.startsWith("F") && Number(r.source.slice(1)) >= 2 :
        r[f]
      )) &&
      (info(r) + " " + r.id + " " + r.pool).toLowerCase().includes(query)
    );
    $("found").textContent = found.length + " 席";
    $("choice").replaceChildren(...found.map(x => new Option(info(x), x.id)));
    $("choice").disabled = !found.length;
    $("inspector").hidden = !found.length;
    if (!found.length) {
      all("[data-id]").forEach(b => pressed(b, false));
      return;
    }
    const r = found.find(x => x.id === id) || found[0];
    $("choice").value = r.id;
    display(r);
  }

  function selectId(id) {
    for (const k of ["query", "run", "flag"]) $(k).value = "";
    filter(id);
  }

  all("[data-id]").forEach(b => b.onclick = () => {
    selectId(b.dataset.id);
    $("inspector").scrollIntoView();
  });
  $("query").oninput = () => filter();
  for (const k of ["run", "flag"]) $(k).onchange = () => filter();
  $("choice").onchange = () => display(index.get($("choice").value));
  $("reset").onclick = () => selectId(document.querySelector("[data-id]").dataset.id);
  $("reset").onclick();


  // ===========================================================
  //                    Equations & Navigation
  // ===========================================================
  const narrow = window.matchMedia("(max-width: 600px)");

  function renderRules() {
    for (const node of all(".rule-block .equation")) {
      // 窄屏只在子式间换行，仍由 KaTeX 一次排版整块公式。
      const formula = node.dataset.tex;
      const parts = formula.split(tex`\qquad`);
      const stacked = narrow.matches && parts.length > 1;
      renderMath(node, stacked ? tex`\begin{gathered}` + parts.join(tex`\\`) + tex`\end{gathered}` : formula);
    }
  }

  for (const node of all("[data-tex]")) {
    if (!node.closest(".rule-block") || !node.classList.contains("equation")) renderMath(node, node.dataset.tex);
  }
  renderRules();
  narrow.addEventListener("change", renderRules);
  $("toggle").onclick = () =>
    $("toggle").setAttribute("aria-expanded", String($("nav").classList.toggle("open")));

  function navigate() {
    const target = $(location.hash.slice(1)) || $("overview");
    const view = target.closest("main>section") || $("overview");
    $("nav").classList.remove("open");
    $("toggle").setAttribute("aria-expanded", "false");
    for (const e of all("main>section")) e.hidden = e !== view;
    for (const b of all("[data-view]"))
      b.setAttribute("aria-current", b.dataset.view === view.id ? "page" : "false");
    if (target === view) window.scrollTo(0, 0);
    else {
      if (target.matches("details")) target.open = true;
      target.scrollIntoView();
    }
  }

  for (const btn of all("[data-view]")) btn.onclick = () => {
    if (location.hash === "#" + btn.dataset.view) navigate();
    else location.hash = btn.dataset.view;
  };
  window.addEventListener("hashchange", navigate);
  navigate();
})();
