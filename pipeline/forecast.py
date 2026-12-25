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


FEATS = ("g", "g2", "dp", "act")


def features(tr: Trajectories, i: int, ages):
    """What, besides age and rating, says something about a player's next years:
    g   gain over the last year,
    g2  gain over the last two years,
    dp  how far below their own best rating so far they are,
    act how often their rating changed over the last year (0 = not playing)."""
    A, R = tr.A[i], tr.R[i]
    ages = np.atleast_1d(np.asarray(ages, dtype=float))
    cur = tr.at(i, ages)
    g = cur - tr.at(i, ages - 1.0)
    g2 = cur - tr.at(i, ages - 2.0)
    best = np.maximum.accumulate(R)
    j = np.searchsorted(A, ages, side="right") - 1
    dp = np.where(j >= 0, best[np.maximum(j, 0)] - cur, np.nan)
    changed = np.r_[False, np.diff(R) != 0]
    cum = np.cumsum(changed)
    j0 = np.searchsorted(A, ages - 1.0, side="right") - 1
    n_lists = j - np.maximum(j0, 0)
    n_changes = np.where(j >= 0, cum[np.maximum(j, 0)], 0) - np.where(j0 >= 0, cum[np.maximum(j0, 0)], 0)
    act = np.where((j0 >= 0) & (n_lists > 0), n_changes / np.maximum(n_lists, 1), np.nan)
    return dict(g=g, g2=g2, dp=dp, act=act)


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
        F = features(tr, i, ok)
        t = ok[:, None] + hs[None, :]
        fut = tr.at(i, np.minimum(t, horizon).ravel()).reshape(t.shape)
        fut[t > horizon + 1e-9] = np.nan
        fut[born + t > tr.last_year + 0.05] = np.nan        # not happened yet
        fut[t > A[-1] + 1.0] = np.nan                          # no longer on the lists
        rows_k += [i] * len(ok)
        rows_a.append(ok); rows_y.append(born + ok); rows_r.append(cur); rows_g.append(F)
        outs.append((fut - cur[:, None]).astype(np.float32))
    S = dict(k=np.array(rows_k), a=np.concatenate(rows_a), r=np.concatenate(rows_r),
             y=np.concatenate(rows_y), d=np.vstack(outs), hs=hs)
    for f in FEATS:
        S[f] = np.concatenate([F[f] for F in rows_g])
    by = {}
    for a in grid:                      # each age's situations, sorted by rating
        ix = np.nonzero(np.isclose(S["a"], a))[0]
        o = np.argsort(S["r"][ix], kind="stable")
        by[a] = (ix[o], S["r"][ix[o]])
    S["by_age"] = by
    S["lo"], S["hi"], S["step"], S["horizon"] = lo, hi, step, horizon
    return S


def _wq(x, w, qs, spread=1.0):
    o = np.argsort(x); x, w = x[o], w[o]
    c = np.cumsum(w); c /= c[-1]
    q = np.interp(qs, c, x)
    if spread != 1.0:          # calibrated: widen or narrow the band around the middle
        q = q[2] + spread * (q - q[2])
    return q


DEFAULT = dict(k=500, bw=120.0, wg=2.0, w2=0.0, wp=0.0, wa=0.0, tau=4.0, c=1.0)


def _candidates(S, age, q, P, exclude, year):
    """The past situations most like q (a dict of rating and FEATS) at this age,
    with their weights."""
    st = S["step"]
    a = round(round(age / st) * st, 2)
    a = min(max(a, S["lo"]), S["hi"])
    got = S["by_age"].get(a)
    if got is None or not len(got[0]):
        return None, a
    allix, rsorted = got
    rating, bw = q["r"], P["bw"]
    pos = int(np.searchsorted(rsorted, rating))
    idx = allix[max(0, pos - POOL):pos + POOL]       # nearest in rating first
    if exclude is not None:
        idx = idx[S["k"][idx] != exclude]
    base = (S["r"][idx] - rating) ** 2
    for f, wkey, scale in (("g", "wg", 1.0), ("g2", "w2", 1.0), ("dp", "wp", 1.0), ("act", "wa", bw)):
        wt = P.get(wkey, 0.0)
        v = q.get(f)
        if not wt or v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        x = S[f][idx]
        base = base + (np.where(np.isnan(x), 2.0 * bw, (x - v) * scale) * wt) ** 2
    if len(base) > POOL:                         # only the closest few thousand can matter
        keep = np.argpartition(base, POOL)[:POOL]
        idx, base = idx[keep], base[keep]
    o = np.argsort(base)
    idx, base = idx[o], base[o]
    tau = P.get("tau")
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


def predict(S, age, q, P, exclude=None, year=None, upto=None):
    """Forecast from the k most similar past situations whose rating at the last
    age is known; the same group is used for every age in between, so the path
    is one consistent group's story rather than a different group per year."""
    c, a = _candidates(S, age, q, P, exclude, year)
    if c is None:
        return None
    idx, w = c
    D = S["d"][idx]
    rating = q["r"]
    hs = S["hs"]
    last = [j for j, h in enumerate(hs) if a + h <= S["horizon"] + 1e-9 and (upto is None or h <= upto + 1e-9)]
    m = None
    for j in reversed(last):
        cand = np.nonzero(~np.isnan(D[:, j]))[0][:P["k"]]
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
        out.append((t, [rating + float(v) for v in _wq(vals, w[mm], QS, P.get("c", 1.0))]))
        used.append(mm)
    return dict(a=a, idx=idx, w=w, D=D, used=used, path=out, S=S)


def extend(S2, p, q, P2, year, n=60):
    """Second step: from the junior forecast at its last age, simulate on to 30.
    Each likely outcome at that age (an earlier junior's real rating and recent
    history then) is carried forward by the young adults who were most like it,
    so the uncertainty of both steps adds up."""
    if not p["path"]:
        return []
    rating = q["r"]
    j1 = len(p["path"]) - 1
    t1 = p["path"][j1][0]
    sub = p["used"][j1]
    S, D, w = p["S"], p["D"], p["w"]
    shift = D[sub, j1] - adjust(S, p["idx"][sub], D[sub, j1], w[sub], rating)
    r1 = rating + D[sub, j1] - shift

    def back(years):
        jb = j1 - int(round(years / OUT_STEP))
        return r1 - (rating + D[sub, jb] - shift) if jb >= 0 else np.full(len(sub), np.nan)
    g1, g2 = back(1.0), back(2.0)
    ww = w[sub] / w[sub].sum()
    rng = np.random.default_rng(int(rating * 100 + t1 * 10))
    pick, times = np.unique(rng.choice(len(sub), size=n, p=ww), return_counts=True)
    samples = {}
    for s_, cnt in zip(pick, times):
        q1 = dict(r=float(r1[s_]), g=float(g1[s_]), g2=float(g2[s_]), dp=None, act=None)
        c, a = _candidates(S2, t1, q1, P2, None, year + (t1 - p["a"]))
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
            m = np.nonzero(~np.isnan(Dd[:, j]))[0][:P2["k"]]
            if len(m) < 25:
                break
            vals = q1["r"] + adjust(S2, idx[m], Dd[m, j], cw[m], q1["r"])
            samples.setdefault(t, []).append((vals, cnt * cw[m] / cw[m].sum(), cnt))
    out = []
    for t in sorted(samples):
        parts = samples[t]
        if sum(c for _, _, c in parts) < n * 0.8:
            break
        vals = np.concatenate([v for v, _, _ in parts]); wts = np.concatenate([q_ for _, q_, _ in parts])
        out.append((t, [float(v) for v in _wq(vals, wts, QS, P2.get("c", 1.0))], vals, wts))
    return out


def peak_of(path, rating, age):
    """Where the middle forecast is highest: [age, rating], or None if it never
    gets above today's rating."""
    best = max(path, key=lambda x: x[1][2])
    if best[1][2] <= rating + 5:
        return None
    # the first age it gets within a few points of that height (the plateau's start)
    for t, q_ in path:
        if q_[2] >= best[1][2] - 5:
            return [t, int(round(best[1][2]))]


def query(S, s):
    return dict(r=float(S["r"][s]), **{f: float(S[f][s]) for f in FEATS})


def backtest(S, P, n=1500, seed=7, ages=(6.5, 15.5)):
    """Forecast past situations (leaving the player out) and score them against
    what really happened 1, 2 and 5 years later."""
    rng = np.random.default_rng(seed)
    cand = np.nonzero((S["r"] >= 2200) & (S["a"] >= ages[0]) & (S["a"] <= ages[1]))[0]
    pick = rng.choice(cand, size=min(n, len(cand)), replace=False)
    hs = list(np.round(S["hs"], 2))
    loss, err, cover = [], {1: [], 2: [], 5: []}, {1: [], 2: [], 5: []}
    for s in pick:
        p = predict(S, S["a"][s], query(S, s), P, exclude=S["k"][s], year=S["y"][s], upto=5.0)
        if not p:
            continue
        for h in (1, 2, 5):
            j = hs.index(float(h))
            if j >= len(p["path"]):
                continue
            truth = S["r"][s] + S["d"][s, j]
            if np.isnan(truth):
                continue
            qv = p["path"][j][1]
            err[h].append(abs(qv[2] - truth))
            cover[h].append(qv[0] <= truth <= qv[4])
            loss.append(sum(max(qq * (truth - v), (qq - 1) * (truth - v)) for qq, v in zip(QS, qv)))
    med = lambda x: float(np.median(x)) if x else float("nan")
    avg = lambda x: float(np.mean(x)) if x else float("nan")
    return dict(P, pinball=avg(loss), mae1=med(err[1]), mae2=med(err[2]), mae5=med(err[5]),
                cover1=avg(cover[1]), cover2=avg(cover[2]), cover5=avg(cover[5]), n=len(err[1]), n5=len(err[5]))


GRID = dict(k=(200, 500, 1000), bw=(60.0, 120.0, 200.0), wg=(0.0, 1.0, 2.0, 3.0), w2=(0.0, 0.5, 1.0, 2.0),
            wp=(0.0, 0.5, 1.0, 2.0), wa=(0.0, 1.0, 2.0, 4.0), tau=(None, 8.0, 4.0, 2.0))


def train(S, log=print, ages=(6.5, 15.5), name="juniors"):
    """Pick the settings that forecast past players best, one setting at a time
    (two rounds), scored on 1, 2 and 5 years ahead."""
    P = dict(DEFAULT)
    base = backtest(S, P, ages=ages)
    log(f"  {name}: start score {base['pinball']:.1f}")
    tried = [base]
    for rnd in range(2):
        for key, values in GRID.items():
            for v in values:
                if v == P[key]:
                    continue
                r = backtest(S, dict(P, **{key: v}), ages=ages)
                tried.append(r)
                if r["pinball"] < base["pinball"] - 0.05:
                    P, base = dict(P, **{key: v}), r
                    log(f"  {name}: {key}={v} -> score {r['pinball']:.1f}")
    # calibrate the band: 8 in 10 real outcomes should fall inside it
    best_c, gap = 1.0, None
    for c in (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4):
        r = backtest(S, dict(P, c=c), ages=ages)
        g_ = abs(r["cover2"] - 0.8) + abs(r["cover5"] - 0.8)
        if gap is None or g_ < gap:
            best_c, gap = c, g_
    P["c"] = best_c
    log(f"  {name}: band width x{best_c}")
    final = backtest(S, P, n=4000, seed=11, ages=ages)
    first = backtest(S, DEFAULT, n=4000, seed=11, ages=ages)
    final["before"] = {k_: first[k_] for k_ in ("pinball", "mae1", "mae2", "mae5", "cover2", "cover5")}
    log(f"  {name}: median error 1y {first['mae1']:.0f}->{final['mae1']:.0f}, 2y {first['mae2']:.0f}->{final['mae2']:.0f}, "
        f"5y {first['mae5']:.0f}->{final['mae5']:.0f}; band hits {final['cover2']:.0%}/{final['cover5']:.0%}")
    return final, tried


ML_COLS = ("a", "r", "g", "g2", "dp", "act", "y")


def train_ml(S, hmax, log=print, rows=600_000, seed=3):
    """Gradient-boosted quantile models (LightGBM) for the change in rating
    h years ahead, from the same features as the analogue model. Tested on players
    it had not seen, averaging it with the analogue model cut the typical 5-year
    error for juniors rated 2200+ from 71 to 58 points (tools/ml_experiment.py)."""
    import lightgbm as lgb
    rng = np.random.default_rng(seed)
    sel = np.nonzero(S["r"] >= 1700)[0]
    hs = S["hs"]
    nh = min(len(hs), int(round(hmax / OUT_STEP)))
    X, y = [], []
    for _ in range(6):
        j = rng.integers(0, nh, size=len(sel))
        t = S["d"][sel, j]
        ok = ~np.isnan(t)
        s_, jj = sel[ok], j[ok]
        X.append(np.c_[np.stack([S[c][s_] for c in ML_COLS], axis=1), hs[jj]])
        y.append(t[ok])
    X = np.vstack(X).astype(np.float32); y = np.concatenate(y).astype(np.float32)
    if len(y) > rows:
        keep = rng.choice(len(y), rows, replace=False)
        X, y = X[keep], y[keep]
    w = np.where(X[:, 1] >= 2200, 3.0, 1.0).astype(np.float32)
    models = []
    for q in QS:
        m = lgb.LGBMRegressor(objective="quantile", alpha=q, n_estimators=350, learning_rate=0.08,
                              num_leaves=31, min_child_samples=300, subsample=0.8, subsample_freq=1,
                              colsample_bytree=0.9, verbose=-1, n_jobs=-1, random_state=seed)
        m.fit(X, y, sample_weight=w)
        models.append(m)
    log(f"forecast: machine-learning model trained on {len(y):,} examples")
    return models


def ml_paths(models, S, items):
    """items: list of (key, grid age, feature dict). Returns key -> (ages, quantiles)."""
    hs = S["hs"]
    rows_, meta = [], []
    for key, a, f in items:
        js = [j for j, h in enumerate(hs) if a + h <= S["horizon"] + 1e-9]
        for j in js:
            rows_.append([a, f["r"], f["g"], f["g2"], f["dp"], f["act"], f["y"], hs[j]])
        meta.append((key, a, len(js)))
    if not rows_:
        return {}
    X = np.array(rows_, dtype=np.float32)
    Q = np.sort(np.stack([m.predict(X) for m in models], axis=1), axis=1)
    out, pos = {}, 0
    for key, a, n in meta:
        out[key] = ({round(a + float(h), 2): Q[pos + j] for j, h in enumerate(hs[:n])})
        pos += n
    return out


LIKELY = ((0.6, "Very likely"), (0.3, "Likely"), (0.1, "Unlikely"), (0.0, "Very unlikely"))


OFFSETS = list(range(0, 160, 10))      # live rating above the list: chance at each step


def chance_by(S, tr, P, i, target, by_age, offset=0.0):
    """Share of the most similar past juniors who reached `target` before `by_age`
    (with `offset` points added to today's rating, for live ratings)."""
    A = tr.A[i]
    age = float(A[-1])
    F = features(tr, i, [age])
    q = dict(r=float(tr.R[i][-1]) + offset, **{f: float(F[f][0]) for f in FEATS})
    if offset:
        q["g"] = q["g"] + offset if not math.isnan(q["g"]) else q["g"]
    c, a = _candidates(S, age, q, P, i, float(tr.Y[i][-1]))
    if c is None:
        return None
    idx, w = c
    hs = S["hs"]
    left = by_age - age                     # real time left (not the rounded age)
    if left <= 0:
        return 0.0
    D = S["d"][idx]

    def share(j, part=1.0):
        """Share who got there within hs[j] years (part: of that gain, when less time is left)."""
        known = np.nonzero(~np.isnan(D[:, j]))[0][:P["k"]]
        if len(known) < 25:
            return None
        gain = np.nanmax(np.c_[np.zeros(len(known)), D[known, :j + 1]], axis=1) * part
        ww = w[known] / w[known].sum()
        return float(ww[q["r"] + gain >= target - 0.5].sum())
    if left < hs[0]:
        return share(0, left / hs[0])
    # outcomes are known at half-year steps: weigh the steps on either side
    j = max(n for n, h in enumerate(hs) if h <= left + 1e-9)
    p0 = share(j)
    p1 = share(j + 1) if j + 1 < len(hs) else None
    if p0 is None or p1 is None:
        return p0
    return p0 + (max(p1, p0) - p0) * (left - hs[j]) / (hs[j + 1] - hs[j])


def graphs(S) -> int:
    """How many past juniors' rating histories the chances are worked out from."""
    return int(len(np.unique(S["k"])))


def add_challenger_chances(S, tr, P, site_dirs, log=print):
    """Label each player in "Who could beat it" with how likely that is."""
    n = 0
    for f in [d / "data" / name for d in site_dirs for name in ("milestones.json", "world_milestones.json")]:
        if not f.exists():
            continue
        ms = json.loads(f.read_text())
        ms["graphs"] = graphs(S)
        for lab, by_t in (ms.get("challengers") or {}).items():
            for t, C in by_t.items():
                goal = C.get("target") or int(t)
                for pl in C["players"]:
                    i = tr.index.get(str(pl[5]))
                    p = chance_by(S, tr, P, i, goal, C["record_age"]) if i is not None else None
                    curve = None
                    if p is not None:
                        curve = [round(p, 3)] + [round(chance_by(S, tr, P, i, goal, C["record_age"], o) or 0, 3)
                                                 for o in OFFSETS[1:] if o < pl[4] + 10]
                    pl[7:] = [None if p is None else round(p, 3),
                              None if p is None else next(lbl for lim, lbl in LIKELY if p >= lim), curve]
                    n += p is not None
                C["players"].sort(key=lambda x: -(x[7] if len(x) > 7 and x[7] is not None else -1))
                # always keep those close to the rating: a good month live changes their chance a lot
                C["players"] = [x for n_, x in enumerate(C["players"]) if n_ < 25 or x[4] <= 100]      # the page shows 10, re-sorted with live ratings
                C["labels"] = [[lim, lbl] for lim, lbl in LIKELY]
        f.write_text(json.dumps(ms, ensure_ascii=False, separators=(",", ":")))
    log(f"forecast: chances for {n} record challengers")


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
ML: dict = {}          # key -> {age: change quantiles} from the machine-learning model


def _run(i):
    return _JOB(i)


def prepare(db, root: Path, log=print) -> dict:
    """The rating histories and the trained models. Training takes minutes and
    gives the same answer until there is a new list or the model's own code
    changes, so the result is kept in .cache/model.pkl."""
    import pickle
    from . import young
    from .parts import Parts
    yd = young.load(root)
    log("forecast: collecting rating histories since 2001")
    tr = Trajectories(db, yd)
    log(f"forecast: {tr.adult_points} later ratings of juniors, {tr.extra_players} more young players from the archive")
    S = situations(tr)
    S2 = situations(tr, lo=15.0, hi=HORIZON_END - 1.0, step=0.5, horizon=HORIZON_END)
    log(f"forecast: {len(S['a'])} past situations from {len(set(S['k'].tolist()))} players, {len(S2['a'])} from age 15 on")
    key = Parts.of(f"{max(db.months)}", tr.young_last if yd is not None else None, Trajectories, features, situations,
                   _wq, _candidates, adjust, predict, query, backtest, train, train_ml, GRID, DEFAULT, FEATS,
                   ML_COLS, QS, STEP, OUT_STEP, POOL, MIN_EFF, MIN_RATING, HORIZON_END, JUNIOR_END, RESCALE_FROM)
    store = root / ".cache" / "model.pkl"
    if store.exists():
        with open(store, "rb") as f:
            m = pickle.load(f)
        if m["key"] == key:
            log("forecast: trained models kept from last time")
            return dict(m, tr=tr, S=S, S2=S2, yd=yd)
    model, _ = train(S, log, ages=(6.5, 15.5), name="juniors")
    model2, _ = train(S2, log, ages=(18.0, 24.5), name="young adults")
    P1 = {k_: model[k_] for k_ in DEFAULT}
    P2 = {k_: model2[k_] for k_ in DEFAULT}
    log(f"forecast: juniors {P1}; young adults {P2}")
    try:
        ML1, ML2 = train_ml(S, 11.5, log), train_ml(S2, 12.0, log)
    except Exception as e:                       # lightgbm missing: analogues only
        log(f"forecast: machine-learning model skipped ({e})")
        ML1 = ML2 = None
    m = dict(key=key, model=model, model2=model2, P1=P1, P2=P2, ML1=ML1, ML2=ML2)
    if ML1 is not None:
        store.parent.mkdir(parents=True, exist_ok=True)
        with open(store, "wb") as f:
            pickle.dump(m, f)
    return dict(m, tr=tr, S=S, S2=S2, yd=yd)


def build(db, out_dir: Path, prep: dict, log=print):
    tr, S, S2, yd = prep["tr"], prep["S"], prep["S2"], prep["yd"]
    model, model2, P1, P2, ML1, ML2 = (prep[k_] for k_ in ("model", "model2", "P1", "P2", "ML1", "ML2"))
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
        F = features(tr, i, [age])
        q = dict(r=rating, **{f: float(F[f][0]) for f in FEATS})
        gain = None if math.isnan(q["g"]) else q["g"]
        grown = age > 17.3            # forecast straight from young adults like them (the junior step needs half a year before 18)
        p = predict(S2 if grown else S, age, q, P2 if grown else P1, exclude=i, year=float(Y[-1]))
        if not p or not p["path"]:
            return None
        ext = [] if grown else extend(S2, p, q, P2, float(Y[-1]))
        # average with the machine-learning forecast where it has one; shift the
        # simulation after 18 (and the chances) by how much that moved the middle
        shift = {}
        mlp = ML.get(key)
        if mlp:
            for n_, (t, qv) in enumerate(p["path"]):
                mq = mlp.get(round(t, 2))
                if mq is None:
                    continue
                b = sorted((np.array(qv) + rating + mq) / 2)
                shift[n_] = b[2] - qv[2]
                p["path"][n_] = (t, [float(v) for v in b])
            if ext and shift:
                d_end = shift[max(shift)]
                ext = [(t, [v + d_end for v in qv], vals + d_end, wts) for t, qv, vals, wts in ext]
        m = tr.meta(db, key)
        girls = m.get("sex") == "F"
        D, w = p["D"], p["w"]
        ages = [t for t, _ in p["path"]]
        def reach(j):
            sub = p["used"][j]
            peak = rating + np.nanmax(np.c_[np.zeros(len(sub)), D[sub, :j + 1]], axis=1) + shift.get(j, 0.0)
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
                            path=[[t, [int(round(v)) for v in q_]] for t, q_ in path],
                            peak=peak_of(path, rating, age),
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
    ML.clear()
    if ML1 is not None:
        it1, it2 = [], []
        for i in cand:
            age = float(tr.A[i][-1])
            F = features(tr, i, [age])
            f = dict(r=float(tr.R[i][-1]), y=float(tr.Y[i][-1]), **{k_: float(F[k_][0]) for k_ in FEATS})
            if age > 17.3:
                a = min(max(round(round(age / S2["step"]) * S2["step"], 2), S2["lo"]), S2["hi"])
                it2.append((tr.keys[i], a, f))
            else:
                a = min(max(round(round(age / S["step"]) * S["step"], 2), S["lo"]), S["hi"])
                it1.append((tr.keys[i], a, f))
        ML.update(ml_paths(ML1, S, it1)); ML.update(ml_paths(ML2, S2, it2))
    import multiprocessing as mp, os
    with mp.get_context("fork").Pool(os.cpu_count() or 1) as pool:
        players = [r for r in pool.map(_run, cand, chunksize=100) if r]
    players.sort(key=lambda x: -x["rating"])
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = dict(month=f"{newest:%Y-%m}", model=model, model_adult=model2, situations=int(len(S["a"])),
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
