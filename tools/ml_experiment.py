"""Does machine learning forecast ratings better than the nearest-analogue model?

Trains gradient-boosted quantile models (LightGBM) on past situations and
compares both models on players neither has seen (one in five players held
out, by FIDE id). Run: python tools/ml_experiment.py
"""
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline import build, forecast, young  # noqa: E402

QS = forecast.QS
P_JUN = dict(k=500, bw=120.0, wg=3.0, w2=0.0, wp=2.0, wa=4.0, tau=2.0, c=0.9)
P_ADU = dict(k=200, bw=120.0, wg=3.0, w2=1.0, wp=0.0, wa=1.0, tau=4.0, c=1.0)
COLS = ["a", "r", "g", "g2", "dp", "act", "y", "h"]


def rows(S, sel, hmax, rng, per=6):
    """(features, target) for situations `sel`, a few random horizons each."""
    hs = S["hs"]
    X, yv = [], []
    nh = min(len(hs), int(round(hmax / forecast.OUT_STEP)))
    for _ in range(per):
        j = rng.integers(0, nh, size=len(sel))
        t = S["d"][sel, j]
        ok = ~np.isnan(t)
        s, jj = sel[ok], j[ok]
        X.append(np.c_[S["a"][s], S["r"][s], S["g"][s], S["g2"][s], S["dp"][s], S["act"][s], S["y"][s], hs[jj]])
        yv.append(t[ok])
    return np.vstack(X).astype(np.float32), np.concatenate(yv).astype(np.float32)


def train_lgb(X, y, w, log):
    import lightgbm as lgb
    models = []
    for q in QS:
        t = time.time()
        m = lgb.LGBMRegressor(objective="quantile", alpha=q, n_estimators=350, learning_rate=0.08,
                              num_leaves=31, min_child_samples=300, subsample=0.8, subsample_freq=1,
                              colsample_bytree=0.9, verbose=-1, n_jobs=-1)
        m.fit(X, y, sample_weight=w)
        models.append(m)
        log(f"    quantile {q}: {time.time() - t:.0f}s")
    return models


def evaluate(S, test, models, P, ages, log, name):
    rng = np.random.default_rng(11)
    cand = test[(S["r"][test] >= 2200) & (S["a"][test] >= ages[0]) & (S["a"][test] <= ages[1])]
    pick = rng.choice(cand, size=min(2500, len(cand)), replace=False)
    hs = list(np.round(S["hs"], 2))
    res = {m: {h: dict(err=[], cov=[], pin=[]) for h in (1, 2, 5)} for m in ("analogues", "ml", "blend")}
    for h in (1, 2, 5):
        j = hs.index(float(h))
        truth = S["r"][pick] + S["d"][pick, j]
        ok = ~np.isnan(truth)
        s_ok = pick[ok]; tr_ = truth[ok]
        X = np.c_[S["a"][s_ok], S["r"][s_ok], S["g"][s_ok], S["g2"][s_ok], S["dp"][s_ok], S["act"][s_ok],
                  S["y"][s_ok], np.full(len(s_ok), h)].astype(np.float32)
        ml = np.sort(np.stack([m.predict(X) for m in models], axis=1), axis=1) + S["r"][s_ok][:, None]
        for n, s in enumerate(s_ok):
            p = forecast.predict(S, S["a"][s], forecast.query(S, s), P, exclude=S["k"][s], year=S["y"][s], upto=5.0)
            if not p or j >= len(p["path"]):
                continue
            kn = np.array(p["path"][j][1])
            for mname, qv in (("analogues", kn), ("ml", ml[n]), ("blend", (kn + ml[n]) / 2)):
                r = res[mname][h]
                r["err"].append(abs(qv[2] - tr_[n]))
                r["cov"].append(qv[0] <= tr_[n] <= qv[4])
                r["pin"].append(sum(max(q * (tr_[n] - v), (q - 1) * (tr_[n] - v)) for q, v in zip(QS, qv)))
    log(f"  {name} (held-out players, rated 2200+):")
    out = {}
    for mname, byh in res.items():
        line = " ".join(f"{h}y err {np.median(v['err']):.0f} band {np.mean(v['cov']):.0%}" for h, v in byh.items())
        score = np.mean([x for v in byh.values() for x in v["pin"]])
        out[mname] = score
        log(f"    {mname:10s} score {score:6.1f} | {line} | n={len(byh[1]['err'])}")
    return out


def main(log=print):
    build.use_method("chesscom")
    db = build.Database(ROOT / "data")
    tr = forecast.Trajectories(db, young.load(ROOT))
    S = forecast.situations(tr)
    S2 = forecast.situations(tr, lo=15.0, hi=forecast.HORIZON_END - 1.0, step=0.5, horizon=forecast.HORIZON_END)
    rng = np.random.default_rng(3)
    for name, SS, ages, hmax, P in (("juniors", S, (6.5, 15.5), 11.5, P_JUN), ("young adults", S2, (18.0, 24.5), 12.0, P_ADU)):
        import zlib
        held = np.array([zlib.crc32(tr.keys[k].encode()) % 5 == 0 for k in range(len(tr.keys))])
        test = np.nonzero(held[SS["k"]])[0]
        train = np.nonzero(~held[SS["k"]] & (SS["r"] >= 1700))[0]
        X, y = rows(SS, train, hmax, rng)
        if len(y) > 600_000:
            keep = rng.choice(len(y), 600_000, replace=False)
            X, y = X[keep], y[keep]
        w = np.where(X[:, 1] >= 2200, 3.0, 1.0).astype(np.float32)     # care most about strong players
        log(f"{name}: training on {len(y):,} examples")
        models = train_lgb(X, y, w, log)
        evaluate(SS, test, models, P, ages, log, name)


if __name__ == "__main__":
    main()
