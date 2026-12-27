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
  //              Cumulative Outcomes by Budget Seat
  // ===========================================================
  function drawCurves(chart, legend, metric) {
    const width = chart.clientWidth, height = chart.clientHeight;
    if (!width || !height) return;
    chart.replaceChildren();
    chart.setAttribute("viewBox", [0, 0, width, height].join(" "));
    // 两轴均按完整评估预算定标，切换指标时保持累计命中的斜率可比。
    const limit = 1000, step = 200;
    const left = 43, right = 19;
    const tick = n => n === 1000 ? "1,000" : n;
    const x = seat => left + seat / limit * (width - left - right);
    const y = count => height - 30 - (height - 48) * count / limit;

    function mark(tag, attributes, content = "") {
      const node = document.createElementNS(chart.namespaceURI, tag);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      node.textContent = content;
      chart.append(node);
    }

    for (let n = 0; n <= limit; n += step) {
      mark("line", {x1: x(0), x2: x(limit), y1: y(n), y2: y(n)});
      mark("text", {x: x(0) - 7, y: y(n) + 4, "text-anchor": "end"}, tick(n));
    }
    for (let seat = 0; seat <= limit; seat += step) {
      if (seat > 0 && seat < limit)
        mark("line", {class: "boundary", x1: x(seat), x2: x(seat), y1: y(0), y2: y(limit)});
      mark("text", {x: x(seat), y: height - 8, "text-anchor": "middle"}, tick(seat));
    }
    for (const row of legend) {
      const arm = row.dataset.arm;
      const hits = window.EDITOR.hits[arm][metric];
      // 命中时累计值加一，各组未使用的预算不增加命中数。
      let d = "M" + x(0) + " " + y(0);
      hits.forEach((seat, i) => d += "H" + x(seat) + "V" + y(i + 1));
      mark("path", {"data-arm": arm, d: d + "H" + x(limit)});
      mark("circle", {"data-arm": arm, cx: x(limit), cy: y(hits.length), r: 3.5});
      row.querySelector("b").textContent = hits.length;
    }
  }

  function bindCurves(chart, buttons, legend) {
    let metric;
    const redraw = () => drawCurves(chart, legend, metric);
    function chooseMetric(button) {
      metric = button.dataset.metric || button.dataset.curve;
      for (const item of buttons) pressed(item, item === button);
      redraw();
    }
    buttons.forEach(b => b.onclick = () => chooseMetric(b));
    chooseMetric(buttons[0]);
    new ResizeObserver(redraw).observe(chart);
  }

  bindCurves($("cumulative"), all("[data-metric]"), all(".curve-legend [data-arm]"));
  bindCurves($("experimentCurve"), all("[data-curve]"), all(".experiment-key [data-arm]"));


  // ===========================================================
  //                       Replay Estimates
  // ===========================================================
  const reviewNames = {
    fast_only: "仅用首稿",
    A: "自适应策略 A",
    B: "自适应策略 B",
    C: "自适应策略 C",
    wave_w23: "第二、三轮复审",
    wave_w2: "仅第二轮复审",
    wave_w3: "仅第三轮复审",
    deep_react: "闭环编辑（实测）",
  };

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
        reviewNames[r.rule], r.requested, fixed(r.first), fixed(r.F_min),
        fixed(r.net_with_extra_per_k), fixed(r.net_with_extra_per_k_T),
        fixed(cache) + "%", fixed(r.unmeasured_pct, 1) + "%",
        fixed(hit) + "%", v.lower + "–" + v.upper + " / " + r.F,
      ];
    }));
    for (const tr of body.rows) {
      const { rule } = records[tr.sectionRowIndex];
      tr.dataset.rule = rule;
      tr.classList.toggle("highlight", rule === "wave_w2");
      tr.classList.toggle("measured", rule === "deep_react");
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
    v4_clean: "单轮编辑",
    v4_tools: "仪器辅助",
    v5_react: "闭环编辑",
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
      "提案策略", kind + " / 预算", "预算产率", "正式评估 F", "实际产率",
      ...(pooled ? ["5 组均值", "标准差 / pp", "组间范围"] : []),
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
      "左侧策略", "右侧策略", "预算产率差 / pp", "95% CI / pp", "母体级 p", "胜 / 平 / 负",
      "实际产率差 / pp", "实际产率差 95% CI", "实际产率差 p",
      ...(pooled ? ["胜出组数", "差值标准差", "组级 p"] : []),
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
  // 费用明细与来源列表沿用同一份账单的顺序和阶段名。原始编号留作记录关联。
  for (const [i, item] of EDITOR.ledger.entries()) {
    const label = $("ledgerTable").tBodies[0].rows[i].cells[0].textContent;
    const entry = make("li", label + " · " + item.requests + " 次请求 · " + fixed(item.usd, 7) + " 美元");
    entry.dataset.run = item.run;
    $("sources").append(entry);
  }


  // ===========================================================
  //            Strategy Comparisons & Paired Outcomes
  // ===========================================================
  function bindSwitch(id, select) {
    const buttons = all("#" + id + " button");
    for (const button of buttons) {
      button.onclick = () => {
        buttons.forEach(item => pressed(item, item === button));
        select(button);
      };
    }
  }

  function compareArms() {
    const scope = $("groupScope").querySelector('[aria-pressed="true"]').dataset.range;
    const field = $("groupMetric").querySelector('[aria-pressed="true"]').dataset.field;
    const rates = EDITOR.controls.summary.filter(r => r.pool === scope);
    for (const group of all("#armBars [data-group]")) group.hidden = group.dataset.group !== scope;
    for (const row of rates) {
      const bar = document.querySelector('#armBars [data-group="' + scope + '"] .' + row.arm);
      const percent = 100 * row[field] / row.budget;
      bar.querySelector("i").style.width = percent + "%";
      bar.querySelector("strong").textContent = fixed(percent, 1) + "%";
      bar.querySelector("small").textContent = row[field] + " / " + row.budget.toLocaleString("en-US");
    }
    // 仅第 3 组在相同预算下同时评估了单轮和闭环编辑。
    const baseline = scope === "all" ? "no_llm_rule" : "v4_clean";
    const ref = rates.find(r => r.arm === baseline);
    const gain = rates.find(r => r.arm === "v5_react")[field] - ref[field];
    const name = {T:"严格命中", deep_T:"深稳命中", I:"高置信候选", TI_fill:"填充相容候选", K:"新骨架代表"}[field];
    $("groupSummary").textContent = gain === 0
      ? "闭环编辑与" + labels[baseline] + "均得到 " + ref[field] + " 个" + name + "。"
      : "闭环编辑比" + labels[baseline] + "多得到 " + gain + " 个" + name +
        "，产率提高 " + fixed(100 * gain / ref.budget) + " 个百分点。";
  }

  bindSwitch("groupScope", compareArms);
  bindSwitch("groupMetric", compareArms);
  for (const button of all("#groupMetric button")) pressed(button, button.dataset.field === "T");
  compareArms();
  bindSwitch("pairMode", button => {
    for (const block of all("[data-review]")) block.hidden = block.dataset.review !== button.dataset.pair;
  });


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
  //               Cell Views & Structure Downloads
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

  function saveFile(filename, contents, type) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([contents], { type }));
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function asCif(name, [matrix, species, fractional]) {
    // 晶格矢量按行存储。α、β、γ 分别对应 b-c、c-a、a-b 的夹角。
    const lengths = matrix.map(v => Math.hypot(...v));
    const angle = (i, j) => {
      const dot = matrix[i].reduce((sum, v, k) => sum + v * matrix[j][k], 0);
      const cosine = Math.max(-1, Math.min(1, dot / (lengths[i] * lengths[j])));
      return Math.acos(cosine) * 180 / Math.PI;
    };
    // 原样写出所选晶胞的全部位点；P1 仅保留恒等操作，避免重复展开。
    return [
      "data_" + name,
      "_symmetry_space_group_name_H-M 'P 1'",
      "_symmetry_Int_Tables_number 1",
      ...lengths.map((n, i) => "_cell_length_" + "abc"[i] + " " + fixed(n, 12)),
      "_cell_angle_alpha " + fixed(angle(1, 2), 12),
      "_cell_angle_beta " + fixed(angle(2, 0), 12),
      "_cell_angle_gamma " + fixed(angle(0, 1), 12),
      "loop_", "_space_group_symop_operation_xyz", "'x,y,z'",
      "loop_", "_atom_site_label", "_atom_site_type_symbol",
      "_atom_site_fract_x", "_atom_site_fract_y", "_atom_site_fract_z", "_atom_site_occupancy",
      ...species.map((symbol, i) =>
        [symbol + (i + 1), symbol, ...fractional[i].map(n => fixed(n, 12)), 1].join(" ")
      ),
      "",
    ].join("\n");
  }

  all("[data-cell]").forEach(b => b.onclick = () => showCell(b.dataset.cell));
  $("downloadCif").onclick = () => {
    const name = selected.id + "-" + mode;
    saveFile(name + ".cif", asCif(name, cell), "chemical/x-cif");
  };
  $("download").onclick = () => {
    const [lattice, species, fractional] = cell;
    const payload = {
      id: selected.id, root: selected.root, arm: selected.arm, stage: selected.stage,
      pool: selected.pool, cell: mode, lattice_angstrom: lattice, species, fractional_coordinates: fractional,
    };
    saveFile(selected.id + "-" + mode + ".json", JSON.stringify(payload, null, 2), "application/json");
  };


  // ===========================================================
  //                 Candidate Details & Ancestry
  // ===========================================================
  const poolLabel = r => r.pool.startsWith("pool") ? "第 " + r.pool.slice(4) + " 组"
    : r.stage === "v4 新面板" ? "新母体实验" : r.stage;
  // 策略、母体、轮次和该母体在本轮的序号唯一确定一条记录，下载仍使用原始编号。
  const recordLabel = r => labels[r.arm] + " " + [r.root, r.wave, r.rank].join("-");
  const formulaParts = formula => formula.split(/(\d+)/).map(t =>
    /^\d+$/.test(t) ? make("sub", t) : document.createTextNode(t)
  );
  const warnings = {
    M: "MP 已知配比", X: "重复结构", D: "局部结构断连", R: "原子半径失配",
    Y: "对称性降低", O: "对称等价位点分裂", L: "离子性宽带隙风险", G: "磁性位点风险",
  };
  const diagnostic = code => {
    if (!code || ["-", "—"].includes(code)) return "未记录风险";
    if (/^[MXDRYOLG]+$/.test(code)) return [...code].map(k => warnings[k]).join("、");
    return "程序或几何检查未通过";
  };
  const category = name => ({ TI_or_TCI: "TI/TCI", TSM: "TSM", trivial: "Trivial" })[name] || name;
  const flags = {
    E: "有效交付", T: "严格命中", T_fresh: "历史新颖", deep: "深稳",
    I: "高置信", TI_fill: "填充相容", Qrob: "竞争相稳健", K: "新骨架",
  };

  function display(r) {
    selected = r;
    $("inspector").hidden = false;
    const formula = $("formula");
    formula.replaceChildren(...formulaParts(r.final_formula));
    $("detail").dataset.record = r.id;
    $("detail").textContent = [
      poolLabel(r), recordLabel(r), "母体 " + r.root, r.scene + " 层",
      "第 " + r.wave + " 轮", "该母体本轮第 " + r.rank + " 次评估",
    ].join("  ·  ");
    const facts = $("facts");
    facts.replaceChildren();
    for (const [label, value, places, units, limited] of [
      [tex`E_{\mathrm d}`, r.ed * 1000, 2, tex`\,\mathrm{meV/atom}`],
      [tex`G_{\mathrm{eval}}`, r.G_eval, 4, ""],
      [tex`f_{\max}`, r.fmax, 4, tex`\,\mathrm{eV/\mathring A}`, true],
      [tex`|\mu|_{\max}`, r.moment, 4, tex`\,\mu_{\mathrm B}`, true],
    ]) {
      if (value === null) continue;
      const tiny = limited && value > 0 && value < 0.00005;
      facts.append(inline(label + (tiny ? "<0.0001" : "=" + fixed(value, places)) + units));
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
        "第 " + x.wave + " 轮 · " + (x.arm === "v5_react" ? "F" + x.number : "#" + x.rank)
        + " " + x.final_formula
      );
      pressed(b, x.id === r.id);
      b.onclick = () => selectId(x.id);
      return b;
    }));

    const origin = r.parent ? index.get(r.parent).final_formula : r.source === "N" ? "新建晶胞" : "原母体";
    $("ancestry").textContent =
      "编辑来源 " + r.source + " · " + origin + " → " + r.final_formula +
      "　/　保存胞、原胞、惯用胞　" + [r.saved, r.primitive, r.conventional].map(category).join(" · ");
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

    showCell("final");
  }


  // ===========================================================
  //                Candidate Filters & Selection
  // ===========================================================
  const pageSize = 8;
  const runOf = r => r.stage === "终轮" ? r.arm : r.stage;
  const hits = { I: "I · 高置信", deep: "深稳拓扑", T: "T · 严格", E: "E · 有效" };
  const smallValue = n => n > 0 && n < 0.00005 ? "< 0.0001" : fixed(n, 4);
  const signedEnergy = ed => (ed > 0 ? "+" : "") + fixed(1000 * ed, 2);
  let matches = [], pageIndex = 0, element = "";
  const chip = make("button", "");
  chip.id = "elementChip";
  chip.onclick = () => {
    element = "";
    chip.remove();
    filter();
    $("query").focus({preventScroll: true});
  };

  function matchesFlag(r, flag) {
    if (flag === "N") return r.source === "N";
    if (flag === "branch") return r.source.startsWith("F") && Number(r.source.slice(1)) >= 2;
    return !flag || r[flag];
  }

  function matchesQuery(r, query) {
    if (!query) return true;
    const group = query.match(/^(?:sg|空间群)\s*(\d+)\s*号?$/);
    if (group) return r.sg === Number(group[1]);
    return [r.final_formula, r.id, recordLabel(r), r.root, r.pool, poolLabel(r), r.arm, r.sg]
      .some(value => String(value).toLowerCase().replaceAll(" ", "").includes(query.replaceAll(" ", "")));
  }

  function highlight(r) {
    for (const tr of $("candidates").tBodies[0].rows) {
      const active = tr.dataset.record === r.id;
      tr.classList.toggle("current", active);
      pressed(tr.querySelector("button"), active);
    }
    display(r);
  }

  function candidateRow(r) {
    const tr = document.createElement("tr");
    tr.dataset.record = r.id;
    const formula = make("button", "");
    formula.append(...formulaParts(r.final_formula));
    formula.setAttribute("aria-controls", "inspector");
    tr.insertCell().append(formula);
    for (const value of [recordLabel(r), r.root, r.sg, category(r.saved), signedEnergy(r.ed),
      smallValue(r.fmax), smallValue(r.moment)]) tr.insertCell().textContent = value;
    const tier = Object.keys(hits).find(key => r[key]);
    const badge = make("span", hits[tier] || "未交付");
    badge.className = "tier " + (tier || "none");
    tr.insertCell().append(badge);
    tr.onclick = () => highlight(r);
    return tr;
  }

  function showPage(number, record) {
    const total = matches.length;
    const pages = Math.ceil(total / pageSize);
    pageIndex = Math.max(0, Math.min(number, pages - 1));
    const start = pageIndex * pageSize;
    const batch = matches.slice(start, start + pageSize);
    $("candidates").tBodies[0].replaceChildren(...batch.map(candidateRow));
    $("found").textContent = total
      ? "第 " + (start + 1) + "–" + (start + batch.length) + " 条，共 " + total.toLocaleString("en-US") + " 条"
      : "共 0 条";
    $("pageNumber").textContent = (total ? pageIndex + 1 : 0) + " / " + pages;
    $("prevPage").disabled = pageIndex === 0;
    $("nextPage").disabled = pageIndex + 1 >= pages;
    $("exportCsv").disabled = !total;
    $("empty").hidden = Boolean(total);
    $("inspector").hidden = !total;
    if (total) highlight(record || batch[0]);
  }

  function filter(record) {
    const query = $("query").value.trim().toLowerCase();
    const run = $("run").value, cls = $("cls").value, flag = $("flag").value;
    const key = $("sort").value;
    matches = rows.filter(r => (!run || runOf(r) === run) && (!cls || r.saved === cls)
      // 元素按末态位点精确匹配，不能用化学式子串代替。
      && (!element || new Set(r.final[1]).has(element))
      && matchesFlag(r, flag) && matchesQuery(r, query));
    // 先按原始物理量排序，分页后才格式化数值；相同数值保留原表顺序。
    if (key) matches.sort((a, b) => a[key] - b[key]);
    const position = record ? matches.indexOf(record) : 0;
    showPage(Math.floor(position / pageSize), record);
  }

  function clearFilters(run) {
    element = "";
    chip.remove();
    $("run").value = run;
    for (const k of ["query", "cls", "flag", "sort"]) $(k).value = "";
    $("candidates").parentElement.scrollLeft = 0;
  }

  function selectId(id) {
    const record = index.get(id);
    if (!matches.includes(record)) clearFilters(runOf(record));
    filter(record);
  }

  all("#elementGrid button").forEach(b => b.onclick = () => {
    clearFilters("v5_react");
    element = b.dataset.element;
    chip.textContent = "元素：" + element + " ×";
    chip.setAttribute("aria-label", "取消元素筛选 " + element);
    $("candidates").parentElement.before(chip);
    filter();
    jumpToViewer("viewer");
    chip.focus({preventScroll: true});
  });
  $("query").oninput = () => filter();
  for (const k of ["run", "cls", "flag", "sort"]) $(k).onchange = () => filter();
  $("prevPage").onclick = () => showPage(pageIndex - 1);
  $("nextPage").onclick = () => showPage(pageIndex + 1);
  $("reset").onclick = () => {
    clearFilters("v5_react");
    filter();
  };
  $("reset").onclick();


  // ===========================================================
  //                  Filtered Candidate Export
  // ===========================================================
  $("exportCsv").onclick = () => {
    // 导出整份筛选结果及各独立标记，不以当前页或表中最高等级截断。
    const fields = ["id", "final_formula", "stage", "arm", "pool", "root", "sg", "saved"];
    const columns = [...fields, "ed_meV_atom", "fmax_eV_A", "moment_mu_B", ...Object.keys(flags)];
    const quote = value => '"' + String(value).replaceAll('"', '""') + '"';
    const lines = matches.map(r => [
      ...fields.map(key => r[key]), r.ed * 1000, r.fmax, r.moment,
      // 早期记录缺少历史新颖性标记，空值与已判定的 0 须分开。
      ...Object.keys(flags).map(key => r[key] === null ? "" : Number(r[key])),
    ].map(quote).join(","));
    const csv = "\uFEFF" + [columns.join(","), ...lines].join("\r\n") + "\r\n";
    saveFile("CrystalEditor-candidates.csv", csv, "text/csv;charset=utf-8");
  };


  // ===========================================================
  //                    Equations & Navigation
  // ===========================================================
  const narrow = window.matchMedia("(max-width: 600px)");

  function renderRules() {
    for (const node of all(".rule-block .equation, #experiments > .equation")) {
      // 窄屏只在子式间换行，仍由 KaTeX 一次排版整块公式。
      const formula = node.dataset.tex;
      const parts = formula.split(tex`\qquad`);
      const stacked = narrow.matches && parts.length > 1;
      renderMath(node, stacked ? tex`\begin{gathered}` + parts.join(tex`\\`) + tex`\end{gathered}` : formula);
    }
  }

  for (const node of all("[data-tex]")) {
    if (!node.matches(".rule-block .equation, #experiments > .equation")) renderMath(node, node.dataset.tex);
  }
  renderRules();
  narrow.addEventListener("change", renderRules);
  $("toggle").onclick = () =>
    $("toggle").setAttribute("aria-expanded", String($("nav").classList.toggle("open")));

  function jumpToViewer(id) {
    history.pushState(null, "", "#" + id);
    navigate(true);
  }

  for (const link of all('a[href="#viewer"]')) link.onclick = event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    jumpToViewer("viewer");
  };

  function navigate(smooth = false) {
    if (location.hash === "#summary") history.replaceState(null, "", "#overview");
    const target = $(location.hash.slice(1)) || $("overview");
    const view = target.closest("main>section") || $("overview");
    // 刷新后折叠面板会改变正文高度。页内链接按锚点定位，整页仍沿用浏览器的滚动恢复。
    history.scrollRestoration = target === view ? "auto" : "manual";
    $("nav").classList.remove("open");
    $("toggle").setAttribute("aria-expanded", "false");
    for (const e of all("main>section")) e.hidden = e !== view;
    for (const b of all("[data-view]"))
      b.setAttribute("aria-current", b.dataset.view === view.id ? "page" : "false");
    if (target === view) window.scrollTo(0, 0);
    else {
      if (target.matches("details")) target.open = true;
      const animate = smooth && !matchMedia("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView({behavior: animate ? "smooth" : "instant"});
      // 首次载入字体可能改变上文的行数。仅当读者仍在原锚点时校正位置。
      if (!animate) document.fonts.ready.then(() => {
        if (location.hash === "#" + target.id) target.scrollIntoView({behavior: "instant"});
      });
    }
  }

  for (const btn of all("[data-view]")) btn.onclick = () => {
    if (location.hash === "#" + btn.dataset.view) navigate();
    else location.hash = btn.dataset.view;
  };
  window.addEventListener("hashchange", () => navigate());
  navigate();
})();
