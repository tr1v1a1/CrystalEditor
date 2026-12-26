"""Shared append-only draft, screen and patch flow for probe and full runs."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio

from crystal_editor.llm import v4_protocol
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v3_protocol import FORMAT as BASE_FORMAT
from crystal_editor.llm.v3_protocol import lines
from crystal_editor.memory.v4_resume import drain
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.v5_program import (
    measure,
    pool,
    problem,
    row_card,
    skip_review,
)


# ===========================================================
#                       Static Feedback
# ===========================================================
def screen(packets, folder, rows):
    """Attach the static results to executable proposals."""
    executable = [p for p in rows if "xyz" in p]
    assert len({p["id"] for p in executable}) == len(executable)
    for j in range(0, len(executable), 80):
        block = executable[j : j + 80]
        items = [{"id": p["id"], "xyz": p["xyz"]} for p in block]
        verify(items)
        stats = packets.run(folder, "parents", items)
        verify(stats)
        for p, s in zip(block, stats, strict=True):
            assert s["id"] == p["id"] and "static" not in p
            p["static"] = s


# ===========================================================
#              Draft Execution & Geometry Checks
# ===========================================================
async def first(t, thread, quota, meter):
    """Request the first draft for this visit."""
    if t["owner"].endswith("_v4"):
        assert t["wave"] == 1 and thread.parent is None
        public = {
            "R": v4_protocol.short_cell(thread.cells["R"], thread.profile),
            "used": [t["root_load"]],
        }
        prompt = v4_protocol.start(["DRAFT", "general", t["scene"], 1, public], True)
        item = await meter.ask(t["owner"], 1, "draft", prompt, BASE_FORMAT)
        return {
            i: {"p": line, "why": None}
            for i, line in enumerate(lines(item["response"]["text"]))
        }
    return await thread.ask(meter, t, "draft", thread.draft(t, quota))


def geometry(t, thread, edits, quota, original=None):
    """Evaluate authored geometry while respecting protected slots."""
    patch = original is not None
    baseline = t["owner"].endswith("_v4")
    # 首稿已经占用的新建晶胞名额须带入复审，避免补丁重复使用同一额度。
    protected = [p["slot"] for p in (original or []) if p["source"] == "N"][
        : t["max_new"]
    ]
    return measure(
        edits,
        thread.cells,
        t,
        quota,
        origin="baseline" if baseline else "patch" if patch else "draft",
        protected=protected,
        seen=thread.seen,
        blocked=thread.blocked,
    )


# ===========================================================
#                         Batch Review
# ===========================================================
async def block(tasks, threads, quota, meter, packets, folder, *, review="auto"):
    """Static data never crosses conversations. Packet order is independent of HTTP timing."""
    assert len({t["owner"] for t in tasks}) == len(tasks)

    async def draft_one(t):
        """Collect and instrument a draft for one root."""
        edits = await first(t, threads[t["owner"]], quota, meter)
        return dict(
            t,
            original=geometry(t, threads[t["owner"]], edits, quota),
            patch=[],
            reviewed=False,
        )

    warm = review == "auto" and tasks[0]["wave"] == 1
    batches = [await draft_one(tasks[0])] if warm else []
    batches.extend(await drain([draft_one(t) for t in tasks[int(warm) :]]))
    await asyncio.to_thread(
        screen, packets, folder, [p for b in batches for p in b["original"]]
    )

    async def review_one(b):
        """Request permitted changes for an eligible draft."""
        if b["owner"].endswith("_v4"):
            return
        if review == "probe" and not b["follow"]:
            return
        if review == "auto" and skip_review(b["original"]):
            return
        thread = threads[b["owner"]]
        payload = ["REVIEW", [row_card(p) for p in b["original"]]]
        changes = await thread.ask(meter, b, "review", payload)
        b.update(
            reviewed=True, patch=geometry(b, thread, changes, quota, b["original"])
        )

    await drain([review_one(b) for b in batches])
    await asyncio.to_thread(
        screen, packets, folder, [p for b in batches for p in b["patch"]]
    )
    for b in batches:
        b["proposals"] = [p for p in pool(b["original"], b["patch"]) if not problem(p)]
        assert len({dump(p["xyz"]) for p in b["proposals"]}) == len(b["proposals"])
        assert sum(p["source"] == "N" for p in b["proposals"]) <= b["max_new"]
        verify(b)
    return batches
