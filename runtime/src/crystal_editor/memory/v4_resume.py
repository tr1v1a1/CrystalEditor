"""Drain concurrent requests before returning or propagating failures."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio


# ===========================================================
#                  Pending Receipt Collection
# ===========================================================
async def drain(calls):
    """Persist every in-flight receipt before propagating the first failed batch."""
    # 等所有在途回执写完再传播异常，避免重启时重复请求已经完成的批次。
    results = await asyncio.gather(*calls, return_exceptions=True)
    for r in results:
        if isinstance(r, BaseException):
            raise r
    return results
