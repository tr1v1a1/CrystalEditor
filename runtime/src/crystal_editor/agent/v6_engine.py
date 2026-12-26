"""One Editor track. Callers supply the guarded ledger and physics transport."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import re

from crystal_editor.agent.v5_pipeline import PipelineTrack
from crystal_editor.agent.v6_policy import (
    DEFAULT_RULE,
    RULES,
    Lineage,
    dispatched_cards,
    lineage,
    review,
)
from crystal_editor.physics.v5_scope import verify


# ===========================================================
#                Fast & Slow Review Controller
# ===========================================================
class FusionTrack(PipelineTrack):
    """Use the same Thread, static instrumentation, lock and v4 allocator in every gear."""

    window_s = 0.5

    def __init__(
        self,
        root,
        panel,
        profiles,
        ledger,
        packets,
        *,
        gear_policy=DEFAULT_RULE,
        effort="low",
        guidance=False,
        compact_fast=True,
    ):
        """Validate a dedicated run and pin the effort and review policy."""
        if gear_policy not in (*RULES, "adaptive"):
            raise ValueError("unknown gear_policy")
        if (
            not root.name.startswith("editor_v6_")
            or (root / "sealed.json").exists()
            and not ledger.audit
        ):
            raise ValueError("use a dedicated unsealed editor_v6_ run")
        if not panel or any(not re.fullmatch(r"p4[0-9]{4}", p["id"]) for p in panel):
            raise ValueError("v6 expects fresh p4 roots")
        verify(panel)
        verify(profiles)
        self.rule = DEFAULT_RULE if gear_policy == "adaptive" else gear_policy
        self.guidance = guidance
        self.compact_fast = compact_fast and self.rule != "deep_react"
        super().__init__(
            "v6_fusion", effort, root, panel, profiles, ledger, packets, max_new=1
        )

    def plan(self, wave, frontier=12):
        """Attach the selected review policy to each task."""
        tasks = super().plan(wave, frontier)
        for t in tasks:
            t.update(
                gear_policy=self.rule,
                guidance=self.guidance,
                compact_fast=self.compact_fast,
            )
        return tasks

    def state(self, t):
        """Summarize only earlier visits to the same root."""
        return lineage(t["wave"], [b for b in self.history if b["root"] == t["root"]])

    def draft_payload(self, thread, task):
        """Compact fast feedback and optionally attach measured lineage guidance."""
        payload = super().draft_payload(thread, task)
        if self.compact_fast and task["wave"] > 1:
            previous = next(
                b for b in reversed(self.history) if b["root"] == task["root"]
            )
            # 快挡只回传已派发槽位的静态观测，保留后续引用子代所需的对应关系。
            if not previous["reviewed"]:
                slots = {x[1] for x in payload[-1]["children"]}
                payload[-1]["static"] = dispatched_cards(payload[-1]["static"], slots)
        if self.guidance and task["wave"] > 1:
            prior = self.state(task)
            payload[-1]["focus"] = (
                "Preserve the deep nontrivial branch."
                if prior.deep and not prior.blocked and task["root_load"] <= 2
                else "Explore other available branches or change framework."
            )
        return payload

    def needs_review(self, task, original):
        """Decide whether to review the draft with the active policy."""
        prior = self.state(task) if self.rule == "B" else Lineage()
        return review(self.rule, task["wave"], task["root_load"], prior, original)
