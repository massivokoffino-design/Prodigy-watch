"""Which recipe reproduces chess.com's Prodigy Watch numbers?

Rebuilds the ranks for the months we have chess.com tables for (tools/
chesscom_reference.py) under many variants and scores each one:

  MAE        mean absolute rank difference (Sep + Oct 2026, the most reliable)
  MAE jan    the same for January 2026 (chess.com knew fewer birthdays then)
  exact      share of players whose rank matches exactly (Sep + Oct)
  bias       our rank minus chess.com's, by age group (negative = we are kinder)

Run:  python tools/simulate.py            (takes a few minutes)
"""
from __future__ import annotations

import datetime as dt
import itertools
import re
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from pipeline import build, rank  # noqa: E402
from pipeline.rank import Point, prodigy_ranks  # noqa: E402
from chesscom_reference import REFERENCE  # noqa: E402

DATA = ROOT / "data"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join(sorted(re.findall(r"[a-z]+", s)))


# ---- variants that change how the database is built (slow: one rebuild each)
DATA_VARIANTS = {
    "raw FIDE data": dict(USE_HEURISTIC=False, MIN_AGE=0.0, MARGIN=10**5, USE_EXCLUDE=False,
                          WIKI_MIN_RATING=10**5, USE_EXACT_FROM_LISTS=False, USE_BYEAR_FIX=False),
    "raw + FIDE year fixes": dict(USE_HEURISTIC=False, MIN_AGE=0.0, MARGIN=10**5, USE_EXCLUDE=False,
                                  WIKI_MIN_RATING=10**5, USE_EXACT_FROM_LISTS=False, USE_BYEAR_FIX=True),
    "raw + exact list birthdays": dict(USE_HEURISTIC=False, MIN_AGE=0.0, MARGIN=10**5, USE_EXCLUDE=False,
                                       WIKI_MIN_RATING=10**5, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True),
    "cleaned, no Wikidata": dict(USE_HEURISTIC=True, MIN_AGE=6.0, MARGIN=150, USE_EXCLUDE=True,
                                 WIKI_MIN_RATING=10**5, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True),
    "cleaned, Wikidata 2600+": dict(USE_HEURISTIC=True, MIN_AGE=6.0, MARGIN=150, USE_EXCLUDE=True,
                                    WIKI_MIN_RATING=2600, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True),
    "cleaned, Wikidata all": dict(USE_HEURISTIC=True, MIN_AGE=6.0, MARGIN=150, USE_EXCLUDE=True,
                                  WIKI_MIN_RATING=0, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True),
    "min age 6 only, Wikidata 2600+": dict(USE_HEURISTIC=False, MIN_AGE=6.0, MARGIN=10**5, USE_EXCLUDE=False,
                                           WIKI_MIN_RATING=2600, USE_EXACT_FROM_LISTS=True, USE_BYEAR_FIX=True),
}

# ---- variants applied on top (fast)
RULES = ["best by age", "best by age + own peak", "rating at age"]
ERAS = {"1971-": dt.date(1900, 1, 1), "2001-": dt.date(2001, 1, 1)}
FLOORS = [0, 2300, 2400, 2500]          # only players who ever reached this (a "curated" database)


def ranks_for(db, month, rule, era_from, floor, peak_of):
    hist = [h for h in db.history if h[0] >= era_from and peak_of.get(h[1], 0) >= floor]
    if rule == "rating at age":
        saved = db.history
        db.history = hist
        for a in ("_iv", "_grid_key", "_grid_val"):
            if hasattr(db, a):
                delattr(db, a)
        db._rank_cache = {}
        try:
            return db.ranks(month, False)
        finally:
            db.history = saved
            for a in ("_iv", "_grid_key", "_grid_val"):
                if hasattr(db, a):
                    delattr(db, a)
            db._rank_cache = {}
    peaks = build.personal_bests(hist)
    pts = [Point(k, a, rt) for (a, rt, k, ld, sx) in peaks if ld <= month]
    qs = [(str(r["fide_id"]), r["age"], r["rating"]) for r in db.eligible(month)]
    rank.COUNT_OWN_PEAK = rule == "best by age + own peak"
    try:
        return prodigy_ranks(pts, qs, presorted=True)
    finally:
        rank.COUNT_OWN_PEAK = False


def score(db, rule, era_from, floor, peak_of):
    res = {}
    for label, (month, rows) in REFERENCE.items():
        rk = ranks_for(db, month, rule, era_from, floor, peak_of)
        byname = {norm(r["name"]): str(r["fide_id"]) for r in db.eligible(month)}
        res[label] = [(age, cc, rk.get(byname.get(norm(name)))) for name, age, cc in rows
                      if byname.get(norm(name)) in rk]
    so = res["sep"] + res["oct"]
    mae = lambda L: sum(abs(u - c) for _, c, u in L) / len(L)
    bias = lambda L: (sum(u - c for _, c, u in L) / len(L)) if L else 0
    return dict(
        mae=mae(so), mae_jan=mae(res["jan"]),
        exact=sum(1 for _, c, u in so if u == c) / len(so),
        young=bias([x for x in so if x[0] < 10.3]),
        mid=bias([x for x in so if 10.3 <= x[0] < 14]),
        old=bias([x for x in so if x[0] >= 14]),
        rows=res,
    )


def main():
    results = []
    defaults = {k: getattr(build, k) for k in DATA_VARIANTS["cleaned, Wikidata 2600+"]}
    for dname, cfg in DATA_VARIANTS.items():
        for k, v in cfg.items():
            setattr(build, k, v)
        t = time.time()
        db = build.Database(DATA)
        peak_of = {}
        for (_, k, _, rt, _) in db.history:
            peak_of[k] = max(peak_of.get(k, 0), rt)
        for rule, (ename, efrom), floor in itertools.product(RULES, ERAS.items(), FLOORS):
            s = score(db, rule, efrom, floor, peak_of)
            results.append(dict(data=dname, rule=rule, era=ename, floor=floor, **s))
        print(f"{dname}: {time.time() - t:.0f}s", file=sys.stderr)
    for k, v in defaults.items():
        setattr(build, k, v)
    results.sort(key=lambda r: r["mae"])
    print("| # | data | rank rule | lists | only players who reached | MAE sep+oct | exact | bias <10.3 | 10.3-14 | 14+ | MAE jan |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(results, 1):
        print(f"| {i} | {r['data']} | {r['rule']} | {r['era']} | {r['floor'] or 'everyone'} | "
              f"{r['mae']:.1f} | {r['exact']:.0%} | {r['young']:+.1f} | {r['mid']:+.1f} | {r['old']:+.1f} | {r['mae_jan']:.1f} |")
    return results


if __name__ == "__main__":
    main()
