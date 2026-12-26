"""Persistent per-stage receipts, cold-write reservations and online v5 cache fuses."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import re
import time
import uuid

from crystal_editor.agent.editor_engine import note, read, save
from crystal_editor.llm.editor_budget import (
    IDENTITY,
    RATES,
    invoice,
    priced_model,
    totals,
)
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.gateway import request
from crystal_editor.llm.v3_protocol import FORMAT as BASE_FORMAT
from crystal_editor.llm.v3_protocol import lines
from crystal_editor.tools.v5_program import FORMAT, parse


# ===========================================================
#                    Model & Retry Schedule
# ===========================================================
MODEL = IDENTITY[0]
THROTTLE_DELAYS = (1, 2, 4)


# ===========================================================
#              Throttling & Reservation Estimates
# ===========================================================
def throttled(r):
    """Recognize a retryable rate limit without reported usage."""
    return (
        r.get("http") == 429
        and not r.get("usage")
        and not r.get("tokens")
        and not r.get("text")
        and r.get("code") not in ("insufficient_quota", "billing_hard_limit_reached")
    )


def ceiling(prompt, fmt, limit):
    """Bound input size and reserve the cold-write and output charges."""
    n = len(dump(prompt).encode()) + len(dump(fmt).encode()) + 384 + 64 * len(prompt)
    return ((n * RATES["ttl_30m"] + limit * RATES["output"] + 9) // 10, n)


# ===========================================================
#                      Cache Reuse Limits
# ===========================================================
def fraction(row):
    """Measure cached reuse relative to the preceding input."""
    return min(1, row["bill"]["cached"] / row["parent_tokens"])


def breaker(rows):
    """Return the first sustained cache failure or no stop reason."""
    continuations = [r for r in rows if r["parent_tokens"]]
    if len(continuations) >= 5 and all(fraction(r) < 0.90 for r in continuations[-5:]):
        return "five consecutive continuations below 90%"
    if len(rows) >= 51 and all(
        totals(w)["prompt_cache_hit_rate"] < 0.50 for w in (rows[-51:-1], rows[-50:])
    ):
        return "two rolling 50-request windows below 50%"
    return None


# ===========================================================
#                      Receipt Validation
# ===========================================================
def validate(row):
    """Reconcile retries, billing, schema and continuation age."""
    r = row["response"]
    retries = row.get("throttles", [])
    if len(retries) > len(THROTTLE_DELAYS) or any(
        not throttled(item["response"])
        or item["delay"] < THROTTLE_DELAYS[i]
        or item["key"] != row["key"]
        for i, item in enumerate(retries)
    ):
        return "invalid throttle journal"
    b = invoice(r, requested=row["model"])
    if (
        r["http"] != 200
        or r["effort"] != row["effort"]
        or b != row["bill"]
        or list(ceiling(row["prompt"], row["format"], row["limit"])) != row["hold"]
        or b["micro_usd"] > row["hold"][0]
        or b["input"] > row["hold"][1]
        or b["output"] > row["limit"]
    ):
        return "usage, model or tier mismatch"
    if r["status"] != "completed" or r["incomplete"]:
        return "truncated or incomplete response"
    try:
        if row["format"] == BASE_FORMAT:
            if len(lines(r["text"])) != 10:
                raise ValueError("baseline draft length")
        else:
            parse(r["text"], review=row["kind"] == "review")
    except (TypeError, ValueError, KeyError):
        return "invalid JSON or schema"
    if row["parent_tokens"] and not 0 <= row["interval"] < 1800:
        return "parent outside 30 minute TTL"
    return None


# ===========================================================
#               Request Identity & Prefix Checks
# ===========================================================
def spec(owner, wave, kind, prompt, fmt, parent):
    """Validate the conversation lineage and construct the request record."""
    if not re.fullmatch(
        r"p[0-3][0-9]{4}_(general|ti_focused)_(low|medium|v4)|p4[0-9]{4}_general_(low|medium)",
        owner,
    ):
        raise ValueError("thread identity")
    arm = owner.rsplit("_", 1)[-1]
    effort = "medium" if arm == "medium" else "low"
    if (
        not (
            kind == "draft"
            or (arm == "v4" and re.fullmatch(r"reserve_[0-9]", kind))
            or (arm != "v4" and kind in ("review", "reserve", "reserve2"))
        )
        or wave not in range(1, 6)
        or fmt != (BASE_FORMAT if arm == "v4" else FORMAT)
    ):
        raise ValueError("unknown request type")
    if parent is not None:
        prefix = parent["prompt"] + [
            {"role": "assistant", "content": parent["response"]["text"]}
        ]
        # 逐项核对请求前缀，防止复用其他母体的计费回执。
        if (
            parent["owner"] != owner
            or parent["effort"] != effort
            or parent["format"] != fmt
            or dump(prompt[:-1]) != dump(prefix)
            or (
                kind == "review"
                and (parent["kind"] != "draft" or wave != parent["wave"])
            )
            or (kind == "draft" and wave <= parent["wave"])
        ):
            raise ValueError("parent mismatch")
    elif kind == "review" or (wave > 1 and kind == "draft" and arm != "v4"):
        raise ValueError("missing parent")
    if arm != "v4":
        from crystal_editor.llm.v5_protocol import start

        if prompt[:1] != start(owner) or (parent is None and len(prompt) != 2):
            raise ValueError("unregistered prefix")
        if prompt[-1]["role"] != "user" or prompt[-1]["content"][-1].get(
            "prompt_cache_breakpoint"
        ) != {"mode": "explicit"}:
            raise ValueError("missing breakpoint")
    limit = 2500 if arm == "v4" else (5600 if effort == "medium" else 3200)
    if kind == "review":
        limit = 3200 if effort == "medium" else 2048
    return {
        "owner": owner,
        "wave": wave,
        "kind": kind,
        "prompt": prompt,
        "format": fmt,
        "limit": limit,
        "model": MODEL,
        "effort": effort,
        "parent_tokens": parent["bill"]["input"] if parent else 0,
        "parent": parent["key"] if parent else None,
    }


# ===========================================================
#                   Persistent Budget Ledger
# ===========================================================
class Ledger:
    """Read-only replay or one live pass. Unresolved calls cannot be bought again."""

    def __init__(
        self, root, cap, *, audit=False, provider=request, parallel=1, model=MODEL
    ):
        """Open the stage ledger with its spend cap and concurrency limit."""
        priced_model(model)
        self.model = model
        self.root = root
        self.folder = root / "search/requests"
        self.state = root / "cost.json"
        self.cap = cap
        self.audit = audit
        self.provider = provider
        self.gate = asyncio.Semaphore(parallel)
        self.cooldown = 0.0
        self.settled = asyncio.Event()
        self.items = []
        self.paths = set()
        self.holds = {}
        self.spent = 0
        self.failure = None
        self.warnings = []
        if not audit and (
            self.state.exists()
            or any(self.folder.glob("*/*.json.gz"))
            or (root / "sealed.json").exists()
        ):
            raise RuntimeError("this stage already exists")

    def summary(self):
        """Summarize completed charges and outstanding reservations."""
        return dict(
            totals(self.items),
            cap_micro_usd=self.cap,
            held_micro_usd=sum(self.holds.values()),
            failure=self.failure,
            warnings=self.warnings,
        )

    def snapshot(self):
        """Persist the current ledger state."""
        self.settled.set()
        if not self.audit:
            save(self.state, self.summary())

    def stop(self, reason):
        """Record a terminal failure and halt dispatch."""
        self.failure = self.failure or reason
        self.snapshot()
        raise RuntimeError(self.failure)

    def account(self, row):
        """Reconcile one receipt against its reservation and cache limits."""
        self.spent += row["bill"]["micro_usd"]
        self.items.append(row)
        if (
            len(self.items) >= 50
            and totals(self.items[-50:])["prompt_cache_hit_rate"] < 0.50
        ):
            self.warnings.append(len(self.items))
            if not self.audit:
                note("warning, last 50 below 50%", len(self.items))
        try:
            invalid = validate(row)
        except (ValueError, TypeError, KeyError):
            invalid = "invalid receipt"
        if (
            not invalid
            and row["response"]["served"] != self.items[0]["response"]["served"]
        ):
            invalid = "served model changed within run"
        self.failure = self.failure or invalid or breaker(self.items)
        if self.spent + sum(self.holds.values()) > self.cap:
            self.failure = "dollar cap"

    def finish(self):
        """Check that the stage reconciles before returning its totals."""
        assert self.paths == set(self.folder.glob("*/*.json.gz")) and not self.holds
        if self.audit:
            ordered = sorted(self.items, key=lambda r: r["complete"])
            self.items = []
            for row in ordered:
                self.account(row)
                assert not self.failure
        assert len({r["key"] for r in self.items}) == len(self.items) == len(self.paths)
        assert not self.failure and self.summary() == read(self.state)
        return self.summary()

    async def send(self, row, path, parent):
        """Keep one reservation and one idempotency key through explicit 429s only."""
        while True:
            while (delay := self.cooldown - time.monotonic()) > 0:
                await asyncio.sleep(delay)
            if self.failure:
                raise RuntimeError(self.failure)
            if parent and time.time() - parent["response"]["time"] >= 1800:
                self.stop("30 minute TTL expired")
            response = await asyncio.to_thread(
                self.provider,
                row["prompt"],
                "responses",
                row["limit"],
                180,
                idempotency=row["key"],
                expected=(row["model"], row["effort"]),
                text_format=row["format"],
                paired_effort=row["effort"],
            )
            i = len(row.get("throttles", ()))
            if (
                not row["owner"].startswith(("p2", "p3", "p4"))
                or not throttled(response)
                or i == len(THROTTLE_DELAYS)
            ):
                return response
            delay = max(THROTTLE_DELAYS[i], response.get("retry_after_s", 0))
            self.cooldown = max(self.cooldown, time.monotonic() + delay)
            row.setdefault("throttles", []).append(
                {"key": row["key"], "response": response, "delay": delay}
            )
            save(path, row)
            note("429", row["owner"], row["kind"], "cooldown", delay, "s")

    async def ask(self, owner, wave, kind, prompt, fmt, parent=None):
        """Replay a matching receipt or reserve and issue a new request.

        Args:
            owner: Unique stage, arm and root identity.
            wave: Current wave number.
            kind: Draft, review or reserve request.
            prompt: Ordered Responses input messages.
            fmt: Registered strict response schema.
            parent: Exact preceding receipt for a continuation.

        Returns:
            A matching historical receipt or a newly settled request record.

        Raises:
            ValueError: The request is duplicated or violates the conversation
                contract.
            RuntimeError: A budget, cache or transport guard stopped dispatch.
        """
        row = spec(owner, wave, kind, prompt, fmt, parent)
        row["model"] = self.model
        path = self.folder / owner / f"w{wave}_{kind}.json.gz"
        if path in self.paths:
            raise ValueError("duplicate request")
        self.paths.add(path)
        if self.audit:
            stored = read(path)
            assert all(dump(v) == dump(stored[k]) for k, v in row.items())
            assert stored["interval"] == (
                stored["response"]["time"] - parent["response"]["time"]
                if parent
                else None
            )
            self.items.append(stored)
            return stored
        async with self.gate:
            price, bound = ceiling(prompt, fmt, row["limit"])
            while True:
                if self.failure:
                    raise RuntimeError(self.failure)
                if bound > 272000 or self.spent + price > self.cap:
                    self.stop("dollar cap")
                if self.spent + sum(self.holds.values()) + price <= self.cap:
                    break
                self.settled.clear()
                await self.settled.wait()
            if parent and time.time() - parent["response"]["time"] >= 1800:
                self.stop("30 minute TTL expired")
            if (self.root / "sealed.json").exists():
                self.stop("stage already sealed")
            self.holds[path] = price
            row.update(key="editor-v5-" + uuid.uuid4().hex, hold=[price, bound])
            save(path, row)
            self.snapshot()
            try:
                r = await self.send(row, path, parent)
            except (Exception, asyncio.CancelledError):  # noqa: BLE001 - retain a full hold on any transport failure
                self.stop("unresolved transport")
            row["response"] = r
            save(path, row)
            if r.get("http") != 200:
                self.stop(f"HTTP {r.get('http')} {r.get('code')} {r.get('param')}")
            try:
                row.update(
                    bill=invoice(r, requested=row["model"]),
                    complete=time.time(),
                    interval=r["time"] - parent["response"]["time"] if parent else None,
                )
            except (KeyError, TypeError, ValueError):
                self.stop("missing or invalid billing")
            save(path, row)
            self.holds.pop(path)
            self.account(row)
            self.snapshot()
            b = self.summary()
            note(
                "v5",
                len(self.items),
                owner,
                wave,
                kind,
                r["seconds"],
                "s",
                row["bill"]["input"],
                row["bill"]["cached"],
                row["bill"]["output"],
                "parent",
                round(fraction(row), 3) if parent else "-",
                "USD",
                round(b["usd"], 5),
                "read",
                round(b["prompt_cache_hit_rate"], 4),
                self.failure,
            )
            if self.failure:
                raise RuntimeError(self.failure)
            return row
