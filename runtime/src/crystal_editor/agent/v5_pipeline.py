"""Per-root confirmation pipeline. The only wave barrier is the quota allocator."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import count

from crystal_editor.agent.v4_search import record
from crystal_editor.agent.v5_control import Reference, Track
from crystal_editor.agent.v5_react import geometry
from crystal_editor.llm import v4_protocol
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.memory import v4_select
from crystal_editor.memory.v4_resume import drain
from crystal_editor.physics.v5_scope import verify
from crystal_editor.tools.v5_program import (
    deep_slots,
    pool,
    problem,
    row_card,
    skip_review,
)


# ===========================================================
#                  Concurrency & Draft Limits
# ===========================================================
PARALLEL = 12
WIDTH = 80
WHY = 8


# ===========================================================
#                      Request Scheduling
# ===========================================================
class WaveAPI:
    """Complete one header request, then let ready follow-ups take the next free slot."""

    def __init__(self, ledger, warm, parallel=PARALLEL):
        """Initialize the priority queue and shared prefix readiness event."""
        self.ledger = ledger
        self.warm = warm
        self.ready = asyncio.Event()
        if not warm:
            self.ready.set()
        self.pending = asyncio.PriorityQueue()
        self.seq = count()
        self.parallel = parallel
        self.failure = None

    async def __aenter__(self):
        """Start the bounded pool of request consumers."""
        self.workers = [
            asyncio.create_task(self.consume()) for _ in range(self.parallel)
        ]
        return self

    async def __aexit__(self, *exc):
        """Cancel and drain the request consumers on exit."""
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)

    async def consume(self):
        """Deliver each result or propagate the first sibling failure."""
        while True:
            _, _, args, result = await self.pending.get()
            try:
                if self.failure:
                    raise RuntimeError(
                        "stopped after sibling failure"
                    ) from self.failure
                response = await self.ledger.ask(*args)
            except Exception as exc:  # noqa: BLE001 - deliver the exact failure to the awaiting caller
                self.failure = self.failure or exc
                result.set_exception(exc)
            else:
                result.set_result(response)

    async def ask(self, owner, wave, kind, prompt, fmt, parent=None):
        """Schedule a ledger request behind the shared prefix barrier."""
        first = not self.ready.is_set() and owner == self.warm and kind == "draft"
        if not first:
            await self.ready.wait()
        if self.failure:
            raise RuntimeError("pipeline stopped") from self.failure
        result = asyncio.get_running_loop().create_future()
        args = (owner, wave, kind, prompt, fmt, parent)
        self.pending.put_nowait((int(kind == "draft"), next(self.seq), args, result))
        try:
            return await result
        finally:
            if first:
                self.ready.set()


# ===========================================================
#                    Static Screening Queue
# ===========================================================
class Screens:
    """One FIFO mailbox. An optional deadline starts at the oldest unserved arrival."""

    def __init__(self, packets, folder, *, window_s=0):
        """Initialize the static queue and optional collection window."""
        assert window_s >= 0
        self.window = window_s
        self.arrival = asyncio.Event()
        self.packets = packets
        self.folder = folder
        self.pending = deque()
        self.pump = None
        self.failure = None

    async def submit(self, items):
        """Queue a group of structures and wait for their measurements."""
        if self.failure:
            raise RuntimeError("static queue stopped") from self.failure
        if not items:
            return []
        assert len(items) <= 10
        verify(items)
        loop = asyncio.get_running_loop()
        result = loop.create_future()
        self.pending.append((items, result, loop.time() + self.window))
        self.arrival.set()
        if self.pump is None or self.pump.done():
            self.pump = asyncio.create_task(self.run())
        return await result

    async def run(self):
        """Batch pending requests and deliver each result to its owner."""
        while self.pending:
            if self.window:
                # 排队等待也计入时限。同一根的请求不拆包，满包立即发送。
                deadline = self.pending[0][2]
                while sum(len(x[0]) for x in self.pending) < WIDTH:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    self.arrival.clear()
                    try:
                        await asyncio.wait_for(self.arrival.wait(), remaining)
                    except TimeoutError:
                        break
            items, waiting = [], []
            while self.pending and len(items) + len(self.pending[0][0]) <= WIDTH:
                rows, result, _ = self.pending.popleft()
                items.extend(rows)
                waiting.append((rows, result))
            try:
                data = await asyncio.to_thread(
                    self.packets.run, self.folder, "parents", items
                )
                verify(data)
                assert [x["id"] for x in data] == [x["id"] for x in items]
            except Exception as exc:  # noqa: BLE001 - release every waiting root with the packet fault
                self.failure = exc
                for _, result, *_ in [*waiting, *self.pending]:
                    if not result.done():
                        result.set_exception(exc)
                self.pending.clear()
                return
            i = 0
            for rows, result in waiting:
                if not result.done():
                    result.set_result(data[i : i + len(rows)])
                i += len(rows)

    async def screen(self, rows):
        """Attach static measurements to executable proposal slots."""
        active = [p for p in rows if "xyz" in p]
        stats = await self.submit([{"id": p["id"], "xyz": p["xyz"]} for p in active])
        for p, s in zip(active, stats, strict=True):
            assert s["id"] == p["id"] and "static" not in p
            p["static"] = s


# ===========================================================
#               Per-Root Draft & Review Pipeline
# ===========================================================
class PipelineTrack(Track):
    """Pipeline per-root requests and static measurements within a wave."""

    restored = None
    window_s = 0

    def draft_payload(self, thread, task):
        """Construct the next draft from the owning thread and quota."""
        return thread.draft(task, self.quota)

    def needs_review(self, task, original):
        """Apply the confirmation criteria to the original draft."""
        return not skip_review(original)

    async def react(self, t, api, queue, compute):
        """Screen one draft and apply only permitted review patches."""
        thread = self.threads[t["owner"]]
        payload = await compute(self.draft_payload, thread, t)
        edits = await thread.ask(api, t, "draft", payload)
        original = await compute(geometry, t, thread, edits, self.quota)
        await queue.screen(original)
        locked = deep_slots(original)
        b = dict(
            t, original=original, locked=locked, patch=[], reviewed=False, explore=False
        )
        if self.needs_review(t, original):
            payload = ["REVIEW", [row_card(p) for p in original], {"locked": locked}]
            changes = await thread.ask(api, b, "review", payload)
            b["reviewed"] = True
            b["patch"] = await compute(
                geometry, b, thread, changes, self.quota, original
            )
            await queue.screen(b["patch"])
        kept = pool(original, b["patch"], locked=locked)
        proposals = [p for p in kept if not problem(p)]
        assert all(any(p is original[i] for p in proposals) for i in locked)
        assert len({dump(p["xyz"]) for p in proposals}) == len(proposals)
        assert sum(p["source"] == "N" for p in proposals) <= t["max_new"]
        return dict(b, proposals=proposals, static=[p["static"] for p in proposals])

    async def reference_draft(self, t, api):
        """Recover the reference draft and any required reserves."""
        return await v4_protocol.propose(
            t,
            self.profiles[t["root"]],
            self.history,
            Reference(api, t, self.cache),
            self.folder,
            self.quota,
            retain_exhausted=True,
        )

    @staticmethod
    def inputs(b):
        """Select the structures to submit for static evaluation."""
        return [
            {"id": f"{b['id']}_s{i}", "xyz": p["xyz"]}
            for i, p in enumerate(b["proposals"])
        ]

    async def reference(self, t, api, queue):
        """Screen reference proposals using the shared physics queue."""
        if self.restored is not None and t["wave"] == 1:
            b = self.restored.pop(t["id"])
            assert all(b[k] == v for k, v in t.items())
        else:
            b = await self.reference_draft(t, api)
        if "static" not in b:
            b["static"] = await queue.submit(self.inputs(b))
        return b

    async def candidates(self, plan):
        """Run the independent root pipelines before wave allocation."""
        assert len({t["owner"] for t in plan}) == len(plan) and plan
        # 同一波的补充批次复用已有公共前缀，无需再次预热。
        warm = plan[0]["owner"] if plan[0]["seq"] == len(self.history) else None
        queue = Screens(
            self.packets,
            self.folder,
            window_s=0 if self.ledger.audit else self.window_s,
        )
        loop = asyncio.get_running_loop()

        def compute(fn, *args):
            """Run blocking work on the pipeline executor."""
            # 配额查询与仪器计算在事件循环外串行执行，避免阻塞收发或并发修改配额。
            return loop.run_in_executor(pool_cpu, fn, *args)

        async def run(t):
            """Process one root with the active controller."""
            try:
                if self.base:
                    b = await self.reference(t, api, queue)
                else:
                    b = await self.react(dict(t, why_max=WHY), api, queue, compute)
                verify(b)
                record(
                    self.ledger.audit, self.folder / "batches", b["id"] + ".json.gz", b
                )
                return await compute(
                    v4_select.prepare, b, b["static"], self.profiles[b["root"]]
                )
            except Exception as exc:
                api.failure = api.failure or exc
                api.ready.set()
                raise

        with ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="editor-tools"
        ) as pool_cpu:
            async with WaveAPI(self.ledger, warm) as api:
                # 回执可能乱序到达，按原计划顺序汇总，保证分席时的平局顺序不变。
                return await drain([run(t) for t in plan])


# ===========================================================
#                   Physics Packets & Replay
# ===========================================================
class PipelinePackets:
    """Persist input and output together. Replay binds each measurement to its geometry."""

    def __init__(self, vm, area, arms):
        """Bind the physics transport or load the recorded packet sequence."""
        from crystal_editor.agent.editor_engine import read

        self.vm = vm
        self.audit = vm is None
        self.static = {}
        self.formal = deque()
        self.serial = 0
        self.host = vm.name if vm else None
        if not self.audit:
            return
        for path in sorted(
            p
            for a in arms
            for p in (area / "search" / a / "receipts").glob("*.json.gz")
        ):
            packet = read(path)
            self.host = self.host or packet["host"]
            assert self.host == packet["host"]
            if packet["kind"] == "parents":
                for item, result in zip(packet["items"], packet["data"], strict=True):
                    key = item["id"]
                    assert key == result["id"] and key not in self.static
                    self.static[key] = (path.parents[1], item, result)
            else:
                assert packet["kind"] == "v3_formal"
                self.formal.append((path.parents[1], packet))

    def run(self, folder, kind, items):
        """Execute or replay an ordered packet and verify its inputs."""
        if self.vm:
            self.serial += 1
            data = self.vm.call(kind, items)
            assert [x["id"] for x in items] == [r["id"] for r in data]
            verify(data)
            record(
                False,
                folder / "receipts",
                f"{self.serial:06}.json.gz",
                dict(host=self.host, kind=kind, items=items, data=data),
            )
            return data
        if kind == "v3_formal":
            owner, packet = self.formal.popleft()
            assert owner == folder and packet["items"] == items
            return packet["data"]
        assert kind == "parents"
        data = []
        for item in items:
            owner, row, result = self.static.pop(item["id"])
            assert owner == folder and item == row
            data.append(result)
        return data

    def finish(self):
        """Check that replay consumed the expected physics packets."""
        assert not self.static and not self.formal
