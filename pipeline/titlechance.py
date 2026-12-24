"""How likely is a junior to win a title before a given age?

Two things are needed: the rating, and three norms. The chance of the rating
comes from the most similar past juniors (forecast.chance_by). The norms are
counted as rare events: the better the player is compared with the level a norm
takes, the more often one comes. How often is fitted to history: every junior
since 2010 who reached the rating, and how long the title then took.
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np

RATING = {"GM": 2500, "IM": 2400, "WGM": 2300, "WIM": 2200, "FM": 2300, "CM": 2200, "WFM": 2100}
LEVEL = {"GM": 2600, "IM": 2450, "WGM": 2400, "WIM": 2250}
ORDER = {"GM": 4, "IM": 3, "WGM": 2, "WIM": 1}
SPREAD = 95.0            # how much a nine-game performance varies around a player's strength
LAG = 0.25               # years from the last norm to the title showing on a list
DEFAULT = (9.0, 20.0)    # norm tournaments a year, points stronger than the rating says


def _phi(x):
    return 0.5 * (1 + np.vectorize(math.erf, otypes=[float])(np.asarray(x) / math.sqrt(2)))


def rate(r, title: str, fit) -> np.ndarray:
    """Norms per year at a rating."""
    return fit[0] * _phi((np.asarray(r, dtype=float) + fit[1] - LEVEL[title]) / SPREAD)


def at_least(k: int, lam) -> np.ndarray:
    """Chance of k or more events when lam are expected."""
    lam = np.asarray(lam, dtype=float)
    return 1 - sum(np.exp(-lam) * lam ** i / math.factorial(i) for i in range(k)) if k > 0 else np.ones_like(lam)


def paths(db, title: str, girls: bool):
    """Each junior's (years, ratings, holds the title or a higher one)."""
    got: dict = {}
    for m in sorted(db.lists):
        if m < dt.date(2009, 1, 1) or m == dt.date(2024, 6, 1):      # June 2024's file holds later titles
            continue
        y = m.year + (m.month - 1) / 12
        for r in db.lists[m]:
            if r["rating"] >= RATING[title] - 300 and r["age"] < 18 and (r["sex"] == "F" or not girls):
                got.setdefault(r["fide_id"], []).append((y, r["rating"], ORDER.get(r["title"], 0) >= ORDER[title], r["age"]))
    return {k: np.array(v, dtype=float) for k, v in got.items()}


def fit(db, title: str, log=print):
    girls = title.startswith("W")
    obs = []                                               # (norm intensity steps, has title)
    for k, a in paths(db, title, girls).items():
        hit = np.nonzero(a[:, 1] >= RATING[title])[0]
        if not len(hit) or a[hit[0], 0] < 2010 or a[0, 2]:
            continue
        i = hit[0]
        dtm = np.minimum(np.diff(a[:, 0], append=a[-1, 0]), 0.5)
        for w in (0.25, 0.5, 1.0, 1.5):
            j = np.searchsorted(a[:, 0], a[i, 0] + w - 1e-6)
            if j < len(a):
                upto = a[:, 0] < a[j, 0] - LAG
                obs.append((a[upto, 1], dtm[upto], bool(a[j, 2])))
    if len(obs) < 60:
        log(f"title chances: {title}: too few cases ({len(obs)}), using the standard figures")
        return DEFAULT
    y = np.array([o[2] for o in obs], dtype=float)
    lens = np.cumsum([0] + [len(o[0]) for o in obs])
    R, D = np.concatenate([o[0] for o in obs]), np.concatenate([o[1] for o in obs])
    best = None
    for b in range(-60, 121, 15):
        unit = np.r_[0, np.cumsum(rate(R, title, (1.0, b)) * D)]
        lam = unit[lens[1:]] - unit[lens[:-1]]
        for e in (2, 3, 4, 5, 6, 8, 10, 12, 15, 18, 22):
            p = np.clip(at_least(3, e * lam), 0.02, 0.98)
            loss = -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
            if best is None or loss < best[0]:
                best = (loss, float(e), float(b))
    log(f"title chances: {title}: {len(obs)} cases, {best[1]:.0f} norm tournaments a year, {best[2]:+.0f} points, loss {best[0]:.3f}")
    return best[1], best[2]


def expected(r0: float, r1: float, years: float, title: str, f) -> float:
    """Norms expected on the way from one rating to another."""
    if years <= 0:
        return 0.0
    return float(np.mean(rate(np.linspace(r0, r1, 9), title, f)) * years)


def norms_chance(missing: int | None, past: float, future: float, want: int = 3) -> float:
    """missing: how many norms are left, None when we do not know. Then the norms
    the player may already have are counted as likely as their past ratings say."""
    if missing is not None:
        return float(at_least(missing, future))
    return sum(math.exp(-past) * past ** i / math.factorial(i) * float(at_least(want - i, future)) for i in range(want)) + float(at_least(want, past))


def chance(p_rating: float, r0: float, title: str, years: float, f, missing: int | None, past: float) -> float:
    goal = max(RATING[title] + 10, r0 + 15)
    return p_rating * norms_chance(missing, past, expected(r0, goal, years, title, f))
