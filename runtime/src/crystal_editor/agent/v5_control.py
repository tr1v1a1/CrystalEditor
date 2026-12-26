"""Wave controller. The reference uses the original v4_clean draft and reserve policy."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
from collections import Counter
from time import monotonic, time

from crystal_editor.agent.editor_engine import note, read
from crystal_editor.agent.v4_search import deliver, record
from crystal_editor.agent.v5_react import block
from crystal_editor.llm import v4_protocol
from crystal_editor.llm.api_config import EFFORTS
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.llm.v3_protocol import FORMAT as BASE_FORMAT
from crystal_editor.llm.v5_protocol import Thread
from crystal_editor.memory import v4_select
from crystal_editor.memory.v3_select import Quota
from crystal_editor.memory.v4_resume import drain
from crystal_editor.physics.v5_scope import verify


# ===========================================================
#                   Reference Request Reuse
# ===========================================================
class Reference:
    """A single v4 root may reuse its own literal reserve request across waves."""

    def __init__(self, ledger, task, cache):
        """Bind the task to its ledger and owner-scoped reserve cache."""
        self.ledger = ledger
        self.t = task
        self.cache = cache

    async def ask(self, path, messages, kind):
        """Reuse a reserve receipt only when its owner and prompt match."""
        owner = self.t["owner"]
        if kind == "reserve":
            assert path.parent.name == "reserves" and path.name.startswith(
                self.t["root"] + "_"
            )
            index = int(path.name.split("_")[-1].split(".")[0])
            assert 0 <= index < 10
            key = (owner, index)
            if key not in self.cache:
                self.cache[key] = await self.ledger.ask(
                    owner, self.t["wave"], f"reserve_{index}", messages, BASE_FORMAT
                )
            receipt = self.cache[key]
        else:
            assert kind == f"W{self.t['wave']}"
            receipt = await self.ledger.ask(
                owner, self.t["wave"], "draft", messages, BASE_FORMAT
            )
        assert dump(receipt["prompt"]) == dump(messages) and owner == receipt["owner"]
        return {"attempts": [receipt["response"]], "bill": receipt["bill"]}


# ===========================================================
#                 Reference Drafts & Reserves
# ===========================================================
async def reference_block(plan, hist, profiles, meter, folder, q, packets, cache):
    """Collect and statically screen the reference drafts."""

    async def ask(t):
        """Request a reference draft from the owner-specific cache."""
        return await v4_protocol.propose(
            t, profiles[t["root"]], hist, Reference(meter, t, cache), folder, q
        )

    warm = plan[0]["wave"] == 1
    batches = [await ask(plan[0])] if warm else []
    batches.extend(await drain([ask(t) for t in plan[int(warm) :]]))
    for j in range(0, len(batches), 8):
        group = batches[j : j + 8]
        items = [
            {"id": f"{b['id']}_s{i}", "xyz": p["xyz"]}
            for b in group
            for i, p in enumerate(b["proposals"])
        ]
        assert len(items) == 10 * len(group)
        data = await asyncio.to_thread(packets.run, folder, "parents", items)
        verify(data)
        for i, b in enumerate(group):
            b["static"] = data[10 * i : 10 * (i + 1)]
    return batches


# ===========================================================
#               Track Planning & Wave Execution
# ===========================================================
class Track:
    """Coordinate one arm across planning, screening and dispatch."""

    def __init__(
        self, arm, effort, root, panel, profiles, ledger, packets, *, max_new=3
    ):
        """Bind the arm, panel, ledger and physics transport to this run."""
        assert arm in ("v4_clean", "v5_react", "v6_fusion") and effort in EFFORTS
        self.base = arm == "v4_clean"
        self.arm = arm
        self.effort = "v4" if self.base else effort
        self.max_new = max_new
        self.panel = panel
        self.profiles = profiles
        self.quota = Quota()
        self.history = []
        self.threads = {}
        self.cache = {}
        self.folder = root / "search" / arm
        self.ledger = ledger
        self.packets = packets

    def plan(self, wave, frontier=12):
        """Schedule the next frontier and assign request ownership."""
        tasks = v4_select.schedule(
            self.panel,
            self.profiles,
            self.history,
            self.quota,
            self.arm,
            wave,
            frontier=frontier,
        )
        # 以母体、目标和推理强度区分会话，避免跨根续接历史。
        for t in tasks:
            owner = t["root"] + "_" + t["objective"] + "_" + self.effort
            t.update(owner=owner, max_new=self.max_new)
            if not self.base and wave == 1:
                assert owner not in self.threads
                self.threads[owner] = Thread(owner, self.profiles[t["root"]])
        return tasks

    async def candidates(self, plan):
        """Build the proposals for the current arm and frontier."""
        if self.base:
            rows = await reference_block(
                plan,
                self.history,
                self.profiles,
                self.ledger,
                self.folder,
                self.quota,
                self.packets,
                self.cache,
            )
        else:
            rows = await block(
                plan, self.threads, self.quota, self.ledger, self.packets, self.folder
            )
            for b in rows:
                b.update(static=[p["static"] for p in b["proposals"]], explore=False)
        for b in rows:
            verify(b)
            record(self.ledger.audit, self.folder / "batches", b["id"] + ".json.gz", b)
        return [
            v4_select.prepare(b, b["static"], self.profiles[b["root"]]) for b in rows
        ]

    async def wave(self, wave, n, *, active=None, interruption=None):
        """Allocate a complete wave and update each root with its own children."""
        start = monotonic()
        extra = {}
        if interruption:
            assert self.base and wave == 1 and not self.ledger.audit
            previous = interruption["end"] - interruption["start"]
            extra = {"prior_s": previous, "pause_s": time() - interruption["end"]}
            assert previous > 0 and extra["pause_s"] > 0
            start -= previous
        plan = self.plan(wave, frontier=active or 12)
        record(self.ledger.audit, self.folder, f"w{wave}.json", plan)
        groups = await self.candidates(plan[: active or n // 2])
        while (
            selected := v4_select.allocate(groups, self.history, self.quota, n)
        ) is None:
            standby = plan[len(groups) : len(groups) + 2]
            if not standby:
                raise RuntimeError("no feasible allocation under the quota")
            groups.extend(await self.candidates(standby))
        midpoint = monotonic()
        dispatched = [
            (b["root"], dump(b["proposals"][i]["xyz"]))
            for b in self.history + selected
            for i in b["choices"]
        ]
        assert (
            len(set(dispatched)) == len(dispatched)
            and sum(b["k"] for b in selected) == n
        )
        rows = await asyncio.to_thread(deliver, selected, n, self.packets, self.folder)
        for b in rows:
            verify(b)
            if not self.base:
                self.threads[b["owner"]].complete(b)
        self.history.extend(rows)
        duration = self.folder / f"timing_{wave}.json"
        if not self.ledger.audit:
            end = monotonic()
            record(
                False,
                self.folder,
                duration.name,
                {
                    "draft_static_s": midpoint - start,
                    "formal_s": end - midpoint,
                    "seconds": end - start,
                    **extra,
                },
            )
        stamp = read(duration)
        assert 0 < stamp["formal_s"] < stamp["seconds"]
        note(
            self.arm,
            wave,
            n,
            "F",
            dict(Counter(b["k"] for b in rows)),
            round(stamp["seconds"], 2),
            "s",
        )
        return rows
