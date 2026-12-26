"""Launch a fresh single-CPU search or a low-memory offline instrument check."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

from crystal_editor import REPO_ROOT
from crystal_editor.agent.v6_policy import DEFAULT_RULE, RULES
from crystal_editor.physics.v5_scope import AREA, boundary, verify


# ===========================================================
#                 Search Tracks & CLI Options
# ===========================================================
CONTROLS = ("no_llm_open", "no_llm_rule")
TRACKS = ("v5_react", "v6_fusion", *CONTROLS)


def arguments(argv=None):
    """Parse and validate search options before loading any models."""
    p = argparse.ArgumentParser(prog="bash generate.sh --run", description=__doc__)
    p.add_argument(
        "--track",
        choices=TRACKS,
        help="LLM tracks require --allow-paid and compatible Responses billing fields",
    )
    p.add_argument("--pool", type=int, choices=range(1, 6), default=1)
    p.add_argument(
        "--roots", type=int, default=1, help="First 1–48 roots of this pool, default 1"
    )
    p.add_argument(
        "--waves",
        type=int,
        choices=(1, 2, 3),
        default=1,
        help="48 roots and 3 waves allocate 96+52+52 F",
    )
    p.add_argument(
        "--gear",
        choices=(*RULES, "adaptive"),
        help=f"v6 review policy (default {DEFAULT_RULE}, alias adaptive)",
    )
    p.add_argument(
        "--allow-paid",
        action="store_true",
        help="Authorize model requests for this new run",
    )
    p.add_argument(
        "--budget-usd",
        type=float,
        default=1,
        help="Ledger cap at frozen baseline rates (default 1)",
    )
    p.add_argument("--smoke-test", action="store_true")
    a = p.parse_args(argv)
    if a.smoke_test:
        return a
    if not a.track:
        p.error("Choose --track")
    if not 1 <= a.roots <= 48 or not 0 < a.budget_usd < float("inf"):
        p.error("Expected 1–48 roots and a finite positive budget")
    if a.gear and a.track != "v6_fusion":
        p.error("--gear requires v6_fusion")
    if a.track == "v6_fusion" and a.gear in (None, "adaptive"):
        a.gear = DEFAULT_RULE
    if a.track not in CONTROLS and not a.allow_paid:
        p.error("LLM search requires explicit --allow-paid")
    return a


# ===========================================================
#                Panel Selection & Wave Budgets
# ===========================================================
def inputs(args):
    """Select the public panel and assign track-specific root identifiers."""
    rows = json.loads((REPO_ROOT / "data/roots.json").read_text())[args.pool - 1][
        : args.roots
    ]
    verify(rows)
    panel, profiles = [], {}
    for r in rows:
        key = r["id"]
        if args.track == "v6_fusion":
            key = "p4" + key[2:]
        panel.append(dict(id=key, scene=r["scene"]))
        profiles[key] = dict(r["profile"], id=key)
    return panel, profiles


def plan(n, waves):
    """Return the formal budget and active root count for each wave."""
    active = max(1, round(n * 26 / 48))
    return [(2 * n, n), (2 * active, active), (2 * active, active)][:waves]


# ===========================================================
#                   Offline Instrument Probe
# ===========================================================
def smoke(index, profile):
    """Check the MP mixture and static predictors on one root."""
    from pymatgen.core import Structure

    from crystal_editor.physics.local_physics import CPU
    from crystal_editor.tools.editor_tools import inspect_hull_subsystem

    cell = Structure(*profile["xyz"])
    result = inspect_hull_subsystem(cell, index, compass=True)
    if result["lp"] != "ok" or result["residual"] > 1e-7:
        raise RuntimeError("MP subsystem probe failed")
    print(
        "inspect_hull_subsystem", cell.composition.reduced_formula, json.dumps(result)
    )
    measured = CPU(static_only=True).measure(cell)
    print(
        "CHGNet static (eV/atom)",
        measured["energy"],
        "XBERT",
        [measured[k]["label"] for k in ("saved", "primitive", "conventional")],
    )


# ===========================================================
#                   Wave Execution & Sealing
# ===========================================================
async def search(args, root, panel, profiles, worker, config):
    """Execute each requested wave and seal the run with its final costs.

    Args:
        args: Validated CLI options.
        root: Dedicated directory for this search.
        panel: Selected roots and scene assignments.
        profiles: Public measurements keyed by root.
        worker: Physics transport shared across waves.
        config: Model and effort settings for the selected track.

    Returns:
        None. The final seat counts and cost are written to the run seal.

    Raises:
        RuntimeError: A request or accounting guard halted the search.
    """
    from crystal_editor.agent.editor_engine import save
    from crystal_editor.agent.v5_pipeline import PipelinePackets, PipelineTrack
    from crystal_editor.memory.v3_select import Quota

    track = args.track
    packets = PipelinePackets(worker, root, [track])
    ledger = None
    history, quota = [], Quota()
    if track in CONTROLS:
        from crystal_editor.baselines import nollm
    else:
        from crystal_editor.llm.v5_cost import Ledger

        ledger = Ledger(root, int(args.budget_usd * 1_000_000), model=config["MODEL"])
        if track == "v6_fusion":
            from crystal_editor.agent.v6_engine import FusionTrack

            controller = FusionTrack(
                root,
                panel,
                profiles,
                ledger,
                packets,
                gear_policy=args.gear,
                effort=config["REASONING_EFFORT"],
            )
        else:
            controller = PipelineTrack(
                track,
                config["REASONING_EFFORT"],
                root,
                panel,
                profiles,
                ledger,
                packets,
                max_new=1,
            )
    counts = []
    for wave, (budget, active) in enumerate(plan(len(panel), args.waves), 1):
        if ledger:
            rows = await controller.wave(wave, budget, active=active)
        else:
            rows = nollm.wave(
                track,
                panel,
                profiles,
                history,
                quota,
                packets,
                root / "search" / track,
                wave,
                budget,
                active,
            )
        assigned = sum(len(row["formals"]) for row in rows)
        counts.append(
            dict(wave=wave, budget=budget, assigned=assigned, empty=budget - assigned)
        )
        print(counts[-1], flush=True)
    packets.finish()
    save(
        root / "sealed.json",
        dict(waves=counts, cost=ledger.finish() if ledger else {"usd": 0}),
    )


# ===========================================================
#                Search Isolation & Entry Point
# ===========================================================
def main():
    """Install the search boundary before loading credentials or physics."""
    args = arguments()
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    control = args.track in CONTROLS or args.smoke_test
    prefix = "editor_v6_" if args.track == "v6_fusion" else "editor_"
    root = AREA / (prefix + uuid.uuid4().hex)
    # 先挂载审计钩子，再导入各轨依赖，防止模块初始化时读取受限材料。
    sys.addaudithook(boundary(root, control=control))
    from crystal_editor.llm.api_config import clear_api_env, live_config

    config = {}
    if control:
        clear_api_env()
    else:
        cfg = live_config(require_https=True)
        config = {k: cfg[k] for k in ("MODEL", "REASONING_EFFORT")}
    from setup_resources import RES, verify_installed

    verify_installed(search=True)
    from crystal_editor.llm import editor_protocol

    editor_protocol.initialize_tools(RES / "mp_full.json.gz")
    panel, profiles = inputs(args)
    if args.smoke_test:
        return smoke(editor_protocol.MP, next(iter(profiles.values())))
    from crystal_editor.agent.editor_engine import save
    from crystal_editor.physics.local_physics import CPU

    root.mkdir(parents=True, exist_ok=False)
    save(root / "config.json", dict(**vars(args), **config, panel=panel))
    print("New run:", root, flush=True)
    asyncio.run(search(args, root, panel, profiles, CPU(), config))


if __name__ == "__main__":
    main()
