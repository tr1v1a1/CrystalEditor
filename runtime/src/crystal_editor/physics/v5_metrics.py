"""Probe endpoints. The paired unit is a W1 root, including failed slots."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
from collections import Counter
from statistics import mean

import numpy as np

from crystal_editor.llm.editor_budget import totals, truncated
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v5_protocol import HEADER
from crystal_editor.tools.v5_program import hot, problem


# ===========================================================
#               Continuation & Activity Metrics
# ===========================================================
def continuation(rows, kind):
    """Summarize cache reuse for continuations of one kind."""
    samples = [r for r in rows if r["parent_tokens"] and r["kind"] == kind]
    expected = sum(r["parent_tokens"] for r in samples)
    found = sum(min(r["bill"]["cached"], r["parent_tokens"]) for r in samples)
    return {
        "n": len(samples),
        "tokens": expected,
        "read": found,
        "rate": found / max(1, expected),
        "lost": sum(r["bill"]["cached"] * 10 < 9 * r["parent_tokens"] for r in samples),
        "max_gap_s": max((r["interval"] for r in samples), default=None),
    }


def timing(requests):
    """Summarize measured request durations."""
    p50, p95 = np.percentile([r["response"]["seconds"] for r in requests], [50, 95])
    stats = totals(requests)
    return dict(
        stats,
        avg_usd=stats["usd"] / len(requests),
        p50=float(p50),
        p95=float(p95),
        truncations=sum(truncated(r["response"]) for r in requests),
        json_ok=sum(
            isinstance(json.loads(r["response"]["text"]), dict) for r in requests
        ),
    )


def activity(rows):
    """Count proposal and review activity per batch."""
    valid = [p for p in rows if "ed" in p.get("static", {})]
    available = [p for p in valid if not problem(p)]
    h = sum(hot(p["static"]) for p in valid)
    return {
        "slots": len(rows),
        "geometry": sum("xyz" in p for p in rows),
        "static": len(valid),
        "passed": len(valid) / max(1, len(rows)),
        "H": h,
        "H_rate": h / max(1, len(rows)),
        "eligible": len(available),
        "H_eligible": sum(hot(p["static"]) for p in available),
        "H5": sum(hot(p["static"], 0.005) for p in valid),
        "errors": dict(Counter(problem(p) for p in rows if problem(p))),
    }


# ===========================================================
#                Program Sources & Token Usage
# ===========================================================
def classify(p):
    """Distinguish root, relaxed-child and new-cell programs."""
    if p["origin"].startswith("reserve"):
        return "reserve"
    return "F" if p["source"].startswith("F") else p["source"]


def why_usage(rows, tok):
    """Estimate the token contribution of the prediction field."""
    delta = words = fields = visible = 0
    for r in rows:
        original = json.loads(r["response"]["text"])
        entries = original["edits"]
        no_why = {"edits": [{"p": e["p"]} for e in entries]}
        full = tok(dump(original))
        delta += full - tok(dump(no_why))
        visible += full
        fields += len(entries)
        words += sum(len(e["why"].split()) for e in entries)
    return {
        "fields": fields,
        "words": words,
        "estimated_tokens": delta,
        "estimated_usd": delta * 40 / 1e6,
        "per_program": delta / max(1, fields),
        "visible_compact": visible,
    }


# ===========================================================
#                        Context Growth
# ===========================================================
def growth(react, tok):
    """No-F measurements and an explicit two-child sensitivity scenario. No artificial turns."""
    ongoing = {r["owner"] for r in react if r["wave"] == 3}
    chain = [r for r in react if r["owner"] in ongoing]
    assert len(ongoing) == 2 and len(chain) == 12
    sizes = {}
    for kind in ("draft", "review"):
        sizes[kind] = [
            mean(
                r["bill"]["input"]
                for r in chain
                if r["wave"] == w and r["kind"] == kind
            )
            for w in (1, 2, 3)
        ]
    delta = (sizes["draft"][2] - sizes["draft"][0]) / 2
    projection = {k: v + [v[-1] + i * delta for i in (1, 2)] for k, v in sizes.items()}
    # 用实测母体晶胞估计两个完整子代的长度，每个子代另加 45 个词元记录力、能量和标识等信息。
    child = mean(
        tok(dump(json.loads(r["prompt"][1]["content"][0]["text"])[-1]["R"])) + 45
        for r in chain
        if r["wave"] == 1 and r["kind"] == "draft"
    )
    full = {
        k: [n + 2 * child * i for i, n in enumerate(v)] for k, v in projection.items()
    }
    # 起草和复审都读历史缓存。首波后每波新增的子代信息先按冷写计一次，再按读取计费。
    history = sum(sum(v) - 5 * v[0] for v in full.values())
    extra_input = (history * 0.4 + 4 * 2 * child * 9.6) / 1e6
    comparable_5waves = totals(chain)["usd"] / 6 * 5
    return {
        "measured": sizes,
        "no_F_estimate": projection,
        "increment_per_wave": delta,
        "child_size_est": child,
        "two_F_estimate": full,
        "estimated_history_usd_5_waves": extra_input,
        "estimated_share_of_measured_cost": extra_input / comparable_5waves,
    }


# ===========================================================
#                 Probe Decision & Evaluation
# ===========================================================
def head(rows):
    """Summarize the leading proposals for the probe."""
    first = rows[0]["bill"]
    other = [r["bill"]["cached"] for r in rows if not r["parent_tokens"]]
    return {
        "first_write": first["write"],
        "first_read": first["cached"],
        "cold_root_reads": other,
        "shared_read_estimate": min(other[1:], default=0),
    }


def decision(low, medium, maximum):
    """Apply the probe criteria to the measured effort levels."""
    return {
        "no_truncation": medium["truncations"] == 0,
        "mean_cost": medium["avg_usd"] <= 1.6 * low["avg_usd"],
        "per_pair_cost": maximum <= 1.6,
        "p95": medium["p95"] <= 2 * low["p95"],
        "static_H": medium["H"] >= low["H"],
    }


def evaluate(items, batches):
    """Combine probe activity, usage and timing into a decision record."""
    import tiktoken

    encoding = tiktoken.get_encoding("o200k_base")

    def tok(s):
        """Count the encoded tokens in a probe observation."""
        return len(encoding.encode_ordinary(s))

    summary = {}
    pair = {}
    for arm in ("low", "medium", "v4"):
        requests = [
            r
            for r in items
            if r["owner"].endswith("_" + arm)
            and r["wave"] == 1
            and r["kind"] == "draft"
        ]
        rows = [
            p
            for b in batches
            if b["owner"].endswith("_" + arm) and b["wave"] == 1
            for p in b["original"]
        ]
        assert len(requests) == 8 and len(rows) == 80
        pair[arm] = {r["owner"].split("_")[0]: r for r in requests}
        summary[arm] = dict(timing(requests), **activity(rows))
    assert pair["low"].keys() == pair["medium"].keys() == pair["v4"].keys()
    ratios = {}
    for k, low in pair["low"].items():
        medium = pair["medium"][k]
        assert dump(low["prompt"]) == dump(medium["prompt"])
        ratios[k] = medium["bill"]["tenths"] / low["bill"]["tenths"]
    base = [r for r in items if r["owner"].endswith("_v4")]
    react = [r for r in items if not r["owner"].endswith("_v4")]
    raw = [
        p
        for b in batches
        if not b["owner"].endswith("_v4")
        for p in b["original"] + b["patch"]
    ]
    cross = continuation(react, "draft")
    review = continuation(react, "review")
    assert len(items) == 34 and len(base) == 8 and cross["n"] == 4 and review["n"] == 6
    effort = decision(summary["low"], summary["medium"], max(ratios.values()))
    overall = timing(items)
    rates = totals(react)
    gates = {
        "cross": cross["rate"] >= 0.90,
        "total": overall["prompt_cache_hit_rate"] >= 0.65,
        "no_truncation": not overall["truncations"],
        "json_ok": overall["json_ok"] == len(items),
    }
    return {
        "overall": overall,
        "react": rates,
        "paired": summary,
        "ratios": ratios,
        "medium_criteria": effort,
        "effort": "medium" if all(effort.values()) else "low",
        "cross": cross,
        "review": review,
        "header_estimate": tok(HEADER),
        "v5_breakpoint": head(react),
        "v4_breakpoint": head(base),
        "why": why_usage(react, tok),
        "growth": growth(react, tok),
        "react_by_source": {
            k: activity([p for p in raw if classify(p) == k])
            for k in sorted({classify(p) for p in raw})
        },
        "formal": 0,
        "patches": activity([p for b in batches for p in b["patch"]]),
        "static": sum(
            "static" in p for b in batches for p in b["original"] + b["patch"]
        ),
        "gates": gates,
        "passed": all(gates.values()),
    }
