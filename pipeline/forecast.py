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

Output: site/forecast/data.json and site/forecast/index.html. It is published on
GitHub Pages only (the Cloudflare upload leaves the forecast/ folder out).
"""
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

STEP = 0.25                 # grid of ages for situations and forecasts (years)
FROM = dt.date(2001, 1, 1)  # modern lists: every junior with a rating is listed
MIN_RATING = 1600           # analogues must be at least this strong
HORIZON_END = 17.99
LEVELS = (2300, 2400, 2500, 2600, 2700)
QS = (0.1, 0.25, 0.5, 0.75, 0.9)


def _year(d: dt.date) -> float:
    return d.year + (d.timetuple().tm_yday - 1) / 365.25


class Trajectories:
    def __init__(self, db):
        per = {}
        for (ld, k, a, rt, sx) in db.history:
            if ld >= FROM:
                per.setdefault(k, []).append((a, rt, _year(ld)))
        self.last_year = _year(max(db.months))
        self.keys, self.A, self.R, self.Y = [], [], [], []
        for k, pts in per.items():
            pts.sort()
            self.keys.append(k)
            self.A.append(np.array([p[0] for p in pts]))
            self.R.append(np.array([p[1] for p in pts], dtype=float))
            self.Y.append(np.array([p[2] for p in pts]))
        self.index = {k: i for i, k in enumerate(self.keys)}

    def at(self, i, t):
        """Rating held at age t (from the last list before t), nan if none yet."""
        j = np.searchsorted(self.A[i], t, side="right") - 1
        return np.where(j >= 0, self.R[i][np.maximum(j, 0)], np.nan)


def situations(tr: Trajectories):
    """Every (player, grid age) whose future up to 18 is fully in the lists."""
    grid = np.round(np.arange(6.5, 17.5 + 1e-9, STEP), 2)
    hs = np.round(np.arange(STEP, 11.5 + 1e-9, STEP), 2)
    rows_k, rows_a, rows_r, rows_g, rows_y, outs = [], [], [], [], [], []
    for i, k in enumerate(tr.keys):
        A, Y = tr.A[i], tr.Y[i]
        born = Y[0] - A[0]
        if born + 18 > tr.last_year:          # future not observed yet
            continue
        ok = grid[(grid >= A[0]) & (grid <= A[-1] + 0.5) & (born + grid >= _year(FROM) + 1)]
        if not len(ok):
            continue
        cur = tr.at(i, ok)
        keep = cur >= MIN_RATING
        ok, cur = ok[keep], cur[keep]
        if not len(ok):
            continue
        prev = tr.at(i, ok - 1.0)
        fut_t = np.minimum(ok[:, None] + hs[None, :], HORIZON_END)
        fut = tr.at(i, fut_t.ravel()).reshape(fut_t.shape)
        fut[ok[:, None] + hs[None, :] > HORIZON_END + STEP] = np.nan
        rows_k += [i] * len(ok)
        rows_a.append(ok); rows_y.append(born + ok); rows_r.append(cur); rows_g.append(cur - prev); outs.append(fut - cur[:, None])
    S = dict(k=np.array(rows_k), a=np.concatenate(rows_a), r=np.concatenate(rows_r),
             g=np.concatenate(rows_g), y=np.concatenate(rows_y), d=np.vstack(outs), hs=hs)
    S["by_age"] = {a: np.nonzero(np.isclose(S["a"], a))[0] for a in grid}
    return S


def _wq(x, w, qs):
    o = np.argsort(x); x, w = x[o], w[o]
    c = np.cumsum(w); c /= c[-1]
    return np.interp(qs, c, x)


def neighbours(S, age, rating, gain, k, wg, exclude=None, year=None, tau=None, bw=50.0):
    a = round(round(age / STEP) * STEP, 2)
    a = min(max(a, 6.5), 17.5)
    idx = S["by_age"].get(a)
    if idx is None or not len(idx):
        return None, a
    if exclude is not None:
        idx = idx[S["k"][idx] != exclude]
    dr = (S["r"][idx] - rating) / bw
    g = S["g"][idx]
    if gain is None or math.isnan(gain):
        dg = np.zeros_like(dr)
    else:
        dg = np.where(np.isnan(g), 2.0, (g - gain) / bw) * wg
    dist = dr * dr + dg * dg
    n = min(k, len(idx))
    sel = np.argpartition(dist, n - 1)[:n]
    w = np.exp(-0.5 * dist[sel]) + 1e-12
    if tau and year is not None:
        w = w * np.exp(-np.abs(S['y'][idx[sel]] - year) / tau)
    return (idx[sel], w, dist[sel]), a


def predict(S, age, rating, gain, k, wg, exclude=None, year=None, tau=None, bw=50.0):
    nb, a = neighbours(S, age, rating, gain, k, wg, exclude, year, tau, bw)
    if nb is None:
        return None
    idx, w, _ = nb
    D = S["d"][idx]
    hs = S["hs"]
    out = []
    for j, h in enumerate(hs):
        t = a + h
        if t > HORIZON_END + 1e-9:
            break
        col = D[:, j]; m = ~np.isnan(col)
        if m.sum() < 10:
            break
        out.append((round(t, 2), [rating + v for v in _wq(col[m], w[m], QS)]))
    return dict(a=a, idx=idx, w=w, path=out)


def backtest(S, tr, k, wg, n=3000, seed=7, tau=None, bw=50.0):
    """Forecast past situations (leaving the player out) and score them."""
    rng = np.random.default_rng(seed)
    cand = np.nonzero((S["r"] >= 2200) & (S["a"] <= 15.5))[0]
    pick = rng.choice(cand, size=min(n, len(cand)), replace=False)
    hs = S["hs"]
    want = [int(round(h / STEP)) - 1 for h in (1.0, 2.0)]
    loss, err, cover = [], {1: [], 2: []}, {1: [], 2: []}
    for s in pick:
        p = predict(S, S["a"][s], S["r"][s], S["g"][s], k, wg, exclude=S["k"][s], year=S["y"][s], tau=tau, bw=bw)
        if not p:
            continue
        for h, j in zip((1, 2), want):
            if j >= len(p["path"]):
                continue
            truth = S["r"][s] + S["d"][s, j]
            if np.isnan(truth):
                continue
            q = p["path"][j][1]
            err[h].append(abs(q[2] - truth))
            cover[h].append(q[0] <= truth <= q[4])
            loss.append(sum(max(qq * (truth - v), (qq - 1) * (truth - v)) for qq, v in zip(QS, q)))
    return dict(k=k, wg=wg, tau=tau, bw=bw, pinball=float(np.mean(loss)),
                mae1=float(np.median(err[1])), mae2=float(np.median(err[2])),
                cover1=float(np.mean(cover[1])), cover2=float(np.mean(cover[2])),
                n=len(err[1]))


def train(S, tr, log=print):
    best = None
    tried = []
    for bw in (30.0, 60.0, 120.0):
        for k in (200, 800):
            for wg in (0.5, 1.0, 2.0):
                for tau in (None, 4.0, 2.0):
                    r = backtest(S, tr, k, wg, n=1500, tau=tau, bw=bw)
                    tried.append(r)
                    log(f"  width={bw:.0f} k={k} gain weight={wg} era={tau}: score {r['pinball']:.1f}, "
                        f"median error 1y {r['mae1']:.0f} / 2y {r['mae2']:.0f}, 80% band hits {r['cover2']:.0%}")
                    if best is None or r["pinball"] < best["pinball"]:
                        best = r
    final = backtest(S, tr, best["k"], best["wg"], n=5000, seed=11, tau=best["tau"], bw=best["bw"])
    return final, tried


def record_by_others(db, girls):
    """Best rating anyone had by each grid age, keeping the top two holders so a
    player can be compared with everyone except themselves."""
    from .build import personal_bests, MIN_AGE
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    grid = np.round(np.arange(6.5, HORIZON_END + STEP, STEP), 2)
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


def build(db, out_dir: Path, log=print):
    log("forecast: collecting junior trajectories since 2001")
    tr = Trajectories(db)
    S = situations(tr)
    log(f"forecast: {len(S['a'])} past situations from {len(set(S['k'].tolist()))} players")
    model, tried = train(S, tr, log)
    log(f"forecast: chose width {model['bw']}, {model['k']} analogues, gain weight {model['wg']}, era {model['tau']}")
    k, wg, tau, bw = model["k"], model["wg"], model["tau"], model["bw"]
    newest = max(db.months)
    rec = {False: record_by_others(db, False), True: record_by_others(db, True)}
    players = []
    for i, key in enumerate(tr.keys):
        A, R, Y = tr.A[i], tr.R[i], tr.Y[i]
        if abs(Y[-1] - _year(newest)) > 0.05:          # not on the newest list
            continue
        age, rating = float(A[-1]), float(R[-1])
        if rating < 2100 or age > 17.5:
            continue
        prev = tr.at(i, age - 1.0)
        gain = None if np.isnan(prev) else float(rating - prev)
        p = predict(S, age, rating, gain, k, wg, year=float(Y[-1]), tau=tau, bw=bw)
        if not p or not p["path"]:
            continue
        m = db.meta.get(key, {})
        girls = m.get("sex") == "F"
        D = S["d"][p["idx"]]
        w = p["w"] / p["w"].sum()
        steps = len(p["path"])
        paths = rating + D[:, :steps]
        last = np.array([row[~np.isnan(row)][-1] if (~np.isnan(row)).any() else rating for row in paths])
        peak18 = np.nanmax(np.c_[paths, np.full(len(paths), rating)], axis=1)
        chances = {str(L): round(float(w[peak18 >= L].sum()), 3) for L in LEVELS if rating < L}
        # chance of holding an age record (above everyone else's best by that age) later on
        ages = [t for t, _ in p["path"]]
        recs = np.array([(lambda r: r[0][0] if r[0][1] != key else r[1][0])(rec[girls][round(round(t / STEP) * STEP, 2)])
                         for t in ages])
        above = (paths > recs[None, :]) & ~np.isnan(paths)
        p_rec = round(float(w[above.any(axis=1)].sum()), 3)
        # the most similar past players, with how they did by 18
        order = np.argsort(-p["w"])[:6]
        analogues = []
        for s in p["idx"][order]:
            pk = tr.keys[S["k"][s]]
            pm = db.meta.get(pk, {})
            r18 = float(tr.at(S["k"][s], HORIZON_END))
            analogues.append([pm.get("name", "?"), pm.get("fed", ""), float(S["a"][s]), int(S["r"][s]),
                              None if np.isnan(S["g"][s]) else int(S["g"][s]), int(r18)])
        hist = [[round(float(a), 2), int(r)] for a, r in zip(A, R) if a >= 6][-60:]
        players.append(dict(key=key, name=m.get("name", "?"), fed=m.get("fed", ""), sex=m.get("sex", ""),
                            title=m.get("title", ""), age=round(age, 2), rating=int(rating),
                            gain=None if gain is None else int(gain), hist=hist,
                            path=[[t, [int(round(v)) for v in q]] for t, q in p["path"]],
                            at18=int(round(float(np.average(last, weights=w)))),
                            chances=chances, record=p_rec, analogues=analogues,
                            n_eff=int(round(float(p['w'].sum() ** 2 / (p['w'] ** 2).sum()))),
                            rec=[[t, int(r)] for t, r in zip(ages, recs)]))
    players.sort(key=lambda x: -x["rating"])
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = dict(month=f"{newest:%Y-%m}", model=model, tried=tried, situations=int(len(S["a"])),
                players_used=int(len(set(S["k"].tolist()))), levels=LEVELS)
    (out_dir / "data.json").write_text(json.dumps(dict(meta=meta, players=players), separators=(",", ":")))
    log(f"forecast: {len(players)} juniors forecast")
    return render(out_dir)


def render(out_dir: Path):
    html = (Path(__file__).parent / "forecast.html").read_text()
    (out_dir / "index.html").write_text(html)
    return out_dir / "index.html"
