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
    return data_dir / ("world_counts.npz" if fide.KIND == "standard" else f"world_counts_{fide.KIND}.npz")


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
    from . import archive, youngadults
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
            t = pq.read_table(f, columns=["list_date", "fide_id", "rating", "flag", "rating_type", "name", "fed", "sex", "title", "birth_year", "birth_date"])
            f.unlink()
            import pyarrow.compute as pc
            for m in list(months):
                s = t.filter(pc.and_(pc.equal(t["list_date"], m), pc.equal(t["rating_type"], "standard")))
                if s.num_rows:
                    counts[m] = count(s["fide_id"].to_pylist(), s["rating"].to_pylist(), s["flag"].to_pylist())
                    top = s.filter(pc.greater_equal(pc.cast(s["rating"], "int32"), 2200)).to_pylist()
                    youngadults.add(data_dir, m, [dict(r, byear=r["birth_year"], bdate=str(r["birth_date"] or ""), rating=int(r["rating"]))
                                                  for r in top if r["name"]], log)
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
                youngadults.add(data_dir, m, [r for r in rows if r["rating"] >= 2200], log)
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


class Peaks:
    """Every time a player beat their own best score, in age order, with the
    score they beat. For any score s, a player's first peak above it is the one
    with prev <= s < score, so counting those peaks counts players."""

    def __init__(self, history, girls=False):
        """history: (list date, key, age, score, sex), higher score = better."""
        self.p = P = [p for p in personal_bests_low(history) if not girls or p[4] == "F"]
        prev, last = [], {}
        for p in P:
            prev.append(last.get(p[2], -10**9)); last[p[2]] = p[1]
        self.age = np.array([p[0] for p in P]); self.score = np.array([p[1] for p in P])
        self.prev = np.array(prev); self.day = np.array([p[3].toordinal() for p in P])
        self.key = [p[2] for p in P]
        names, self.k = np.unique(self.key, return_inverse=True) if P else ([], np.array([], int))
        self.index = {n: i for i, n in enumerate(names)}
        self.cross: dict = {}

    def rank(self, key: str, day: dt.date, age: float, score) -> int:
        """1 + the others whose best score by that age, on lists up to `day`, was higher."""
        if score not in self.cross:                  # the peaks that crossed this score
            if len(self.cross) >= 1500:              # world ranks have many different scores
                self.cross.clear()
            i = np.nonzero((self.score > score) & (self.prev <= score))[0]
            self.cross[score] = (self.age[i], self.day[i], self.k[i])
        a, d, k = self.cross[score]
        hit = (a <= age + 1e-9) & (d <= day.toordinal())
        return 1 + int(hit.sum()) - int((hit & (k == self.index.get(key, -1))).any())

    def above(self, key: str, day: dt.date, age: float, score) -> list[tuple]:
        """Those others, each with their best peak, best first."""
        hit = np.nonzero((self.score > score) & (self.age <= age + 1e-9) & (self.day <= day.toordinal()))[0]
        best = {self.key[i]: i for i in hit}            # age order: the last one is the best
        best.pop(key, None)
        return [self.p[i] for i in sorted(best.values(), key=lambda i: -self.score[i])]

    def record(self, day: dt.date) -> list[tuple]:
        out, top = [], -10**9
        for i in np.nonzero(self.day <= day.toordinal())[0]:
            if self.score[i] > top:
                top = self.score[i]
                if out and out[-1][0] == self.age[i]:
                    out.pop()
                out.append(self.p[i])
        return out


def fill(data_dir: Path, minutes: float, log=print) -> int:
    """Rapid and blitz (fide.KIND): count the full lists, newest first. The open
    archive has classical lists only, so these come from FIDE, one at a time and
    within a time limit; what is missing is fetched next time."""
    import time
    from . import extras
    stop, new, failed = time.time() + minutes * 60, 0, 0
    counts, more = load(data_dir), set(extras.missing(data_dir))
    for d in sorted(fide.stored_months(data_dir), reverse=True):
        m = f"{d:%Y-%m}"
        if m in counts and m not in more:
            continue
        if time.time() > stop or failed >= 6:
            break
        try:
            z = fide.download_month(d.year, d.month)
            rows = fide.parse_zip(z, d.year) if z else None
            failed = 0
        except Exception as e:  # noqa: BLE001 - tried again next time
            log(f"  ! {fide.KIND} {m}: {e}")
            fide._dead_hosts.clear()
            failed += 1
            time.sleep(60)
            continue
        if not rows:
            log(f"  {fide.KIND} {m}: no list at FIDE")
            continue
        counts[m] = count([r["fide_id"] for r in rows], [r["rating"] for r in rows], [r["flag"] for r in rows])
        extras.add(data_dir, m, rows)
        new += 1
        save(data_dir, counts)
        log(f"  {fide.KIND} {m}: {int(counts[m][0])} active players rated {LOW} or more, best {LOW + int(np.nonzero(counts[m])[0].max())}")
        time.sleep(1)
    left = len({f"{d:%Y-%m}" for d in fide.stored_months(data_dir)} - set(counts))
    log(f"world counts, {fide.KIND}: {new} new lists, {left} still missing")
    return new


# In the first year of rapid and blitz ratings most strong players had none yet, so a
# place in the world meant little: number 1000 was rated 2263 in September 2012 and
# about 2400 from the summer of 2013 on
FROM = "2013-07"


def ready(data_dir: Path) -> bool:
    """Whether (nearly) every stored list of this kind is counted, the newest one too:
    with gaps, someone could hold a record only because a rival's list is missing."""
    have, want = load(data_dir), {f"{d:%Y-%m}" for d in fide.stored_months(data_dir)}
    return bool(want) and max(want) in have and len(want - set(have)) <= 0.03 * len(want)


def world_ranks(data_dir: Path):
    """A function (list date, rating) -> world rank, or None where it is unknown."""
    counts = load(data_dir)

    def wr(ld, rating) -> int | None:
        m = f"{ld:%Y-%m}"
        c = counts.get(PARTIAL.get(m, m))
        # men below the lists' floor were not published, so a lower rating (only
        # women had one) has no honest place on the world ranking
        if c is None or (fide.KIND != "standard" and m < FROM) or rating < (2200 if m < "1993-07" else 2000 if m < "2001-01" else LOW):
            return None
        return 1 + int(c[min(rating, HIGH - 1) + 1 - LOW])
    return wr


def world_history(db, wr) -> list[tuple]:
    return [(ld, k, a, -w, sx) for (ld, k, a, rt, sx) in db.history if (w := wr(ld, rt)) is not None]


class Held:
    """The best place in the world held at each age (it can go down), like
    build.record_line does for ratings."""

    def __init__(self, db, wr):
        self.db, iv = db, db._intervals()
        known: dict = {}
        self.w = np.array([known[q] if q in known else known.setdefault(q, wr(q[0], q[1]) or 0)
                           for q in zip(iv["dates"], iv["rating"].tolist())], np.int64)

    def line(self, d: dt.date, girls: bool) -> list:
        from . import build
        iv, days = self.db._intervals(), build.MAX_DAYS + 2
        idx, start, end, _ = self.db._active(d, girls)
        start, end = np.maximum(start, 0), np.minimum(end, days)
        ok = (self.w[idx] > 0) & (end > start)
        idx, start, end = idx[ok], start[ok], end[ok]
        code = self.w[idx] * (1 << 32) + idx                  # the lowest code is the best place
        none = np.iinfo(np.int64).max
        level = np.frexp(end - start)[1] - 1                  # each stretch = two overlapping powers of two
        best = np.full(days, none)
        for k in range(int(level.max(initial=0)), -1, -1):
            m, size = level == k, 1 << k
            if k < int(level.max(initial=0)):                  # hand the longer stretches down
                best[size:] = np.minimum(best[size:], up[:-size].copy())
            np.minimum.at(best, start[m], code[m])
            np.minimum.at(best, end[m] - size, code[m])
            up = best.copy()
        out, prev = [], None
        for day in range(int(build.MIN_AGE * 365.25), build.MAX_DAYS + 1):
            if best[day] == none:
                continue
            w, i = int(best[day] >> 32), int(best[day] & 0xFFFFFFFF)
            if w != prev:
                prev = w
                out.append([round(day / 365.25, 2), w, self.db.meta.get(iv["keys"][iv["key"][i]], {}).get("name", "")])
        return out


CANDIDATES = {"open": 600, "girls": 300}     # rank by rating a junior must have to be looked at


def export(db, dirs: list[Path], data_dir: Path, log=print) -> None:
    """data/world/YYYY-MM.json: every month's tables ranked by world rank at the
    age, in the same form as the normal tables, and data/world/above/ with who
    stood higher. The page switches between the two."""
    from .build import change, display_name
    wr = world_ranks(data_dir)
    if wr(max(db.months), 2500) is None:
        raise RuntimeError("no world counts for the newest list yet")
    hist = world_history(db, wr)
    peaks, held = {"open": Peaks(hist), "girls": Peaks(hist, girls=True)}, Held(db, wr)
    keys: set[str] = set()
    months = json.loads((dirs[0] / "index.json").read_text())
    by = {f"{d:%Y-%m}": d for d in db.months}
    ranks: dict[tuple, dict] = {}

    def ranked(m: str, which: str) -> dict:
        if (m, which) not in ranks:
            d, out = by[m], {}
            if wr(d, 2500) is not None:
                normal = db.ranks(d, which == "girls")
                for r in db.eligible(d):
                    key = str(r["fide_id"])
                    if normal.get(key, 10**6) <= CANDIDATES[which] and (w := wr(d, r["rating"])) is not None:
                        out[key] = peaks[which].rank(key, d, r["age"], -w)
            ranks[(m, which)] = out
        return ranks[(m, which)]

    done = []
    for m in months:
        d = by.get(m)
        if d is None or wr(d, 2500) is None:
            log(f"world rank: no counts for {m}")
            continue
        page = json.loads((dirs[0] / f"{m}.json").read_text())
        cmp = page.get("compared_to") or {}
        out = {"date": page["date"], "generated": page["generated"], "compared_to": cmp}
        above = {}
        info = {str(r["fide_id"]): r for r in db.eligible(d)}
        for which, size in (("open", OPEN_SIZE), ("girls", GIRLS_SIZE)):
            now, before = ranked(m, which), {}
            for span in ("month", "year"):
                pm = (cmp.get(span) or "")[:7]
                before[span] = ranked(pm, which) or None if pm in by else None
            rows, above[which] = [], {}
            for key, rank in now.items():
                if rank > size:
                    continue
                r = info[key]; w = wr(d, r["rating"])
                rows.append(dict(fide_id=r["fide_id"], name=display_name(r["name"]), title=r["title"], fed=r["fed"],
                                 rating=r["rating"], world=w, age=round(r["age"], 2), bday_known=r["bday_known"], rank=rank,
                                 d_month=change(rank, before["month"], key), d_year=change(rank, before["year"], key)))
                if rank > 1:
                    above[which][key] = [[db.meta[p[2]]["name"], db.meta[p[2]]["fed"], int(-p[1]), round(p[0], 2), f"{p[3]:%Y-%m}"]
                                         for p in peaks[which].above(key, d, r["age"], -w)[:size]]
                if m == months[-1]:
                    keys.add(key)
            rows.sort(key=lambda r: (r["rank"], r["world"]))
            out[which] = rows
            out[which + "_record"] = held.line(d, which == "girls")
            out[which + "_best"] = [[round(p[0], 2), int(-p[1]), db.meta[p[2]]["name"]] for p in peaks[which].record(d)]
        for x in dirs:
            (x / "world" / "above").mkdir(parents=True, exist_ok=True)
            (x / "world" / f"{m}.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
            (x / "world" / "above" / f"{m}.json").write_text(json.dumps(above, ensure_ascii=False, separators=(",", ":")))
        done.append(m)
    add_players(db, dirs, keys)
    export_milestones(db, dirs, data_dir, write=False)
    log(f"world rank: {len(done)} months, newest {done[-1]}: {len(out['open'])} open, {len(out['girls'])} girls")


PLACES = [10000, 5000, 2000, 1000, 500, 200, 100, 50, 20, 10]


def export_milestones(db, dirs: list[Path], data_dir: Path, log=print, write=True) -> None:
    """world_milestones.json: the youngest to reach each place in the world, and
    who could beat them, in the form of milestones.json. The chances are for the
    rating that place takes on the newest list ("target")."""
    wr = world_ranks(data_dir)
    newest = max(db.months)
    first: dict[tuple, tuple] = {}
    for (ld, k, a, s, sx) in sorted(world_history(db, wr), key=lambda h: h[2]):
        for t in PLACES:
            if -s > t:
                break
            first.setdefault((t, k), (a, k, -s, ld, sx))
    now = {k: (a, rt, sx) for (ld, k, a, rt, sx) in db.history if ld == newest}
    out = {"thresholds": PLACES, "open": {}, "girls": {}, "challengers": {"open": {}, "girls": {}}, "targets": {},
           "list_date": f"{newest:%Y-%m-%d}"}
    keys = set()
    people: dict = {}
    full: dict = {a: {"open": {}, "girls": {}} for a in ("18", "21", "25")}      # everyone, for the longer lists
    for t in PLACES:
        target = next(r for r in range(LOW, HIGH) if wr(newest, r) <= t)
        out["targets"][str(t)] = target
        for lab in ("open", "girls"):
            every = sorted(v for (tt, k), v in first.items() if tt == t and (lab == "open" or v[4] == "F"))
            rows = every[:SHOWN]
            full["18"][lab][str(t)] = every
            out[lab][str(t)] = [[db.meta[k]["name"], db.meta[k]["fed"], round(a, 2), int(w), f"{ld:%Y-%m}", k] for a, k, w, ld, sx in rows]
            keys |= {v[1] for v in rows}
            if not rows or t == PLACES[0] or fide.KIND != "standard":   # no forecasts for rapid and blitz          # as for 2100: too little data that low for a fair list
                continue
            c = [[db.meta[k]["name"], db.meta[k]["fed"], round(a, 3), int(rt), target - int(rt), k, bool(db.meta[k].get("bk"))]
                 for k, (a, rt, sx) in now.items()
                 if (lab == "open" or sx == "F") and rt < target <= rt + 400 and a < rows[0][0] and (t, k) not in first]
            c.sort(key=lambda x: x[4] / max(rows[0][0] - x[2], 0.02))
            out["challengers"][lab][str(t)] = dict(record_age=round(rows[0][0], 2), holder=out[lab][str(t)][0][0], target=target,
                                                   players=[x for i, x in enumerate(c) if i < 40 or x[4] <= 100])
    # the years after 18 are only filled in for classical chess
    out["by"] = {} if fide.KIND != "standard" else {str(limit): older(db, first, data_dir, limit, keys, people, full[str(limit)]) for limit in (21, 25)}
    out["totals"] = {a: {lab: {t: len(v) for t, v in x.items()} for lab, x in y.items()} for a, y in full.items()}
    add_players(db, dirs, keys)
    if not write:                       # only give them player pages (before export_histories)
        return
    for x in dirs:
        (x / "world_all.json").write_text(everyone(db, full, people, {p["key"] for p in json.loads((x / "players.json").read_text())}))
        (x / "world_milestones.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    log("youngest to each world rank written")


SHOWN = 30             # rows that come with the page; the rest is in world_all.json
MOST = 250             # the longest list anyone can ask for


def everyone(db, full: dict, people: dict, pages: set) -> str:
    """The first MOST rows of all lists, small: {"players": [[name, fed, key or ""]], age: {list:
    {place: [[player, age, rank, month], ...]}}}. Months count from January 1970."""
    from .build import display_name
    at: dict = {}
    names = []

    def index(k):
        if k not in at:
            at[k] = len(names)
            m = db.meta.get(k)
            names.append([m["name"], m["fed"], k if k in pages else ""] if m else [display_name(people[k]["name"]), people[k]["fed"], ""])
        return at[k]
    out = {a: {lab: {t: [[index(k), round(age, 2), int(w), (ld.year - 1970) * 12 + ld.month - 1] for age, k, w, ld, sx in v[:MOST]]
                     for t, v in x.items()} for lab, x in y.items()} for a, y in full.items()}
    return json.dumps(dict(out, players=names), ensure_ascii=False, separators=(",", ":"))


def older(db, first: dict, data_dir: Path, limit: int, keys: set, people: dict, full: dict) -> dict:
    """The same lists with a higher age limit. What happened before 18 comes from
    the junior lists, the years after that from data/young_adults.csv."""
    from . import youngadults
    from .build import display_name
    from .rank import age_at, norm_name
    known = {(v[0], v[1]): k for k, v in db.ident.items() if k in db.meta}
    got = {(t, k): v for (t, k), v in first.items() if t <= youngadults.PLACE}
    for r in youngadults.load(data_dir):
        nm = norm_name(r["name"])
        fid = str(r["fide_id"])
        k = known.get((nm, r["byear"])) or (fid if r["month"] >= "2001" and fid in db.ident and db.ident[fid][1] == r["byear"] else f"{nm}|{r['byear']}")
        b, exact = db.bdays.get(int(r["fide_id"]) if str(r["fide_id"]).isdigit() else -1, r["name"], r["byear"])
        if not exact and r["bdate"]:
            b = dt.date.fromisoformat(r["bdate"])
        ld = dt.date(int(r["month"][:4]), int(r["month"][5:7]), 1)
        a = age_at(b, ld)
        if a >= limit:
            continue
        people.setdefault(k, r)
        for t in PLACES:
            if t <= youngadults.PLACE and r["rank"] <= t and ((t, k) not in got or a < got[t, k][0]):
                got[t, k] = (a, k, r["rank"], ld, r["sex"])
    out: dict = {"open": {}, "girls": {}}
    for t in PLACES:
        if t > youngadults.PLACE:
            continue
        for lab in out:
            full[lab][str(t)] = sorted(v for (tt, k), v in got.items() if tt == t and (lab == "open" or v[4] == "F"))
            rows = full[lab][str(t)][:SHOWN]
            out[lab][str(t)] = []
            for a, k, w, ld, sx in rows:
                m = db.meta.get(k)
                name, fed = (m["name"], m["fed"]) if m else (display_name(people[k]["name"]), people[k]["fed"])
                out[lab][str(t)].append([name, fed, round(a, 2), int(w), f"{ld:%Y-%m}", k if m else ""])
                if m:
                    keys.add(k)
    return out


def export_histories(db, dirs: list[Path], data_dir: Path | None, log=print) -> None:
    """player_eras.json: for every rating point on the player pages, the prodigy
    rank in the player's own time (only lists up to then; open, girls), the world
    rank, and the prodigy rank by world rank in their own time (open, girls);
    then the same four ranks counted today, against everyone who came later too."""
    wr = world_ranks(data_dir) if data_dir else (lambda ld, r: None)
    peaks, girls = Peaks(db.history), Peaks(db.history, girls=True)
    hist = world_history(db, wr) if data_dir else []
    wpeaks, wgirls = Peaks(hist), Peaks(hist, girls=True)
    ages = {(k, f"{ld:%Y-%m}"): (ld, a) for (ld, k, a, rt, sx) in db.history}
    today = max(h[0] for h in db.history)
    for x in dirs:
        out = {}
        for p in json.loads((x / "players.json").read_text()):
            e, g, w, we, wg = [], [], [], [], []
            ne, ng, nwe, nwg = [], [], [], []
            for a, rt, m in p["pts"]:
                ld, age = ages.get((p["key"], m), (dt.date(int(m[:4]), int(m[5:]), 1), a))
                e.append(peaks.rank(p["key"], ld, age, rt)); w.append(wr(ld, rt) or 0)
                we.append(wpeaks.rank(p["key"], ld, age, -w[-1]) if w[-1] else 0)
                ne.append(peaks.rank(p["key"], today, age, rt))
                nwe.append(wpeaks.rank(p["key"], today, age, -w[-1]) if w[-1] else 0)
                if p.get("sex") == "F":
                    g.append(girls.rank(p["key"], ld, age, rt))
                    wg.append(wgirls.rank(p["key"], ld, age, -w[-1]) if w[-1] else 0)
                    ng.append(girls.rank(p["key"], today, age, rt))
                    nwg.append(wgirls.rank(p["key"], today, age, -w[-1]) if w[-1] else 0)
            out[p["key"]] = [e, g, w, we, wg, ne, ng, nwe, nwg] if any(w) else [e, g, [], [], [], ne, ng, [], []]
        (x / "player_eras.json").write_text(json.dumps(out, separators=(",", ":")))
    log(f"ranks in their own time: {len(out)} players")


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


def export_ages(db, dirs: list[Path], data_dir: Path | None = None, log=print) -> None:
    """ages.json: the highest rating (and, with data_dir, the best world rank)
    anyone has had while 6, 7, ... 17 years old."""
    out, keys = {}, set()
    for pre, history in (("", db.history), ("w_", world_history(db, world_ranks(data_dir)) if data_dir else [])):
        if not history:
            continue
        best: dict[tuple, tuple] = {}
        for (ld, k, a, s, sx) in history:
            t = (int(a), k)
            if t not in best or (s, -a) > (best[t][0], -best[t][1]):
                best[t] = (s, a, ld, sx)
        for which in ("open", "girls"):
            tab = out[pre + which] = {}
            for age in AGES:
                rows = sorted(((v, k) for (y, k), v in best.items() if y == age and (which == "open" or v[3] == "F")),
                              key=lambda x: (-x[0][0], x[0][1]))[:AGES_TOP]
                tab[str(age)] = [[db.meta[k]["name"], db.meta[k]["fed"], int(abs(v[0])), int(v[1] * 100) / 100, f"{v[2]:%Y-%m}", k]
                                 for v, k in rows]
                keys |= {k for _, k in rows}
    for d in dirs:
        (d / "ages.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    add_players(db, dirs, keys)
    log("best at each age written")
