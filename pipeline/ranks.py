"""Prodigy ranks for many rating points at once.

The same rule as world.Peaks.rank: 1 + the other players whose best score by that
age, on lists up to a given day, was higher. One by one that takes minutes for
hundreds of thousands of points, so the counting is done in C (ranks.c); without a
compiler it falls back to Peaks.
"""
import ctypes
import datetime as dt
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import world

_lib = None


def _load():
    global _lib
    if _lib is None:
        so = Path(tempfile.mkdtemp()) / "ranks.so"
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", str(so), str(Path(__file__).with_name("ranks.c"))], check=True)
        _lib = ctypes.CDLL(str(so))
        _lib.count_above.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_int32, ctypes.c_void_p]
    return _lib


def ranks(history, queries, girls=False, today: dt.date | None = None) -> list[int]:
    """history: (list date, key, age, score, sex), higher score = better.
    queries: (key, list date, age, score); score None gives 0.
    today: count every list up to then, instead of those up to the query's own date."""
    P = world.Peaks(history, girls=girls)
    ask = [i for i, q in enumerate(queries) if q[3] is not None]
    out = [0] * len(queries)
    if not ask or not len(P.p):
        return out
    try:
        lib = _load()
    except Exception as e:  # noqa: BLE001 - slower, but the same answer
        print("ranks: no compiler,", e)
        for i in ask:
            k, d, a, s = queries[i]
            out[i] = P.rank(k, today or d, a, s)
        return out
    score = np.array([queries[i][3] for i in ask], np.int64)
    values = np.unique(np.concatenate([P.score, score]))
    # ages in millionths of a year; a peak at the very same age counts
    n, m = len(P.p), len(ask)
    e = np.zeros((n + m, 4), np.int32)
    e[:n, 0] = np.round(P.age * 1e6); e[n:, 0] = np.round(np.array([queries[i][2] for i in ask]) * 1e6)
    e[:n, 1] = np.where(P.prev <= values[0], 0, np.searchsorted(values, P.prev))
    e[:n, 2] = np.searchsorted(values, P.score); e[:n, 3] = -1
    e[n:, 1] = np.searchsorted(values, score); e[n:, 3] = np.arange(m)
    day = np.concatenate([P.day, [(today or queries[i][1]).toordinal() for i in ask]])
    e = np.ascontiguousarray(e[np.lexsort((e[:, 3] >= 0, day))])
    got = np.zeros(m, np.int32)
    if lib.count_above(e.ctypes.data, len(e), len(values), got.ctypes.data):
        raise MemoryError("ranks.c")
    # a player's own better peaks do not count against them
    own: dict[str, list] = {}
    for p in P.p:
        own.setdefault(p[2], []).append(p)
    for x, i in enumerate(ask):
        k, d, a, s = queries[i]
        d = today or d
        out[i] = 1 + int(got[x]) - any(p[1] > s and p[0] <= a + 1e-9 and p[3] <= d for p in own.get(k, ()))
    return out
