"""Offline receipt arithmetic and overlapping time intervals, never a request sender."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import itertools
import json
from collections import Counter, defaultdict
from functools import lru_cache

from crystal_editor.agent.editor_engine import read
from crystal_editor.agent.v6_policy import dispatched_cards
from crystal_editor.llm.editor_budget import invoice
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v5_protocol import CONFIRM_HEADER, FUSION_HEADER, feedback
from crystal_editor.physics.v5_scope import RUN


# ===========================================================
#                       Token Accounting
# ===========================================================
@lru_cache(maxsize=8192)
def tokens(text):
    """Count ordinary tokens with the baseline encoding."""
    import tiktoken

    return len(tiktoken.get_encoding("o200k_base").encode_ordinary(text))


def why_tokens(text):
    """Output-only sensitivity. Keep all ten programs and normalize both JSON encodings."""
    obj = json.loads(text)
    short = {"edits": [{"p": row["p"]} for row in obj["edits"]]}
    return tokens(dump(obj)) - tokens(dump(short))


# ===========================================================
#                  Request History & Prefixes
# ===========================================================
def requests(root, batches):
    """Load request receipts for the recorded visits."""
    items = {}
    for b in batches:
        for kind in ["draft", "review"] if b["reviewed"] else ["draft"]:
            r = read(
                root / "search/requests" / b["owner"] / f"w{b['wave']}_{kind}.json.gz"
            )
            assert r["bill"] == invoice(r["response"]) and r["kind"] == kind
            assert r["owner"] == b["owner"] and r["wave"] == b["wave"]
            items[b["id"], kind] = r
    return items


def prefix(prompt, text):
    """Append the exact assistant output to its recorded prompt."""
    return [*prompt, {"role": "assistant", "content": text}]


# ===========================================================
#                    Counterfactual Charges
# ===========================================================
def account(batches, items, removed, extra, fast_slots):
    """Two ledgers: exact deletion, and estimated continuation with full fast feedback."""
    totals = Counter()
    prev = {}
    visits = {}
    shorter = Counter()
    header = tokens(FUSION_HEADER) - tokens(CONFIRM_HEADER)
    means = defaultdict(list)
    for (bid, kind), r in items.items():
        if kind == "review":
            means[r["wave"]].append(r["bill"])
    for b in batches:
        bid = b["id"]
        owner = b["owner"]
        for kind in ("draft", "review"):
            if (bid, kind) not in items:
                continue
            r = items[bid, kind]
            bill = r["bill"]
            totals["original"] += bill["tenths"]
            msg = r["prompt"][-1]
            parent_delta = header - shorter[owner]
            assert msg["content"][-1]["prompt_cache_breakpoint"] == {"mode": "explicit"}
            if owner in prev:
                old, chain, plen, delta, fast = prev[owner]
                assert old["key"] == r["parent"] and r["interval"] < 1800
                assert dump(r["prompt"][:-1]) == dump(
                    prefix(old["prompt"], old["response"]["text"])
                )
                assert r["parent_tokens"] == old["bill"]["input"] == bill["cached"] + 3
                if kind == "draft":
                    tag = "from_" + old["kind"]
                    totals[tag + "_n"] += 1
                    totals[tag + "_read"] += bill["cached"]
                    totals[tag + "_parent"] += r["parent_tokens"]
                    if fast is not None:
                        # 历史子代只用来估算输入长度，回放期间不请求模型。
                        payload = json.loads(msg["content"][0]["text"])
                        assert payload[0] == "DRAFT"
                        payload[-1]["static"] = feedback(dict(fast, reviewed=False))
                        new_text = dump(payload)
                        delta += tokens(new_text) - tokens(msg["content"][0]["text"])
                        msg = dict(
                            msg, content=[dict(msg["content"][0], text=new_text)]
                        )
                        totals["rebased"] += 1
                    if visits[owner] in fast_slots:
                        text = msg["content"][0]["text"]
                        payload = json.loads(text)
                        slots = fast_slots[visits[owner]]
                        cards = dispatched_cards(payload[-1]["static"], slots)
                        assert len(cards) == len(slots)
                        payload[-1]["static"] = cards
                        shorter[owner] += tokens(text) - tokens(dump(payload))
                if kind == "review" and bid in removed:
                    totals["saved"] += bill["tenths"]
                    delta -= (
                        tokens(msg["content"][0]["text"])
                        + tokens(r["response"]["text"])
                        + 8
                    )
                    prev[owner] = (r, chain, plen, delta, b)
                    continue
                cached = plen - 3
                if kind == "draft":
                    totals["parent"] += plen
                    totals["cross"] += cached
            else:
                assert r["parent"] is None and kind == "draft"
                chain = r["prompt"][:1]
                cached = bill["cached"]
                delta = 0
            prompt = [*chain, msg]
            assert dump(prompt[:-1]) == dump(chain)
            length = bill["input"] + delta
            write = length - cached - bill["ordinary"]
            assert write >= 0 and bill["ttl_12h"] == 0
            # 首波公共前缀只计一次冷写，后续新母体也能复用这部分缓存。
            compact_input = length + header - shorter[owner]
            compact_cached = cached + (
                parent_delta if owner in prev else header if cached else 0
            )
            assert 0 <= compact_cached <= compact_input - bill["ordinary"]
            if kind == "draft" and owner in prev:
                totals["compact_parent"] += plen + parent_delta
                totals["compact_cross"] += compact_cached
                if r["wave"] == 2 and visits[owner] in fast_slots:
                    first = items[visits[owner], "draft"]
                    assert first["wave"] == 1 and plen == first["bill"]["input"]
                    assert 0 <= r["response"]["time"] - first["response"]["time"] < 1800
                    assert dump(chain) == dump(
                        prefix(first["prompt"], first["response"]["text"])
                    )
                    totals["w12_fast"] += 1
                    totals["w12_rebased"] += int(fast is not None)
                    totals["w12_parent"] += plen + parent_delta
                    totals["w12_read"] += compact_cached
            totals.update(
                compact_input=compact_input,
                compact_cached=compact_cached,
                input=length,
                cached=cached,
                write=write,
                ordinary=bill["ordinary"],
                output=bill["output"],
                kept_input=bill["input"],
                kept_cached=bill["cached"],
            )
            prev[owner] = (
                r,
                prefix(prompt, r["response"]["text"]),
                length,
                delta,
                None,
            )
        visits[owner] = bid
        if bid in extra:
            wave = means[b["wave"]]
            for field in ("tenths", "input", "cached"):
                totals["extra_" + field] += sum(x[field] for x in wave) / len(wave)
    totals["net"] = totals["original"] - totals["saved"]
    totals["proxy"] = (
        totals["cached"] * 4
        + totals["ordinary"] * 80
        + totals["write"] * 100
        + totals["output"] * 400
    )
    if not removed:
        assert totals["net"] == totals["proxy"]
    totals["compact_proxy"] = (
        totals["proxy"]
        + 100 * (totals["compact_input"] - totals["input"])
        - 96 * (totals["compact_cached"] - totals["cached"])
    )
    return dict(totals)


# ===========================================================
#                  Service Intervals & Timing
# ===========================================================
def packets(area, stage):
    """Collect recorded service intervals by stage."""
    track = area / "search/v5_react"
    tape = []
    if stage == 1:
        host = read(area / "remote.json")["session"]
        rows = (RUN / "sessions" / host / "times.jsonl").read_text().splitlines()
        durations = {json.loads(x)["batch"]: json.loads(x)["seconds"] for x in rows}
    for path in sorted((track / "receipts").glob("*.pending.json.gz")):
        raw = read(path)
        if raw["kind"] != "parents":
            continue
        stem = path.name.split(".")[0]
        if stage == 1:
            start, end = 0, durations["b" + stem[-5:]]
        else:
            w = read(track / "wire" / (stem + ".json"))
            start, end = w["start"], w["end"]
        slots = [x["id"].rsplit("_", 2)[:2] for x in raw["items"]]
        wave = {int(k.split("_")[-1]) for k, _ in slots}
        assert len(wave) == 1
        tape.append((wave.pop(), start, end, slots))
    return tape


def exposed(intervals):
    """No double counting of concurrent API time or mixed, serialized RPCs."""
    edges = sorted({x for start, end, _ in intervals for x in (start, end)})
    return sum(
        (b - a)
        * min([share for lo, hi, share in intervals if lo <= a and b <= hi], default=0)
        for a, b in itertools.pairwise(edges)
    )


def timing(area, stage, items, tape, removed, extra):
    """Estimate elapsed time after accounting for overlapping service."""
    result = []
    for w in (1, 2, 3):
        phase = read(area / "search/v5_react" / f"timing_{w}.json")
        segments = []
        reviews = {}
        for (bid, kind), r in items.items():
            if r["wave"] != w:
                continue
            a, b = r["response"]["time"], r["complete"]
            if kind == "review":
                reviews[bid] = b - a
            segments.append((a, b, int(kind == "review" and bid in removed)))
        wire = patch = deleted = 0
        patch_rows = removed_rows = patch_only_deleted = mixed_reduced = 0
        for wave, start, end, slots in tape:
            if wave != w:
                continue
            duration = end - start
            wire += duration
            n_patch = sum(kind == "patch" for _, kind in slots)
            n_removed = sum(kind == "patch" and k in removed for k, kind in slots)
            patch_rows += n_patch
            removed_rows += n_removed
            patch_only_deleted += n_removed == len(slots)
            mixed_reduced += 0 < n_removed < len(slots)
            patch += duration * n_patch / len(slots)
            share = n_removed / len(slots)
            deleted += duration * share
            if stage != 1:
                segments.append((start, end, share))
        cut = exposed(segments) + (deleted if stage == 1 else 0)
        removed_llm = sum(t for k, t in reviews.items() if k in removed)
        # 阶段一没有逐包时间戳，按起草、筛查、复审和复查四段串行计时。
        assert 0 <= cut <= phase["draft_static_s"] + 0.01
        missing = sum(k.endswith(f"_{w}") for k in extra)
        added = (
            missing
            * (patch + sum(reviews.values()) / (4 if stage == 1 else 12))
            / len(reviews)
        )
        result.append(
            {
                "wave": w,
                "wall": phase["seconds"],
                "formal": phase["formal_s"],
                "wire": wire,
                "patch_s": patch,
                "v5_patch_rows": patch_rows,
                "removed_patch_rows": removed_rows,
                "packets_deleted": patch_only_deleted,
                "packets_reduced": mixed_reduced,
                "cut_llm_service": removed_llm,
                "cut_wire": deleted,
                "exposed": cut,
                "saved_only": phase["seconds"] - cut,
                "extra_s": added,
                "estimate": phase["seconds"] - cut + added,
                "floor": phase["formal_s"] + max(0, wire - deleted),
            }
        )
    return result
