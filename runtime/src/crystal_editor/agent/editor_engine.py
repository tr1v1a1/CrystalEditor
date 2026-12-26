"""Persistence for per-arm records."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import gzip
import json
import os
import time
import uuid
from pathlib import Path

from crystal_editor.llm import editor_protocol as protocol


# ===========================================================
#                    Atomic Record Storage
# ===========================================================
def save(path, obj):
    """Write a JSON record atomically, compressing paths ending in .gz."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先在同目录写完并同步临时文件，再原子替换，避免恢复时读到半条回执。
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    raw = (protocol.dump(obj) + "\n").encode()
    if path.suffix == ".gz":
        raw = gzip.compress(raw, compresslevel=3, mtime=0)
    with tmp.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read(p):
    """Load a plain or compressed JSON record."""
    with (gzip.open if p.suffix == ".gz" else open)(p, "rt") as f:
        return json.load(f)


# ===========================================================
#                  Progress & Immutable Plans
# ===========================================================
def note(*parts):
    """Print a UTC timestamp and flush the progress message."""
    print(time.strftime("%H:%M:%S", time.gmtime()), *parts, flush=True)


def freeze(dir, name, obj):
    """Create a plan once and reject conflicting replay data."""
    path = dir / name
    if path.exists():
        if read(path) != obj:
            raise ValueError("immutable plan already differs " + str(path))
    else:
        save(path, obj)
