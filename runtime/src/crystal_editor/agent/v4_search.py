"""Record immutable plans and dispatch in selector order."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json

from crystal_editor.agent.editor_engine import freeze, read
from crystal_editor.llm.editor_protocol import dump
from crystal_editor.memory.editor_select import formal_id
from crystal_editor.physics.editor_boundary import validate_public


# ===========================================================
#                    Immutable Plan Records
# ===========================================================
def record(audit, folder, name, row):
    """Verify an archived plan or freeze a newly issued one."""
    if audit:
        assert read(folder / name) == json.loads(dump(row)), name
    else:
        freeze(folder, name, row)


# ===========================================================
#                   Ordered Formal Dispatch
# ===========================================================
def deliver(block, n, packets, folder):
    """Dispatch formal jobs in allocation order and persist per-root results."""
    # 按全池分席顺序派发，再按请求标识还原各根结果，避免分包改变子代次序。
    dispatches = sorted(
        (order, formal_id(b["id"], rank), b["root"], b["proposals"][i]["xyz"])
        for b in block
        for rank, (i, order) in enumerate(zip(b["choices"], b["order"], strict=True), 1)
    )
    assert [r[0] for r in dispatches] == list(range(n))
    items = [{"id": key, "root": k, "xyz": x} for _, key, k, x in dispatches]
    vals = {}
    for i in range(0, n, 24):
        data = packets.run(folder, "v3_formal", items[i : i + 24])
        vals.update({x["id"]: x for x in data})
    assert len(vals) == n
    rows = []
    for b in block:
        row = dict(
            b,
            host=packets.host,
            formals=[vals[formal_id(b["id"], j + 1)] for j in range(b["k"])],
        )
        validate_public(row)
        record(not packets.vm, folder / "seats", b["id"] + ".json.gz", row)
        rows.append(row)
    return rows
