"""World rank at an age: the second prodigy ranking.

A rating of 2500 was worth more in 1990 than it is today, because the whole
rating scale moves. A place on the world ranking does not have that problem, so
here every junior is compared by how high they stood in the world at that age.

World rank = 1 + the number of active players (all ages) rated higher on the
same FIDE list. data/world_counts.npz holds, for every list, how many active
players were rated `r` or more, for r = 1800..3000. It is filled from the
open archive (pipeline/archive.py) and, for newer lists, straight from FIDE.

The prodigy rank is then worked out exactly like the normal one, with "best
world rank by that age" in place of "best rating by that age".
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np

from . import fide

LOW, HIGH = 1800, 3000
OPEN_SIZE, GIRLS_SIZE = 100, 50
# FIDE's July lists of these years held only the players whose rating had changed
PARTIAL = {"1971-07": "1972-07", "1978-07": "1978-01", "1979-07": "1979-01", "1980-07": "1980-01"}


def _path(data_dir: Path) -> Path:
    return data_dir / "world_counts.npz"


def load(data_dir: Path) -> dict[str, np.ndarray]:
    p = _path(data_dir)
    if not p.exists():
        return {}
    z = np.load(p)
    return dict(zip(z["months"].tolist(), z["counts"]))


def save(data_dir: Path, counts: dict) -> None:
    ms = sorted(counts)
    np.savez_compressed(_path(data_dir), months=np.array(ms), counts=np.array([counts[m] for m in ms], np.int32))


def count(ids, ratings, flags) -> np.ndarray:
    """counts[j] = active players rated LOW + j or more."""
    r = np.array([x or 0 for x in ratings]); act = np.array(["i" not in (f or "").lower() for f in flags])
    ids = np.array([i or 0 for i in ids])
    keep = act & (r >= LOW)
    r, ids = np.clip(r[keep], LOW, HIGH), ids[keep]
    real = ids > 0                                   # a player listed twice counts once
    _, first = np.unique(ids[real], return_index=True)
    r = np.concatenate([r[real][first], r[~real]])
    h = np.bincount(r - LOW, minlength=HIGH - LOW + 1)
    return np.cumsum(h[::-1])[::-1].astype(np.int32)


def refresh(data_dir: Path, log=print) -> int:
    """Count every stored classical list that has no counts yet."""
    from . import archive
    import pyarrow.parquet as pq
    counts = load(data_dir)
    want = [f"{d:%Y-%m}" for d in fide.stored_months(data_dir)]
    missing = [m for m in want if m not in counts]
    new = 0
    for year in sorted({m[:4] for m in missing}):
        months = [m for m in missing if m[:4] == year]
        try:
            f = archive._download(f"fide-{year}.bin")
        except Exception as e:  # noqa: BLE001 - try FIDE instead
            log(f"  ! archive: {e}"); f = None
        if f:
            t = pq.read_table(f, columns=["list_date", "fide_id", "rating", "flag", "rating_type"])
            f.unlink()
            import pyarrow.compute as pc
            for m in list(months):
                s = t.filter(pc.and_(pc.equal(t["list_date"], m), pc.equal(t["rating_type"], "standard")))
                if s.num_rows:
                    counts[m] = count(s["fide_id"].to_pylist(), s["rating"].to_pylist(), s["flag"].to_pylist())
                    months.remove(m); new += 1
        for m in months:
            rows = None
            try:
                z = fide.download_month(int(m[:4]), int(m[5:]))
                rows = fide.parse_zip(z, int(m[:4])) if z else None
            except Exception as e:  # noqa: BLE001 - tried again next time
                log(f"  ! {m}: {e}")
            if rows:
                counts[m] = count([r["fide_id"] for r in rows], [r["rating"] for r in rows], [r["flag"] for r in rows])
                new += 1
            else:
                log(f"  world counts: nothing for {m} yet")
        if new:
            save(data_dir, counts)
    log(f"world counts: {new} new lists, {len(counts)} in all")
    return new


def add_players(db, dirs: list[Path], keys: set) -> None:
    """Give everyone in the extra tables a player page too."""
    for d in dirs:
        p = d / "players.json"
        have = json.loads(p.read_text())
        missing = {k for k in keys if k in db.meta} - {x["key"] for x in have}
        if not missing:
            continue
        pts: dict[str, set] = {k: set() for k in missing}
        for (ld, k, a, rt, sx) in db.history:
            if k in missing:
                pts[k].add((round(a, 2), rt, f"{ld:%Y-%m}"))
        have += [{**db.meta[k], "key": k, "pts": [list(x) for x in sorted(pts[k])]} for k in sorted(missing) if pts[k]]
        p.write_text(json.dumps(have, ensure_ascii=False, separators=(",", ":")))


def export(db, dirs: list[Path], data_dir: Path, log=print) -> None:
    """world.json: the newest list's juniors ranked by world rank at their age."""
    from .build import display_name
    counts = load(data_dir)
    newest = max(db.months)
    if f"{newest:%Y-%m}" not in counts:
        raise RuntimeError(f"no world counts for {newest:%Y-%m} yet")

    def wr(ld, rating) -> int | None:
        m = f"{ld:%Y-%m}"
        c = counts.get(PARTIAL.get(m, m))
        # men below the lists' floor were not published, so a lower rating (only
        # women had one) has no honest place on the world ranking
        if c is None or rating < (2200 if m < "1993-07" else 2000 if m < "2001-01" else LOW):
            return None
        return 1 + int(c[min(rating, HIGH - 1) + 1 - LOW])

    # the ranking code wants "higher is better": BIG - world rank, on a scale it can hold
    hist, missing = [], set()
    for (ld, k, a, rt, sx) in db.history:
        w = wr(ld, rt)
        if w is None:
            if f"{ld:%Y-%m}" not in counts:
                missing.add(f"{ld:%Y-%m}")
        else:
            hist.append((ld, k, a, -w, sx))
    if missing:
        log("world rank: lists without counts:", ", ".join(sorted(missing)))
    pk = personal_bests_low(hist)
    out = {"month": f"{newest:%Y-%m}", "missing": sorted(missing), "lists": {}}
    keys = set()
    for which, size in (("open", OPEN_SIZE), ("girls", GIRLS_SIZE)):
        girls = which == "girls"
        P = [p for p in pk if not girls or p[4] == "F"]
        A = np.array([p[0] for p in P]); W = np.array([-p[1] for p in P]); K = [p[2] for p in P]
        KI = np.unique(K, return_inverse=True)[1]
        normal = db.ranks(newest, girls)
        rows = []
        for r in db.eligible(newest):
            key = str(r["fide_id"])
            if (girls and r["sex"] != "F") or key not in normal:
                continue
            w = wr(newest, r["rating"])
            hit = (W < w) & (A <= r["age"] + 1e-9)
            others = np.unique(KI[hit])
            if len(others) - 1 >= size or w is None:
                continue
            best: dict[str, int] = {}
            for i in np.nonzero(hit)[0]:
                if K[i] != key and (K[i] not in best or W[i] < W[best[K[i]]]):
                    best[K[i]] = i
            if len(best) >= size:
                continue
            top = sorted(best.values(), key=lambda i: W[i])
            keys.add(key)
            rows.append(dict(fide_id=r["fide_id"], name=display_name(r["name"]), title=r["title"], fed=r["fed"],
                             rating=r["rating"], age=round(r["age"], 2), bday_known=r["bday_known"], world=w,
                             rank=1 + len(best), normal=normal[key],
                             above=[[db.meta[K[i]]["name"], db.meta[K[i]]["fed"], int(W[i]), round(float(A[i]), 2),
                                     f"{P[i][3]:%Y-%m}"] for i in top[:40]]))
        rows.sort(key=lambda r: (r["rank"], r["age"]))
        out["lists"][which] = rows
    for d in dirs:
        (d / "world.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    add_players(db, dirs, keys)
    log("world rank:", ", ".join(f"{k} {len(v)}" for k, v in out["lists"].items()))


def personal_bests_low(history) -> list[tuple]:
    """Like build.personal_bests, for scores below zero."""
    by: dict[str, list] = {}
    for (ld, k, a, s, sx) in history:
        by.setdefault(k, []).append((a, s, k, ld, sx))
    out = []
    for pts in by.values():
        pts.sort()
        best = None
        for p in pts:
            if best is None or p[1] > best:
                best = p[1]; out.append(p)
    out.sort()
    return out


AGES, AGES_TOP = range(6, 18), 25


def export_ages(db, dirs: list[Path], log=print) -> None:
    """ages.json: the highest rating anyone has had while 6, 7, ... 17 years old."""
    best: dict[tuple, tuple] = {}
    for (ld, k, a, rt, sx) in db.history:
        t = (int(a), k)
        if t not in best or (rt, -a) > (best[t][0], -best[t][1]):
            best[t] = (rt, a, ld, sx)
    out, keys = {"open": {}, "girls": {}}, set()
    for which in out:
        for age in AGES:
            rows = sorted(((v, k) for (y, k), v in best.items() if y == age and (which == "open" or v[3] == "F")),
                          key=lambda x: (-x[0][0], x[0][1]))[:AGES_TOP]
            out[which][str(age)] = [[db.meta[k]["name"], db.meta[k]["fed"], v[0], int(v[1] * 100) / 100, f"{v[2]:%Y-%m}", k] for v, k in rows]
            keys |= {k for _, k in rows}
    for d in dirs:
        (d / "ages.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    add_players(db, dirs, keys)
    log("best at each age written")
