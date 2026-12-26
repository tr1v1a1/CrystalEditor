"""Frozen baseline billing rates for offline comparison and request caps."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

from datetime import date


# ===========================================================
#                    Model Identity & Rates
# ===========================================================
IDENTITY = ("gpt-6.3-astra", "low")
RATES = {"ordinary": 80, "ttl_30m": 100, "ttl_12h": 200, "cached": 4, "output": 400}


def priced_model(model):
    """Resolve the frozen tariff only for its registered name or a real ISO date snapshot."""
    base = IDENTITY[0]
    if model == base:
        return base
    if isinstance(model, str) and model.startswith(base + "-"):
        stamp = model[len(base) + 1 :]
        try:
            if date.fromisoformat(stamp).isoformat() == stamp:
                return base
        except ValueError:
            pass
    raise ValueError(
        f"Unpriced model or invalid snapshot. Expected {base} or {base}-YYYY-MM-DD"
    )


# ===========================================================
#                     Response Accounting
# ===========================================================
def truncated(response):
    """Only an explicit output-length termination can qualify for one retry."""
    details = response.get("incomplete_details")
    return (
        response.get("status") == "incomplete"
        and isinstance(details, dict)
        and details.get("reason") == "max_output_tokens"
    )


def invoice(response, *, requested=None):
    """Compute exact Standard charges in tenths of a microdollar, rounding holds up."""
    if requested is not None:
        served = response.get("served")
        priced_model(requested)
        if served != requested and priced_model(served) != requested:
            raise ValueError("Served model does not match the requested snapshot")
        if response.get("service_tier") not in (None, "default"):
            raise ValueError("Unpriced service tier, expected default")
    u = response["usage"]
    d = u["input_tokens_details"]
    ttl = d["cache_write_tokens_details"]
    i, o, h = (
        u["input_tokens"],
        u["output_tokens"],
        u["output_tokens_details"]["reasoning_tokens"],
    )
    c, w = d["cached_tokens"], d["cache_write_tokens"]
    a, b = ttl["ttl_30m_tokens"], ttl["ttl_12h_tokens"]
    ordinary = i - c - w
    if (
        any(type(x) is not int or x < 0 for x in (i, o, h, c, w, a, b, ordinary))
        or not 0 < i <= 272000
        or h > o
        or a + b != w
        or type(u["total_tokens"]) is not int
        or i + o != u["total_tokens"]
    ):
        raise ValueError("Inconsistent usage")
    if requested is not None and b:
        raise ValueError("Expected explicit 30m cache, got 12h cache writes")
    # 推理用量已计入输出，普通输入、缓存读取和两档写入分别计价。
    quantities = {
        "ordinary": ordinary,
        "ttl_30m": a,
        "ttl_12h": b,
        "cached": c,
        "output": o,
    }
    price = sum(RATES[k] * n for k, n in quantities.items())
    return dict(
        quantities,
        input=i,
        reasoning=h,
        write=w,
        tenths=price,
        micro_usd=(price + 9) // 10,
        tenths_per_token=RATES.copy(),
    )


def totals(items):
    """Report a weighted token rate, including the initial cold write."""
    rows = list(items)
    values = {
        k: sum(r["bill"][k] for r in rows)
        for k in (
            "input",
            "output",
            "cached",
            "write",
            "reasoning",
            "ordinary",
            "ttl_30m",
            "ttl_12h",
            "micro_usd",
            "tenths",
        )
    }
    return dict(
        values,
        requests=len(rows),
        usd=values["tenths"] / 10**7,
        prompt_cache_hit_rate=values["cached"] / max(1, values["input"]),
    )
