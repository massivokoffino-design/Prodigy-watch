"""Rating forecasts for today's juniors, learned from how earlier juniors developed.

Method (nearest historical analogues):
  * For every junior in FIDE's lists since 2001 we know the rating at each age
    until 18. A "situation" is one player at one age: the rating then, and the
    gain over the year before.
  * To forecast a junior, we take the historical situations most like theirs
    (same age, similar rating, similar gain over the last year) and look at what
    those players' ratings did next. The spread of those outcomes gives the
    forecast band; the share that reached 2500/2600/2700 gives the chances.
  * Only situations whose whole future up to age 18 is already in the lists are
    used, so nothing is guessed. The weights (how much the recent gain counts,
    how many analogues to use) are chosen by backtesting: forecasting players
    from the past and checking against what actually happened.

Output: site/forecast/index.json (search index), site/forecast/p/<n>.json
(forecasts, in shards) and site/forecast/index.html. It is published on
GitHub Pages only (the Cloudflare upload leaves the forecast/ folder out).
"""
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

STEP = 0.25                 # grid of ages for situations and forecasts (years)
FROM = dt.date(2001, 1, 1)  # modern lists: every junior with a rating is listed
MIN_RATING = 1500           # analogues must be at least this strong
JUNIOR_END = 17.99         # rankings and age records stop at 18
HORIZON_END = 30.99        # forecasts go on to 30 using how past juniors did as adults
MAX_AGE_SHOWN = 24.5       # who can be looked up
OUT_STEP = 0.5
POOL = 2500                # nearest situations kept per query
MIN_EFF = 40               # widen the search until about this many similar players count
LEVELS = (1800, 1900, 2000, 2100, 2200, 2300, 2400, 2500, 2600, 2700, 2750, 2800)
RESCALE_FROM = 2024 + 2 / 12   # March 2024 list
QS = (0.1, 0.25, 0.5, 0.75, 0.9)


def _year(d: dt.date) -> float:
    return d.year + (d.timetuple().tm_yday - 1) / 365.25


class Trajectories:
    def __init__(self, db, young=None):
        per = {}
        # The rankings count an unknown birthday as 1 January (so nobody's rank is too
        # kind). For forecasting, mid-year is the fairer guess, the same as for players
        # who only appear in the quarterly lists, so ages line up across both sources.
        shift = {k: (0.0 if m.get("bk") else -0.5) for k, m in db.meta.items()}
        for (ld, k, a, rt, sx) in db.history:
            if ld >= FROM:
                per.setdefault(k, []).append((a + shift.get(k, 0.0), rt, _year(ld)))
        self.last_year = _year(max(db.months))
        self.adult_points = 0
        self.extra_players = 0
        self.info = {}
        if young is not None:
            self.info = young["names"]
            ids, ts, rs, bys = young["id"], young["t"], young["rating"], young["byear"]
            self.young_last = float(ts.max())
            cut = np.flatnonzero(np.diff(ids)) + 1
            starts = np.r_[0, cut]; ends = np.r_[cut, len(ids)]
            for st, en in zip(starts, ends):
                k = str(int(ids[st]))
                t = ts[st:en].astype(float); r = rs[st:en].astype(float)
                pts = per.get(k)
                if pts is not None:
                    # a junior we already know month by month (with exact birthday where known):
                    # add what the quarterly lists show before and after
                    pts.sort()
                    born = pts[0][2] - pts[0][0]
                    a = t - born
                    first, last = pts[0][0], pts[-1][0]
                    sel = ((a < first - 0.01) | (a > last + 0.01)) & (a <= HORIZON_END) & (a >= 5)
                    pts.extend(zip(a[sel].tolist(), r[sel].tolist(), t[sel].tolist()))
                    self.adult_points += int(((a > last + 0.01) & sel).sum())
                elif r.max() >= MIN_RATING:
                    born = float(bys[st]) + 0.5           # birth year only: assume mid-year
                    a = t - born
                    sel = (a >= 5) & (a <= HORIZON_END)
                    if sel.any():
                        per[k] = list(zip(a[sel].tolist(), r[sel].tolist(), t[sel].tolist()))
                        self.extra_players += 1
        self.keys, self.A, self.R, self.Y = [], [], [], []
        for k, pts in per.items():
            pts.sort()
            self.keys.append(k)
            self.A.append(np.array([p[0] for p in pts]))
            R = np.array([p[1] for p in pts], dtype=float)
            Y = np.array([p[2] for p in pts])
            # FIDE raised every rating below 2000 by 0.4 x (2000 - rating) in March 2024.
            # Put older ratings on today's scale so that one-off jump is not mistaken for progress.
            old = (Y < RESCALE_FROM - 1e-6) & (R < 2000)
            R[old] = R[old] + 0.4 * (2000 - R[old])
            self.R.append(R)
            self.Y.append(Y)
        self.index = {k: i for i, k in enumerate(self.keys)}

    def meta(self, db, k):
        m = db.meta.get(k)
        now = self.info.get(k)
        if m:
            # db.meta is from the player's last junior list; title and federation
            # can have changed since, so take them from the newest list when we have it
            if now:
                m = dict(m)
                if now[3]:
                    m["title"] = now[3]
                if now[1]:
                    m["fed"] = now[1]
            return m
        nm, fd, sx, ti = now or ("?", "", "", "")
        from .build import display_name
        return {"name": display_name(nm), "fed": fd, "sex": sx, "title": ti}

    def at(self, i, t):
        """Rating held at age t (from the last list before t), nan if none yet."""
        j = np.searchsorted(self.A[i], t, side="right") - 1
        return np.where(j >= 0, self.R[i][np.maximum(j, 0)], np.nan)


def situations(tr: Trajectories, lo=6.5, hi=17.5, step=STEP, horizon=JUNIOR_END):
    """Every (player, grid age), with what happened next up to `horizon`, as far
    as the lists already show it (nan where it has not happened yet)."""
    grid = np.round(np.arange(lo, hi + 1e-9, step), 2)
    hs = np.round(np.arange(OUT_STEP, horizon - lo + 1e-9, OUT_STEP), 2)
    rows_k, rows_a, rows_r, rows_g, rows_y, outs = [], [], [], [], [], []
    for i, k in enumerate(tr.keys):
        A, Y = tr.A[i], tr.Y[i]
        born = Y[0] - A[0]
        ok = grid[(grid >= A[0]) & (grid <= A[-1] + 0.25) & (born + grid >= _year(FROM) + 1)]
        if not len(ok):
            continue
        cur = tr.at(i, ok)
        keep = cur >= MIN_RATING
        ok, cur = ok[keep], cur[keep]
        if not len(ok):
            continue
        prev = tr.at(i, ok - 1.0)
        t = ok[:, None] + hs[None, :]
        fut = tr.at(i, np.minimum(t, horizon).ravel()).reshape(t.shape)
        fut[t > horizon + 1e-9] = np.nan
        fut[born + t > tr.last_year + 0.05] = np.nan        # not happened yet
        fut[t > A[-1] + 1.0] = np.nan                          # no longer on the lists
        rows_k += [i] * len(ok)
        rows_a.append(ok); rows_y.append(born + ok); rows_r.append(cur); rows_g.append(cur - prev)
        outs.append((fut - cur[:, None]).astype(np.float32))
    S = dict(k=np.array(rows_k), a=np.concatenate(rows_a), r=np.concatenate(rows_r),
             g=np.concatenate(rows_g), y=np.concatenate(rows_y), d=np.vstack(outs), hs=hs)
    by = {}
    for a in grid:                      # each age's situations, sorted by rating
        ix = np.nonzero(np.isclose(S["a"], a))[0]
        o = np.argsort(S["r"][ix], kind="stable")
        by[a] = (ix[o], S["r"][ix[o]])
    S["by_age"] = by
    S["lo"], S["hi"], S["step"], S["horizon"] = lo, hi, step, horizon
    return S


def _wq(x, w, qs):
    o = np.argsort(x); x, w = x[o], w[o]
    c = np.cumsum(w); c /= c[-1]
    return np.interp(qs, c, x)


def _candidates(S, age, rating, gain, wg, exclude, year, tau, bw):
    st = S["step"]
    a = round(round(age / st) * st, 2)
    a = min(max(a, S["lo"]), S["hi"])
    got = S["by_age"].get(a)
    if got is None or not len(got[0]):
        return None, a
    allix, rsorted = got
    pos = int(np.searchsorted(rsorted, rating))
    idx = allix[max(0, pos - POOL):pos + POOL]       # nearest in rating first
    if exclude is not None:
        idx = idx[S["k"][idx] != exclude]
    dr0 = S["r"][idx] - rating
    g = S["g"][idx]
    if gain is None or math.isnan(gain):
        dg0 = np.zeros_like(dr0)
    else:
        dg0 = np.where(np.isnan(g), 2.0 * bw, g - gain) * wg
    base = dr0 * dr0 + dg0 * dg0
    if len(base) > POOL:                         # only the closest few thousand can matter
        keep = np.argpartition(base, POOL)[:POOL]
        idx, base = idx[keep], base[keep]
    o = np.argsort(base)
    idx, base = idx[o], base[o]
    era = np.exp(-np.abs(S["y"][idx] - year) / tau) if (tau and year is not None) else 1.0
    width = bw
    for _ in range(6):                           # rare players: look a bit wider
        w = np.exp(-0.5 * base / (width * width)) * era + 1e-12
        if w.sum() ** 2 / (w * w).sum() >= MIN_EFF:
            break
        width *= 1.4
    return (idx, w), a


def adjust(S, idx, d, w, rating):
    """Correct each similar player's later change for how far their rating was
    from this player's (weighted local regression), so a slightly weaker or
    stronger comparison does not push the forecast up or down."""
    x = S["r"][idx] - rating
    sw = w.sum()
    mx = (w * x).sum() / sw
    vx = (w * (x - mx) ** 2).sum() / sw
    if vx < 1.0:
        return d
    b = (w * (x - mx) * (d - (w * d).sum() / sw)).sum() / sw / vx
    b = float(np.clip(b, -1.0, 0.0))     # never assume stronger players gain more
    return d - b * x


def predict(S, age, rating, gain, k, wg, exclude=None, year=None, tau=None, bw=50.0, upto=None):
    """For each later age: the k most similar past situations whose outcome at
    that age is known, and the weighted quantiles of what they did."""
    c, a = _candidates(S, age, rating, gain, wg, exclude, year, tau, bw)
    if c is None:
        return None
    idx, w = c
    D = S["d"][idx]
    # the last age to forecast, and the k most similar players whose rating at that
    # age is known; the same players are used for every age in between, so the
    # path is one consistent group's story rather than a different group per year
    hs = S["hs"]
    last = [j for j, h in enumerate(hs) if a + h <= S["horizon"] + 1e-9 and (upto is None or h <= upto + 1e-9)]
    m = None
    for j in reversed(last):
        cand = np.nonzero(~np.isnan(D[:, j]))[0][:k]
        if len(cand) >= 25:
            m, jmax = cand, j
            break
    out, used = [], []
    if m is None:
        return dict(a=a, idx=idx, w=w, D=D, used=used, path=out, S=S)
    for j in range(jmax + 1):
        t = round(a + hs[j], 2)
        col = D[m, j]
        ok = ~np.isnan(col)
        mm = m[ok]
        vals = adjust(S, idx[mm], col[ok], w[mm], rating)
        out.append((t, [rating + float(v) for v in _wq(vals, w[mm], QS)]))
        used.append(mm)
    return dict(a=a, idx=idx, w=w, D=D, used=used, path=out, S=S)


def extend(S2, p, rating, k, wg, tau, bw, year, n=60):
    """Second step: from the junior forecast at its last age, simulate on to 30.
    Each likely outcome at that age (an earlier junior's real rating then, with
    their gain over the year before) is carried forward by the young adults who
    were most like it, so the uncertainty of both steps adds up."""
    if not p["path"]:
        return []
    j1 = len(p["path"]) - 1
    t1 = p["path"][j1][0]
    sub = p["used"][j1]
    D, w = p["D"], p["w"]
    shift = D[sub, j1] - adjust(p["S"], p["idx"][sub], D[sub, j1], w[sub], rating)
    r1 = rating + D[sub, j1] - shift
    jprev = j1 - int(round(1.0 / OUT_STEP))
    g1 = r1 - (rating + D[sub, jprev] - shift) if jprev >= 0 else np.full(len(sub), np.nan)
    ww = w[sub] / w[sub].sum()
    rng = np.random.default_rng(int(rating * 100 + t1 * 10))
    pick, times = np.unique(rng.choice(len(sub), size=n, p=ww), return_counts=True)
    samples = {}
    for s_, cnt in zip(pick, times):
        c, a = _candidates(S2, t1, float(r1[s_]), None if np.isnan(g1[s_]) else float(g1[s_]),
                           wg, None, year + (t1 - p["a"]), tau, bw)
        if c is None:
            continue
        idx, cw = c
        Dd = S2["d"][idx]
        for j, h in enumerate(S2["hs"]):
            t = round(a + h, 2)
            if t <= t1 + 1e-9:
                continue
            if t > HORIZON_END + 1e-9:
                break
            m = np.nonzero(~np.isnan(Dd[:, j]))[0][:k]
            if len(m) < 25:
                break
            vals = float(r1[s_]) + adjust(S2, idx[m], Dd[m, j], cw[m], float(r1[s_]))
            samples.setdefault(t, []).append((vals, cnt * cw[m] / cw[m].sum(), cnt))
    out = []
    for t in sorted(samples):
        parts = samples[t]
        if sum(c for _, _, c in parts) < n * 0.8:
            break
        vals = np.concatenate([v for v, _, _ in parts]); wts = np.concatenate([q for _, q, _ in parts])
        out.append((t, [float(v) for v in _wq(vals, wts, QS)], vals, wts))
    return out


def backtest(S, tr, k, wg, n=3000, seed=7, tau=None, bw=50.0):
    """Forecast past situations (leaving the player out) and score them."""
    rng = np.random.default_rng(seed)
    cand = np.nonzero((S["r"] >= 2200) & (S["a"] <= 15.5))[0]
    pick = rng.choice(cand, size=min(n, len(cand)), replace=False)
    hs = list(np.round(S["hs"], 2))
    loss, err, cover = [], {1: [], 2: [], 5: []}, {1: [], 2: [], 5: []}
    for s in pick:
        p = predict(S, S["a"][s], S["r"][s], S["g"][s], k, wg, exclude=S["k"][s],
                    year=S["y"][s], tau=tau, bw=bw, upto=5.0)
        if not p:
            continue
        for h in (1, 2, 5):
            j = hs.index(float(h))
            if j >= len(p["path"]):
                continue
            truth = S["r"][s] + S["d"][s, j]
            if np.isnan(truth):
                continue
            q = p["path"][j][1]
            err[h].append(abs(q[2] - truth))
            cover[h].append(q[0] <= truth <= q[4])
            if h <= 2:
                loss.append(sum(max(qq * (truth - v), (qq - 1) * (truth - v)) for qq, v in zip(QS, q)))
    return dict(k=k, wg=wg, tau=tau, bw=bw, pinball=float(np.mean(loss)),
                mae1=float(np.median(err[1])), mae2=float(np.median(err[2])), mae5=float(np.median(err[5])),
                cover1=float(np.mean(cover[1])), cover2=float(np.mean(cover[2])), cover5=float(np.mean(cover[5])),
                n=len(err[1]), n5=len(err[5]))


def train(S, tr, log=print):
    """Pick the settings that forecast past juniors best (one and two years ahead)."""
    best = None
    tried = []
    for bw in (60.0, 120.0):
        for k in (200, 500):
            for wg in (0.5, 1.0, 2.0):
                for tau in (None, 4.0, 2.0):
                    r = backtest(S, tr, k, wg, n=800, tau=tau, bw=bw)
                    tried.append(r)
                    log(f"  width={bw:.0f} k={k} gain weight={wg} era={tau}: score {r['pinball']:.1f}, "
                        f"median error 1y {r['mae1']:.0f} / 2y {r['mae2']:.0f} / 5y {r['mae5']:.0f}, "
                        f"80% band hits {r['cover2']:.0%} / {r['cover5']:.0%}")
                    if best is None or r["pinball"] < best["pinball"]:
                        best = r
    final = backtest(S, tr, best["k"], best["wg"], n=3000, seed=11, tau=best["tau"], bw=best["bw"])
    return final, tried


def record_by_others(db, girls):
    """Best rating anyone had by each grid age, keeping the top two holders so a
    player can be compared with everyone except themselves."""
    from .build import personal_bests, MIN_AGE
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    grid = np.round(np.arange(6.5, JUNIOR_END + STEP, STEP), 2)
    best = [(0, None), (0, None)]
    out = {}
    peaks = sorted(p for p in db._peaks if p[0] >= MIN_AGE and (not girls or p[4] == "F"))
    j = 0
    for t in grid:
        while j < len(peaks) and peaks[j][0] <= t:
            a, rt, k = peaks[j][:3]
            if k == best[0][1]:
                best[0] = (max(best[0][0], rt), k)
            elif rt > best[0][0]:
                best = [(rt, k), best[0]]
            elif k == best[1][1]:
                best[1] = (max(best[1][0], rt), k)
            elif rt > best[1][0]:
                best[1] = (rt, k)
            j += 1
        out[float(t)] = (best[0], best[1])
    return out


MIN_SHOWN = 2100            # forecast everyone under 25 rated at least this (below it there is too little to go on)
_JOB = None


def _run(i):
    return _JOB(i)


def build(db, out_dir: Path, root: Path | None = None, log=print):
    from . import young
    yd = young.load(root) if root else None
    log("forecast: collecting rating histories since 2001")
    tr = Trajectories(db, yd)
    log(f"forecast: {tr.adult_points} later ratings of juniors, {tr.extra_players} more young players from the archive")
    S = situations(tr)
    log(f"forecast: {len(S['a'])} past situations from {len(set(S['k'].tolist()))} players")
    S2 = situations(tr, lo=15.0, hi=HORIZON_END - 1.0, step=0.5, horizon=HORIZON_END)
    log(f"forecast: {len(S2['a'])} situations from age 15 on for the step to 30")
    model, tried = train(S, tr, log)
    log(f"forecast: chose width {model['bw']}, {model['k']} analogues, gain weight {model['wg']}, era {model['tau']}")
    k, wg, tau, bw = model["k"], model["wg"], model["tau"], model["bw"]
    newest = max(db.months)
    rec = {False: record_by_others(db, False), True: record_by_others(db, True)}
    hs = list(np.round(S["hs"], 2))

    def held(i, t):
        """Rating at age t for a past player, if the lists show it."""
        born = tr.Y[i][0] - tr.A[i][0]
        if born + t > tr.last_year + 0.05 or t > tr.A[i][-1] + 1.0:
            return None
        v = tr.at(i, t)
        return None if np.isnan(v) else int(v)

    def one(i):
        key = tr.keys[i]
        A, R, Y = tr.A[i], tr.R[i], tr.Y[i]
        # juniors on the newest list, and former juniors up to 25 on the newest
        # quarterly list of the archive (their adult ratings are kept per quarter)
        on_newest = abs(Y[-1] - _year(newest)) <= 0.05
        on_quarter = yd is not None and abs(Y[-1] - tr.young_last) <= 0.01
        if not (on_newest or on_quarter):
            return None
        age, rating = float(A[-1]), float(R[-1])
        if rating < MIN_SHOWN or age > MAX_AGE_SHOWN or age < 6.5:
            return None
        prev = tr.at(i, age - 1.0)
        gain = None if np.isnan(prev) else float(rating - prev)
        grown = age > 17.3            # forecast straight from young adults like them (the junior step needs half a year before 18)
        p = predict(S2 if grown else S, age, rating, gain, k, wg, exclude=i, year=float(Y[-1]), tau=tau, bw=bw)
        if not p or not p["path"]:
            return None
        ext = [] if grown else extend(S2, p, rating, k, wg, tau, bw, float(Y[-1]))
        m = tr.meta(db, key)
        girls = m.get("sex") == "F"
        D, w = p["D"], p["w"]
        ages = [t for t, _ in p["path"]]
        def reach(j):
            sub = p["used"][j]
            peak = rating + np.nanmax(np.c_[np.zeros(len(sub)), D[sub, :j + 1]], axis=1)
            ww = w[sub] / w[sub].sum()
            return {str(L): round(float(ww[peak >= L].sum()), 3) for L in LEVELS if rating < L}
        j18 = max((j for j, t in enumerate(ages) if t <= JUNIOR_END + 0.01), default=None)
        chances18 = reach(j18) if j18 is not None else {}
        path = [[t, q] for t, q in p["path"]] + [[t, q] for t, q, _, _ in ext]
        def chances_at(T):
            if grown:
                js = [j for j, t in enumerate(ages) if t <= T + 0.01]
                return reach(js[-1]) if js else {}
            e = [x for x in ext if x[0] <= T + 0.01]
            if not e:
                return {}
            _, _, vals, wts = e[-1]
            # rated at least L at that age (a good stand-in for having reached it by then)
            c = {str(L): round(float(wts[vals >= L].sum() / wts.sum()), 3) for L in LEVELS if rating < L}
            return {L: max(v, chances18.get(L, 0)) for L, v in c.items()}
        chances25 = chances_at(25.5)
        chances_end = chances_at(HORIZON_END)
        j25 = max((j for j, (t, _) in enumerate(path) if t <= 25.5 + 0.01), default=None)
        jend = len(path) - 1
        # chance of holding an age record (above everyone else's best by that age) before 18
        recs = [(lambda r: r[0][0] if r[0][1] != key else r[1][0])(rec[girls][round(round(t / STEP) * STEP, 2)])
                for t in ages if t <= JUNIOR_END + 0.01]
        p_rec = 0.0
        if j18 is not None:
            sub = p["used"][j18]
            paths = rating + D[sub, :j18 + 1]
            above = (paths > np.array(recs)[None, :]) & ~np.isnan(paths)
            p_rec = round(float((w[sub] / w[sub].sum())[above.any(axis=1)].sum()), 3)
        # the most similar past players, with how they did by 18 and 25
        analogues = []
        for s_ in p["idx"][:6]:
            SS = p["S"]
            pi = SS["k"][s_]
            pm = tr.meta(db, tr.keys[pi])
            analogues.append([pm.get("name", "?"), pm.get("fed", ""), float(SS["a"][s_]), int(SS["r"][s_]),
                              None if np.isnan(SS["g"][s_]) else int(SS["g"][s_]),
                              held(pi, JUNIOR_END), held(pi, 25.99), held(pi, HORIZON_END)])
        hist = [[round(float(a), 2), int(r)] for a, r in zip(A, R) if a >= 6][-60:]
        n_eff = [int(round(float(w[u].sum() ** 2 / (w[u] ** 2).sum()))) for u in p["used"]]
        return dict(key=key, name=m.get("name", "?"), fed=m.get("fed", ""), sex=m.get("sex", ""),
                            title=m.get("title", ""), age=round(age, 2), rating=int(rating),
                            asof=f"{int(Y[-1])}-{int(round((Y[-1] % 1) * 12)) + 1:02d}",
                            record=None if grown else p_rec,
                            gain=None if gain is None else int(gain), hist=hist,
                            path=[[t, [int(round(v)) for v in q]] for t, q in path],
                            sim_from=ages[-1] if ext else None,
                            at18=int(round(p["path"][j18][1][2])) if j18 is not None else None,
                            at25=int(round(path[j25][1][2])) if j25 is not None and path[j25][0] >= 25 else None,
                            atend=int(round(path[jend][1][2])), end=path[jend][0],
                            chances18=chances18, chances25=chances25, chances=chances_end, analogues=analogues,
                            n_eff=n_eff[-1],
                            rec=[[t, int(r)] for t, r in zip(ages, recs)])
    global _JOB
    _JOB = one
    newest_y = _year(newest)
    cand = [i for i in range(len(tr.keys)) if tr.R[i][-1] >= MIN_SHOWN and tr.A[i][-1] <= MAX_AGE_SHOWN
            and (abs(tr.Y[i][-1] - newest_y) <= 0.05 or (yd is not None and abs(tr.Y[i][-1] - tr.young_last) <= 0.01))]
    log(f"forecast: {len(cand)} players to forecast")
    import multiprocessing as mp, os
    with mp.get_context("fork").Pool(os.cpu_count() or 1) as pool:
        players = [r for r in pool.map(_run, cand, chunksize=100) if r]
    players.sort(key=lambda x: -x["rating"])
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = dict(month=f"{newest:%Y-%m}", model=model, tried=tried, situations=int(len(S["a"])),
                players_used=int(len(set(S["k"].tolist()))), adult_points=tr.adult_points, levels=LEVELS)
    # a small search index, and the forecasts themselves in shards fetched on demand
    import shutil
    shutil.rmtree(out_dir / "p", ignore_errors=True)
    (out_dir / "p").mkdir()
    shards: dict[int, dict] = {}
    for pl in players:
        shards.setdefault(shard(pl["key"]), {})[pl["key"]] = pl
    for sid, part in shards.items():
        (out_dir / "p" / f"{sid}.json").write_text(json.dumps(part, separators=(",", ":")))
    meta["shards"] = SHARDS
    (out_dir / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))
    (out_dir / "data.json").unlink(missing_ok=True)
    log(f"forecast: {len(players)} juniors forecast")
    return render(out_dir)


SHARDS = 256


def shard(key: str) -> int:
    return int(key) % SHARDS if key.isdigit() else 0


def render(out_dir: Path):
    """Write the page and the search index (built from the forecast shards, so a
    change to who is listed or what can be filtered needs no new forecasts)."""
    meta_p = out_dir / "meta.json"
    if not meta_p.exists() and (out_dir / "index.json").exists():
        meta_p.write_text(json.dumps(json.loads((out_dir / "index.json").read_text())["meta"]))
    if meta_p.exists():
        meta = json.loads(meta_p.read_text())
        rows = []
        for f in sorted((out_dir / "p").glob("*.json")):
            for pl in json.loads(f.read_text()).values():
                if pl["rating"] >= MIN_SHOWN:
                    rows.append([pl["key"], pl["name"], pl["fed"], pl["rating"], pl["age"], pl["title"],
                                 pl.get("sex", ""), pl.get("at25"), pl.get("atend")])
        rows.sort(key=lambda r: -r[3])
        meta["min_rating"] = MIN_SHOWN
        (out_dir / "index.json").write_text(json.dumps(dict(meta=meta, players=rows), separators=(",", ":")))
    html = (Path(__file__).parent / "forecast.html").read_text()
    (out_dir / "index.html").write_text(html)
    return out_dir / "index.html"
