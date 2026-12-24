"""Live ratings: how this month's tables would look if FIDE made a new list today.

Source: Lichess broadcasts (https://lichess.org/api) for who played whom, and
FIDE's own lists for the ratings. For every official broadcast Lichess lists the
players with their FIDE id and a rating change. That change is only a first
estimate, because Lichess uses the players' newest ratings. FIDE uses the ratings
that were in force when the tournament started, so for juniors near the tables
the games are fetched one by one and worked out again FIDE's way (pd, change).

What counts: a tournament goes on the next list if it ends after the current
list's closing date (3 days before the list). Tournaments longer than 30 days
(leagues) are reported to FIDE in parts, so there each game counts by its own
date. Tournaments from the last rating period that FIDE has not rated yet are
found by comparing with the change on the list (not_yet_rated).

Two parts:
  export_base()  monthly, with the tables: every junior who is on the tables or
                 could get there with a good month, and the best ratings of
                 everyone in history that they are compared with.
  update()       hourly: fetch the broadcasts, write live.json (the tables) and
                 games.json (every game behind a change).
The files live on the repository's `live` branch, so the hourly job does not
have to publish the whole site; the page reads them from there.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

SITE = "https://lichess.org"
UA = "prodigy-index (github.com/massivokoffino-design/Prodigy-watch)"
REACH = 200           # points a junior could gain in a month (who is kept in the base)
SPARE = 1.6           # how far below the tables' last rank the comparison data goes
SIZES = {"open": 100, "girls": 50}
MAX_DETAILS = 400     # player pages asked from Lichess per run, at most
BUDGET = 13 * 60      # seconds a run may use before it stops asking and saves what it has
_T0 = time.time()


def spent() -> float:
    return time.time() - _T0

LONG = 30             # days: longer events are rated in parts
KINDS = ("standard", "rapid", "blitz")


# ------------------------------------------------------------------ monthly part

def _cutoffs(pk, size: int, step=0.1) -> list[float]:
    """Rating needed for rank `size` at age 0, step, 2*step ..."""
    best, i, out, a = {}, 0, [], 0.0
    while a <= 18.0 + step:
        while i < len(pk) and pk[i][0] <= a:
            best[pk[i][2]] = max(best.get(pk[i][2], 0), pk[i][1]); i += 1
        v = sorted(best.values(), reverse=True)
        out.append(v[size - 1] if len(v) >= size else 0)
        a = round(a + step, 6)
    return out


def export_base(db, site_dir: Path, out: Path, kind: str = "standard", log=print) -> None:
    from .build import personal_bests, display_name, change, months_back, JUNIOR_AGE
    from .rank import Point, prodigy_ranks
    newest = max(db.months)
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    months = sorted(db.months)
    prev_month = months[-2] if len(months) > 1 else None
    prev = {k: rt for (ld, k, a, rt, sx) in db.history if ld == prev_month}
    year = db.nearest(months_back(newest, 12))
    juniors = [r for r in db.lists[newest] if r["age"] < JUNIOR_AGE]
    part = {"v": 2, "month": f"{newest:%Y-%m}", "prev_month": f"{prev_month:%Y-%m}" if prev_month else None,
            "peaks": {}, "kids": {}}
    alive = {k for (ld, k, a, rt, sx) in db.history}      # without the entries removed as wrong
    for which, size in SIZES.items():
        girls = which == "girls"
        pk = [p for p in db._peaks if p[3] <= newest and (not girls or p[4] == "F")]
        cut = _cutoffs(pk, int(size * SPARE))
        kid = {}
        rows = [[round(a, 4), rt, kid.setdefault(k, len(kid)), int(k) if k.isdigit() else 0]
                for (a, rt, k, ld, sx) in pk if rt >= cut[max(0, int(a * 10))] - 10]
        part["peaks"][which] = {"a": [r[0] for r in rows], "r": [r[1] for r in rows], "k": [r[2] for r in rows],
                                "id": [r[3] for r in rows]}
        mine = [r for r in juniors if not girls or r["sex"] == "F"]
        pts = [Point(k, a, rt) for (a, rt, k, ld, sx) in pk]
        now = db.ranks(newest, girls)
        ago = db.ranks(year, girls) if year and year != newest else None
        could = prodigy_ranks(pts, [(str(r["fide_id"]), r["age"], r["rating"] + REACH) for r in mine], presorted=True)
        for r in mine:
            key = str(r["fide_id"])
            if key not in alive or could[key] > size:
                continue
            e = part["kids"].setdefault(key, dict(
                name=display_name(r["name"]), title=r["title"], fed=r["fed"], f=int(r["sex"] == "F"),
                age=round(r["age"], 4), bk=int(bool(r["bday_known"])), rating=r["rating"], prev=prev.get(key), rank={}, year={}))
            if key in now:
                e["rank"][which] = now[key]
                e["year"][which] = change(now[key], ago, key)
    out.mkdir(parents=True, exist_ok=True)
    p = out / "live_base.json"
    base = json.loads(p.read_text()) if p.exists() else {}
    if "kinds" not in base:
        base = {"kinds": {}}
    base["kinds"][kind] = part
    p.write_text(json.dumps(base, separators=(",", ":")))
    log(f"live: {kind} base written for {newest:%Y-%m}: {len(part['kids'])} juniors, "
        f"{sum(len(v['a']) for v in part['peaks'].values())} best ratings")


# ------------------------------------------------------------------- hourly part

def _get(path: str, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(SITE + path, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:              # Lichess asks to wait a minute
                time.sleep(61)
                continue
            if e.code in (400, 404):     # e.g. a page past the last one
                return None
            raise
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def closing_of(d: dt.date) -> dt.datetime:
    """FIDE rates a tournament on a list if it ended by 3 days before it."""
    return dt.datetime.combine(d - dt.timedelta(days=3), dt.time(23, 59), dt.timezone.utc)


def fetch(since: dt.datetime, log=print, store=None) -> dict[str, dict]:
    """Broadcasts that are live or ended after `since`:
    tour id -> {name, url, end (ISO or None), players: {kind: {fide id: [change, games]}}}."""
    def ended(b):
        d = (b.get("tour") or {}).get("dates") or []
        return dt.datetime.fromtimestamp(d[-1] / 1000, dt.timezone.utc) if d else None

    # the same order as lichess.org/broadcast: live ones, then finished, newest first
    tours, seen = [], set()
    for page in range(1, 21):
        top = _get(f"/api/broadcast/top?page={page}") or {}
        past = (top.get("past") or {}).get("currentPageResults") or []
        for b in (top.get("active") or []) + past:
            tid = (b.get("tour") or {}).get("id")
            if tid and tid not in seen:
                seen.add(tid); tours.append(b)
        last = ended(past[-1]) if past else None
        if not (top.get("past") or {}).get("nextPage") or (last and last < since):
            break
        time.sleep(1)
    # broadcasts added by hand (data/live_extra.txt): older ones Lichess no longer lists
    for path in extra_ids():
        got = _get(path)
        t = (got or {}).get("tour")
        if t and t.get("id") not in seen:
            seen.add(t["id"]); tours.append(dict(tour=t, extra=True))
        time.sleep(1)
    out = {}
    for b in tours:
        t = b.get("tour", {})
        end = ended(b)
        if end is not None and end <= since and not b.get("extra"):
            continue
        old = (store or {}).get(t["id"])
        if old and "start" in old and end and end < dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2):
            continue                      # finished and already known
        players = _get(f"/broadcast/{t['id']}/players")
        time.sleep(1)                     # be gentle with Lichess
        if not players:
            continue
        if not_chess(t.get("name", "")):
            continue
        d0 = t.get("dates") or []
        start = dt.datetime.fromtimestamp(d0[0] / 1000, dt.timezone.utc) if d0 else None
        ev = dict(name=t.get("name", ""), url=t.get("url", ""), start=start.isoformat() if start else None,
                  end=end.isoformat() if end else None, players={})
        for p in players:
            fid = p.get("fideId")
            for kind, diff in (p.get("ratingDiffs") or {}).items() if fid else ():
                if kind in KINDS and diff is not None:
                    ev["players"].setdefault(kind, {})[str(fid)] = [float(diff), int(p.get("played") or 0)]
        out[t["id"]] = ev
    log(f"live: {len(out)} broadcasts fetched from Lichess ({spent():.0f} s)")
    return out


def not_chess(name: str) -> bool:
    """Chess960 events: FIDE does not count them for these ratings."""
    import re
    if "|" in name and re.search(r"rapid|blitz|classical|standard", name.rsplit("|", 1)[1], re.I):
        name = name.rsplit("|", 1)[1]
    return bool(re.search(r"freestyle|chess ?960|fischer ?random", name, re.I))


def extra_ids() -> list[str]:
    """Lichess broadcast links (tournament or round) or 8-letter tournament ids,
    one per line, in data/live_extra.txt. Returns paths to ask Lichess about."""
    import re
    p = Path(__file__).resolve().parent.parent / "data" / "live_extra.txt"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = re.sub(r"^https?://(www\.)?lichess\.org", "", line).strip("/").split("/")
        if parts and parts[0] == "broadcast" and len(parts) == 3:
            out.append(f"/api/broadcast/{parts[2]}")                       # tournament link
        elif parts and parts[0] == "broadcast" and len(parts) == 4:
            out.append(f"/api/broadcast/{parts[1]}/{parts[2]}/{parts[3]}")  # round link
        elif re.fullmatch(r"[A-Za-z0-9]{8}", line):
            out.append(f"/api/broadcast/{line}")
    return out


def remember(folder: Path, fresh: dict, keep_days=100) -> dict:
    """events.json keeps every broadcast seen, so events from the previous rating
    period are still known when the next list comes out (Lichess only shows
    the most recent ones)."""
    p = folder / "events.json"
    store = json.loads(p.read_text()) if p.exists() else {}
    for tid, ev in fresh.items():         # keep the games already looked up
        old = store.get(tid) or {}
        store[tid] = {**{x: old[x] for x in ("detail", "rounds") if x in old}, **ev}
    store = {k: v for k, v in store.items() if not not_chess(v.get("name", ""))}
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=keep_days)
    store = {k: v for k, v in store.items() if not v.get("end") or dt.datetime.fromisoformat(v["end"]) > cut}
    p.write_text(json.dumps(store, separators=(",", ":")))
    return store


# FIDE's table 8.1.2: the expected score for a rating difference. PD[i] is the
# largest difference for which the higher rated player is expected to score 0.50 + i/100.
PD = [3, 10, 17, 25, 32, 39, 46, 53, 61, 68, 76, 83, 91, 98, 106, 113, 121, 129, 137, 145, 153, 162, 170, 179, 188,
      197, 206, 215, 225, 235, 245, 256, 267, 278, 290, 302, 315, 328, 344, 357, 374, 391, 411, 432, 456, 484, 517,
      559, 619, 735]


def pd(diff: int) -> float:
    import bisect
    x = (50 + bisect.bisect_left(PD, abs(diff))) / 100
    return x if diff >= 0 else round(1 - x, 2)


def change(own: int, opp: int, score: float, k: int, kind="standard") -> float:
    """Rating change of one game. Differences over 400 count as 400, except for
    players rated 2650 or more in classical chess (since October 2025)."""
    d = own - opp
    if not (kind == "standard" and own >= 2650 and d > 0):
        d = max(-400, min(400, d))
    return round(k * (score - pd(d)), 2)


def k_factor(own: int, age: float, kind: str) -> int:
    if kind != "standard":
        return 20
    return 40 if age < 18 and own < 2300 else 20 if own < 2400 else 10


class Lists:
    """FIDE's full lists for the months tournaments can have started in, kept in
    <folder>/../ratings (the hourly job keeps that folder between runs)."""

    def __init__(self, folder: Path, log=print):
        self.dir, self.log, self.got = folder.parent / "ratings", log, {}
        self.down = False

    def get(self, kind: str, month: str) -> dict | None:
        key = (kind, month)
        if key not in self.got:
            self.got[key] = self._load(kind, month)
        return self.got[key]

    def _load(self, kind, month):
        from . import fide
        p = self.dir / f"{kind}-{month}.npz"
        if not p.exists() and not self.down:
            was, fide.KIND = fide.KIND, kind
            t0 = time.time()
            try:
                y, m = int(month[:4]), int(month[5:])
                z = next((x for x in (fide.fetch(fide.HOSTS[0] + n, timeout=40, tries=1)
                                      for n in fide.candidate_files(y, m)) if x), None)
                rows = [r for r in fide.parse_zip(z, y) if r["fide_id"] and r["rating"]] if z else []
                if rows:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    np.savez_compressed(p, id=np.array([r["fide_id"] for r in rows], np.int64),
                                        rating=np.array([r["rating"] for r in rows], np.int16),
                                        k=np.array([r.get("k") or 0 for r in rows], np.int16),
                                        byear=np.array([r["byear"] or 0 for r in rows], np.int16))
                    young = {r["fide_id"]: [r["name"], r["title"], r["fed"], int(r["sex"] == "F"), r["byear"]]
                             for r in rows if (r["byear"] or 0) >= y - 18}
                    (self.dir / f"{kind}-{month}.json").write_text(json.dumps(young))
                    self.log(f"live: FIDE's {kind} list for {month}: {len(rows)} players ({time.time() - t0:.0f} s)")
            except Exception as e:  # noqa: BLE001 - Lichess' own numbers are used until FIDE answers
                self.log(f"live: FIDE's {kind} list for {month} not available: {e}")
                self.down = isinstance(e, fide.Unreachable)
            finally:
                fide.KIND = was
        if not p.exists():
            return None
        z = np.load(p)
        o = np.argsort(z["id"], kind="stable")
        return dict(id=z["id"][o], rating=z["rating"][o], k=z["k"][o])

    def find(self, kind, month, fid) -> tuple[int, int] | None:
        t = self.get(kind, month)
        if t is None:
            return None
        i = int(np.searchsorted(t["id"], fid))
        return (int(t["rating"][i]), int(t["k"][i])) if i < len(t["id"]) and t["id"][i] == fid else None

    def young(self, kind, month) -> dict:
        self.get(kind, month)
        p = self.dir / f"{kind}-{month}.json"
        return {int(k): v for k, v in json.loads(p.read_text()).items()} if p.exists() else {}


def _time(x):
    return dt.datetime.fromisoformat(x) if x else None


def _score(p) -> float | None:
    return {"1": 1.0, "0": 0.0, "1/2": 0.5, "½": 0.5, "0.5": 0.5}.get(str(p).strip()) if p is not None else None


def details(store: dict, wanted: list[tuple[str, str]], log=print, limit=MAX_DETAILS) -> int:
    """Look up the games of (tournament, FIDE id) pairs that are new or changed."""
    asked, shown = 0, False
    for tid, fid in wanted:
        ev = store[tid]
        sig = [ev["players"].get(k, {}).get(fid) for k in KINDS]
        old = ev.setdefault("detail", {}).get(fid)
        if old and old["sig"] == sig:
            continue
        if asked >= limit or spent() > BUDGET:
            break
        page = _get(f"/broadcast/{tid}/players/{fid}")
        asked += 1
        time.sleep(1)
        if not page:
            continue
        if not shown:
            log("live: a game as Lichess gives it:", json.dumps((page.get("games") or [None])[0])[:500]); shown = True
        games = []
        for g in page.get("games") or []:
            o = g.get("opponent") or {}
            games.append(dict(round=g.get("round"), id=g.get("id"), name=o.get("name") or "?", title=o.get("title") or "",
                              fed=o.get("fed") or "", fid=o.get("fideId"), rating=o.get("rating"), color=(g.get("color") or "")[:1],
                              score=_score(g.get("points")), kind=g.get("fideTC"), diff=g.get("ratingDiff")))
        known = {r["id"] for r in ev.get("rounds") or []}
        if any(g["round"] not in known for g in games):
            t = _get(f"/api/broadcast/{tid}") or {}
            asked += 1
            time.sleep(1)
            ev["rounds"] = [dict(id=r.get("id"), name=r.get("name") or "", at=r.get("startsAt")) for r in t.get("rounds") or []]
        ev["detail"][fid] = dict(sig=sig, games=games)
    log(f"live: {asked} questions to Lichess about single players, {len(wanted)} wanted ({spent():.0f} s)")
    return asked


def month_of(d: dt.datetime | dt.date) -> str:
    return f"{d:%Y-%m}"


def by_player(store: dict, kind: str, list_date: dt.date, lists: Lists | None = None, ages=None) -> dict[int, dict]:
    """fide id -> {"cur": [...], "late": [...]}, each event as a dict with name, url,
    diff (rating change), n (games) and games (None until they are looked up).
    "cur": belongs on the next list; "late": events of the list's own rating
    period, which FIDE may not have rated yet because they were sent in late."""
    closing = closing_of(list_date)
    prev_closing = closing_of((list_date.replace(day=1) - dt.timedelta(days=1)).replace(day=1))
    newest = month_of(list_date)
    out: dict[int, dict] = {}
    for tid, ev in store.items():
        start, end = _time(ev.get("start")), _time(ev.get("end"))
        if end is not None and end <= prev_closing:
            continue
        long = bool(start and end and (end - start).days > LONG)
        rounds = {r["id"]: r for r in ev.get("rounds") or []}
        for fid, (est, played) in ev["players"].get(kind, {}).items():
            i = int(fid)
            put = lambda part, e: out.setdefault(i, {"cur": [], "late": []})[part].append(e)
            det = (ev.get("detail") or {}).get(fid)
            if not det or not det["games"]:
                if not long:                       # a league's total would include games already rated
                    put("cur" if end is None or end > closing else "late",
                        dict(name=ev["name"], url=ev["url"], diff=est, n=played, games=None))
                continue
            split = {"cur": [], "late": []}
            for g in det["games"]:
                if g["kind"] and g["kind"] != kind:
                    continue
                r = rounds.get(g["round"]) or {}
                at = dt.datetime.fromtimestamp(r["at"] / 1000, dt.timezone.utc) if r.get("at") else None
                when = at if long else end                    # what decides the rating period
                if long and at and at <= prev_closing:
                    continue
                part = "cur" if when is None or when > closing else "late"
                # ratings in force when the tournament (or this part of a league) started
                m = min(month_of((at if long else start) or at or closing), newest)
                own = lists.find(kind, m, i) if lists else None
                opp = lists.find(kind, m, int(g["fid"])) if lists and g.get("fid") else None
                opp_r = opp[0] if opp else g["rating"]
                ch = g["diff"]
                if ch is not None and own and opp_r and g["score"] is not None:
                    k = own[1] or k_factor(own[0], (ages or {}).get(i, 17), kind)
                    ch = change(own[0], int(opp_r), g["score"], k, kind)
                split[part].append(dict(name=g["name"], title=g["title"], fed=g["fed"], rating=opp_r, color=g["color"],
                                        score=g["score"], diff=ch, round=r.get("name") or "", at=r.get("at"),
                                        own=own[0] if own else None,
                                        url=f"{ev['url'].rsplit('/', 1)[0]}/-/{g['round']}/{g['id']}" if g["round"] and g["id"] else ev["url"]))
            for part, gs in split.items():
                if gs:
                    gs.sort(key=lambda g: g["at"] or 0)
                    put(part, dict(name=ev["name"], url=ev["url"], n=len(gs), games=gs,
                                   diff=round(sum(g["diff"] or 0 for g in gs), 2)))
    return out


def not_yet_rated(events, rating, prev):
    """Which events of the last rating period are not in the newest list yet.
    The list moved the rating by (rating - prev); the events that explain that
    change were rated, the rest were not. Returns [] when it is unclear (for
    example when games that were not broadcast also changed the rating)."""
    if prev is None or not events or len(events) > 12:
        return []
    moved = rating - prev
    best, err = None, None
    for mask in range(1 << len(events)):
        tot = sum(e["diff"] for i, e in enumerate(events) if mask >> i & 1)
        d = abs(tot - moved)
        if err is None or d < err - 1e-9:
            best, err = mask, d
    if err > 1.5 + 0.5 * len(events):
        return []
    return [e for i, e in enumerate(events) if not best >> i & 1 and abs(e["diff"]) >= 0.05]


class Ranker:
    """Ranks as on a new list: 1 + the others whose best rating by that age is
    higher. Live ratings count as best ratings too, as they would on a list."""

    def __init__(self, peaks: dict, live: dict[int, tuple[float, float]]):
        base_k = max(peaks["k"], default=-1) + 1
        ids = {i: k for i, k in zip(peaks["id"], peaks["k"]) if i}
        extra = [(age, rt, ids.setdefault(i, base_k + n)) for n, (i, (age, rt)) in enumerate(live.items())]
        self.a = np.array(peaks["a"] + [x[0] for x in extra]); self.r = np.array(peaks["r"] + [x[1] for x in extra], float)
        self.k = np.array(peaks["k"] + [x[2] for x in extra], int); self.ids = ids

    def rank(self, i: int, age: float, rating: float) -> int:
        hit = self.k[(self.a <= age + 1e-9) & (self.r > rating + 1e-9)]
        return 1 + len(np.unique(hit[hit != self.ids.get(i, -1)]))


def _outsiders(kind, part, games, lists, today, birthdays) -> dict[str, dict]:
    """Juniors with live games who were below 1800 or missing on the newest list."""
    from .build import display_name, JUNIOR_AGE
    from .rank import age_at
    out = {}
    if not lists:
        return out
    list_date = dt.date.fromisoformat(part["month"] + "-01")
    for i, r in lists.young(kind, part["month"]).items():
        if i not in games or str(i) in part["kids"] or not r[4]:
            continue
        found = lists.find(kind, part["month"], i)
        if not found or found[0] >= 1800:              # 1800+: already judged when the base was made
            continue
        birth, known = birthdays.get(i, r[0], r[4])
        if age_at(birth, today) < JUNIOR_AGE:
            out[str(i)] = dict(name=display_name(r[0]), title=r[1], fed=r[2], f=r[3], age=round(age_at(birth, list_date), 4),
                               bk=int(bool(known)), rating=found[0], prev=None, rank={}, year={})
    return out


def update(folder: Path, today: dt.date | None = None, log=print, fetch_now=True, lists=None) -> bool:
    """folder holds live_base.json (from the monthly build); writes live.json and games.json there."""
    from .rank import Birthdays
    bp = folder / "live_base.json"
    if not bp.exists():
        log("live: no base yet (made by the monthly build)")
        return False
    base = json.loads(bp.read_text())
    parts = {k: p for k, p in base.get("kinds", {}).items() if p.get("v") == 2}
    if not parts:
        log("live: base is in an old format; waiting for the next monthly build")
        return False
    today = today or dt.datetime.now(dt.timezone.utc).date()
    earliest = min(dt.date.fromisoformat(p_["month"] + "-01") for p_ in parts.values())
    since = closing_of((earliest.replace(day=1) - dt.timedelta(days=1)).replace(day=1))
    known = folder / "events.json"
    store = remember(folder, fetch(since, log, json.loads(known.read_text()) if known.exists() else {}) if fetch_now else {})
    lists = lists or Lists(folder, log)
    birthdays = Birthdays(Path(__file__).resolve().parent.parent / "data" / "birthdays.csv")

    everyone = {}
    for kind, part in parts.items():
        rough = by_player(store, kind, dt.date.fromisoformat(part["month"] + "-01"))
        everyone[kind] = {**part["kids"], **_outsiders(kind, part, rough, lists, today, birthdays)}
    if fetch_now:
        # the best placed first, so that the tables are right even if there are too many
        want = {}
        for kind, kids in everyone.items():
            for tid, ev in store.items():
                for fid in ev["players"].get(kind, {}):
                    if fid in kids:
                        r = min(kids[fid]["rank"].values(), default=999)
                        want[(tid, fid)] = min(want.get((tid, fid), 9999), r)
        log(f"live: {len(want)} tournaments of juniors near the tables ({spent():.0f} s)")
        details(store, sorted(want, key=lambda x: want[x]), log)
        (folder / "events.json").write_text(json.dumps(store, separators=(",", ":")))

    kinds, played = {}, {}
    for kind, part in parts.items():
        kids = everyone[kind]
        list_date = dt.date.fromisoformat(part["month"] + "-01")
        grown = max((today - list_date).days, 0) / 365.25
        games = by_player(store, kind, list_date, lists, {int(i): k["age"] for i, k in kids.items()})
        now, log_games = {}, {}
        for fid, k in kids.items():
            g = games.get(int(fid)) or {"cur": [], "late": []}
            evs = [(x, False) for x in g["cur"]] + [(x, True) for x in not_yet_rated(g["late"], k["rating"], k.get("prev"))]
            evs = [e for e in evs if e[0]["n"]]
            age = k["age"] + grown
            if age >= 18:
                continue
            diff = round(sum(e[0]["diff"] for e in evs), 1)
            now[fid] = (age, k["rating"] + diff, diff, evs)
            if evs:
                log_games[fid] = [dict(name=e["name"], url=e["url"], late=late, diff=round(e["diff"], 1), n=e["n"],
                                       own=next((g["own"] for g in e["games"] or [] if g["own"]), None),
                                       games=e["games"] and [[g["name"], g["title"], g["fed"], g["rating"], g["score"], g["color"],
                                                              g["diff"], g["round"], g["at"], g["url"]] for g in e["games"]])
                                  for e, late in evs]
        kinds[kind] = {"month": part["month"], "lists": {}}
        for which, size in SIZES.items():
            mine = {f: v for f, v in now.items() if which == "open" or kids[f]["f"]}
            ranker = Ranker(part["peaks"][which], {int(f): (v[0], v[1]) for f, v in mine.items() if v[3]})
            out = []
            for fid, (age, live, diff, evs) in mine.items():
                k = kids[fid]
                was = k["rank"].get(which)
                if live < 1800 or (was is None and not evs):      # inactive players return when they play
                    continue
                rank = ranker.rank(int(fid), age, live)
                if rank > size and not evs:
                    continue
                e = dict(id=int(fid), age=round(age, 2), rank=rank)
                if evs:
                    e.update(live=round(live, 1), diff=diff, games=sum(x[0]["n"] for x in evs),
                             events=[[x["name"], x["url"], round(x["diff"], 1), x["n"], late] for x, late in evs[:6]])
                if rank <= size and (was is None or was > size):        # not on the monthly table
                    e["row"] = dict(name=k["name"], title=k["title"], fed=k["fed"], rating=k["rating"], bday_known=bool(k["bk"]),
                                    rank=was, d_year=k["year"].get(which))
                out.append(e)
            out.sort(key=lambda e: (e["rank"], e["age"]))
            kinds[kind]["lists"][which] = out
        played[kind] = log_games
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    doc = dict(v=2, updated=stamp, today=today.isoformat(), source="Lichess broadcasts", sizes=SIZES, kinds=kinds)
    (folder / "live.json").write_text(json.dumps(doc, separators=(",", ":")))
    (folder / "games.json").write_text(json.dumps(dict(updated=stamp, kinds=played), separators=(",", ":"), ensure_ascii=False))
    for k, l in kinds.items():
        log(f"live: {k}: {len(played[k])} juniors with games, {sum('row' in e for v in l['lists'].values() for e in v)} new on the tables")
    return True
