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
import heapq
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


BIG = 1_000_000       # world ranks are stored as BIG - rank, so that higher is better


def _add_world(part, db, data_dir, juniors, newest, year) -> None:
    """The same comparison data for the tables by world rank ."""
    from . import world
    from .build import change
    wr = world.world_ranks(data_dir)
    if wr(newest, 2500) is None:
        return
    hist = [(ld, k, a, BIG + s, sx) for (ld, k, a, s, sx) in world.world_history(db, wr)]
    part["world"] = {"low": world.LOW, "counts": world.load(data_dir)[f"{newest:%Y-%m}"].tolist(), "peaks": {}}
    prev = {k: rt for (ld, k, a, rt, sx) in db.history if ld == sorted(db.months)[-2]}
    for which, size in SIZES.items():
        girls = which == "girls"
        P = world.Peaks(hist, girls)
        cut = _cutoffs(P.p, int(size * SPARE))
        rows = [(round(p[0], 4), p[1], int(P.k[i]), int(p[2]) if p[2].isdigit() else 0)
                for i, p in enumerate(P.p) if p[1] >= cut[max(0, int(p[0] * 10))] - 500]
        part["world"]["peaks"][which] = {n: [r[i] for r in rows] for i, n in enumerate(("a", "r", "k", "id"))}

        def ranks(d):
            normal = db.ranks(d, girls)
            return {str(r["fide_id"]): P.rank(str(r["fide_id"]), d, r["age"], BIG - w) for r in db.eligible(d)
                    if normal.get(str(r["fide_id"]), 10**6) <= world.CANDIDATES[which] and (w := wr(d, r["rating"])) is not None}
        now = ranks(newest)
        ago = ranks(year) if year and year != newest and wr(year, 2500) is not None else None
        for r in juniors:
            key = str(r["fide_id"])
            if key not in now or (key not in part["kids"] and now[key] > size):
                continue
            e = part["kids"].setdefault(key, _kid(r, prev.get(key)))
            e["rank"]["w_" + which] = now[key]
            e["year"]["w_" + which] = change(now[key], ago, key)


def _kid(r, prev) -> dict:
    from .build import display_name
    return dict(name=display_name(r["name"]), title=r["title"], fed=r["fed"], f=int(r["sex"] == "F"),
                age=round(r["age"], 4), bk=int(bool(r["bday_known"])), rating=r["rating"], prev=prev, rank={}, year={})


def export_base(db, site_dir: Path, out: Path, kind: str = "standard", log=print, data_dir: Path | None = None) -> None:
    from .build import personal_bests, change, months_back, JUNIOR_AGE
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
            e = part["kids"].setdefault(key, _kid(r, prev.get(key)))
            if key in now:
                e["rank"][which] = now[key]
                e["year"][which] = change(now[key], ago, key)
    if data_dir:
        _add_world(part, db, data_dir, juniors, newest, year)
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

class Busy(Exception):
    """Lichess asks to wait, and this can be asked for later instead."""


def _get(path: str, tries=3, wait=True):
    for i in range(tries):
        try:
            req = urllib.request.Request(SITE + path, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429 and not wait:
                raise Busy(path)
            if e.code == 429:              # Lichess asks to wait a minute
                time.sleep(61)
                continue
            if e.code in (400, 404):     # e.g. a page past the last one
                return None
            raise
        except Busy:
            raise
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def closing_of(d: dt.date) -> dt.datetime:
    """FIDE rates a tournament on a list if it ended by 3 days before it."""
    return dt.datetime.combine(d - dt.timedelta(days=3), dt.time(23, 59), dt.timezone.utc)


def _when(ms) -> dt.datetime:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


LOOKS = 12            # how many events a run may ask Lichess about
FETCH = 7 * 60        # seconds for finding tournaments and players; the rest waits for the next run


def fetch(since: dt.datetime, log=print, store=None, only=None) -> dict[str, dict]:
    """Broadcasts that are on or ended after `since`:
    tour id -> {name, url, start, end (ISO or None), players: {kind: {fide id: [change, games]}},
                kin (all broadcasts of the same event), times (when the rounds start; rapid and blitz)}.

    Lichess' list shows only one broadcast of every event at a time: during the
    World Blitz either the open section or the women's, and never the B group of an
    open. So the others are found through the event (kin), and a tournament that has
    been seen once is followed until it is over, listed or not.
    only: just refresh these known tournaments (between the hourly runs)."""
    store, out, now = store or {}, {}, _utcnow()
    listed: dict[str, dict] = {}
    if only is None:
        for page in range(1, 21):
            top = _get(f"/api/broadcast/top?page={page}") or {}
            past = (top.get("past") or {}).get("currentPageResults") or []
            for b in (top.get("active") or []) + past:
                t = b.get("tour") or {}
                if t.get("id"):
                    listed.setdefault(t["id"], {**t, "event": b.get("group")})
            d = ((past[-1].get("tour") or {}).get("dates") if past else None) or []
            if not (top.get("past") or {}).get("nextPage") or (d and _when(d[-1]) < since):
                break
            time.sleep(1)
        # broadcasts added by hand (data/live_extra.txt): older ones Lichess no longer lists
        for path in extra_ids():
            t = (_get(path) or {}).get("tour")
            if t:
                listed.setdefault(t["id"], {**t, "extra": True})
            time.sleep(1)

    over = lambda end, days=2: end is not None and end < now - dt.timedelta(days=days)
    queue = list(only) if only is not None else list(listed)
    if only is None:
        queue += [t for t, ev in store.items() if t not in listed and "start" in ev and ev.get("end")
                  and not over(_time(ev["end"])) and not (ev["start"] and _time(ev["start"]) > now)]
        # sister broadcasts found before that Lichess had no time to tell about
        queue += list(dict.fromkeys(x for t in queue for x in (store.get(t) or {}).get("kin") or [] if x not in store and x not in listed))
    seen, n, looks = set(queue), 0, 0

    def order(tid) -> int:
        """What is being played comes first, rapid and blitz before the rest;
        looking for sister broadcasts of finished events comes last."""
        t, old = listed.get(tid) or {}, store.get(tid) or {}
        d = t.get("dates") or []
        end = _when(d[-1]) if d else _time(old.get("end"))
        if over(end, 1):
            return 3 if "start" in old else 2
        return 0 if (t.get("info") or {}).get("fideTC") in ("rapid", "blitz") or old.get("times") or {"rapid", "blitz"} & set(old.get("players") or {}) else 1
    queue = [(order(t), i, t) for i, t in enumerate(queue)]
    heapq.heapify(queue)

    def look(tid) -> dict | None:
        """The tournament itself: dates, rounds and the other broadcasts of the event.
        Lichess allows only a few of these a minute, so the rest wait for the next run."""
        nonlocal looks
        if looks >= LOOKS:
            return None
        try:
            looks += 1
            got = _get(f"/api/broadcast/{tid}", wait=False) or {}
        except Busy:
            looks = LOOKS
            return None
        time.sleep(1)
        kin = [x["id"] for x in (got.get("group") or {}).get("tours") or [] if not not_chess(x.get("name", ""))]
        return dict(tour=got.get("tour"), kin=kin, times=[r["startsAt"] // 1000 for r in got.get("rounds") or [] if r.get("startsAt")])

    def handle(tid, rank):
        nonlocal n
        old, t = store.get(tid) or {}, listed.get(tid)
        carry = {x: old[x] for x in ("kin", "kin_at", "times") if x in old}
        if only is not None:
            ev = {x: old.get(x) for x in ("name", "url", "start", "end")}
        else:
            d = (t or {}).get("dates") or []
            end = _when(d[-1]) if d else _time(old.get("end")) if not t else None
            extra = (t or {}).get("extra")
            if t and end is not None and end <= since and not extra:
                return
            known = "start" in old and over(end)         # finished, and its games are here
            fast = ((t or {}).get("info") or {}).get("fideTC") in ("rapid", "blitz") or bool(old.get("times"))
            fresh_kin = old.get("kin_at") and (known or _time(old["kin_at"]) > now - dt.timedelta(hours=12))
            told = bool(t)
            if not t and old.get("name"):
                t = {**{x: old.get(x) for x in ("name", "url")}, "dates": [int(_time(x).timestamp() * 1000) for x in (old.get("start"), old.get("end")) if x]}
            got = None
            if not t or not fresh_kin and (t.get("event") or fast or not told):
                got = look(tid)
            if not t and not got:
                return
            if got:
                t = got["tour"] or t
                carry = {**carry, "kin": got["kin"], "kin_at": now.isoformat()}
                if (t.get("info") or {}).get("fideTC") in ("rapid", "blitz"):
                    carry["times"] = got["times"]
                for x in got["kin"]:
                    if x not in seen and x not in store:
                        heapq.heappush(queue, (rank, 10_000 + len(seen), x))
                        seen.add(x)
            if known:
                if got:
                    out[tid] = {**old, **carry}
                return
            if not_chess(t.get("name", "")):
                return
            d = t.get("dates") or []
            start, end = (_when(d[0]), _when(d[-1])) if d else (None, None)
            ev = dict(name=t.get("name", ""), url=t.get("url", ""), start=start.isoformat() if start else None,
                      end=end.isoformat() if end else None)
            if (start and start > now) or (end is not None and end <= since and not extra):
                out[tid] = {**ev, **carry, "players": {}}    # not begun, or too old: remembered, so it is not asked for again
                return
        players = _get(f"/broadcast/{tid}/players")
        n += 1
        time.sleep(1)                     # be gentle with Lichess
        if not players:
            return
        ev = {**ev, **carry, "players": {}}
        for p in players:
            fid = p.get("fideId")
            for kind, diff in (p.get("ratingDiffs") or {}).items() if fid else ():
                if kind in KINDS and diff is not None:
                    ev["players"].setdefault(kind, {})[str(fid)] = [float(diff), int(p.get("played") or 0)]
        out[tid] = ev

    done = 0
    while queue and spent() < FETCH:
        rank, _, tid = heapq.heappop(queue)
        handle(tid, rank)
        done += 1
    left = len(queue)
    log(f"live: {done} broadcasts looked at, {n} player lists fetched ({spent():.0f} s)" + (f"; {left} left for the next run" if left else ""))
    return out


def on_now(store: dict, now: dt.datetime | None = None) -> list[str]:
    """Rapid and blitz tournaments being played now: from an hour before the
    day's first round (the hourly run before it then stays on) to an hour and a half after the start of its last."""
    now = (now or _utcnow()).timestamp()
    out = []
    for tid, ev in store.items():
        days: dict = {}
        for t in ev.get("times") or []:
            days.setdefault(int(t) // 86400, []).append(t)
        if any(min(ts) - 3600 <= now <= max(ts) + 5400 for ts in days.values()):
            out.append(tid)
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
        store[tid] = {**{x: old[x] for x in ("detail", "kin", "kin_at", "times") if x in old}, **ev}
    for ev in store.values():             # games in an older format are fetched again
        ev["detail"] = {f: d for f, d in (ev.get("detail") or {}).items() if all("moves" in g for g in d["games"])}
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
                z = next((x for x in (fide.fetch(fide.HOSTS[0] + n, timeout=60, tries=2)
                                      for n in fide.candidate_files(y, m)) if x), None)
                rows = [r for r in fide.parse_zip(z, y) if r["fide_id"] and r["rating"]] if z else []
                if rows:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    np.savez_compressed(p, id=np.array([r["fide_id"] for r in rows], np.int64),
                                        rating=np.array([r["rating"] for r in rows], np.int16),
                                        k=np.array([r.get("k") or 0 for r in rows], np.int16),
                                        fed=np.array([r["fed"][:3] for r in rows], "U3"))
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
        return dict(id=z["id"][o], rating=z["rating"][o], k=z["k"][o], fed=z["fed"][o])

    def find(self, kind, month, fid) -> tuple[int, int, str] | None:
        t = self.get(kind, month)
        if t is None:
            return None
        i = int(np.searchsorted(t["id"], fid))
        return (int(t["rating"][i]), int(t["k"][i]), str(t["fed"][i])) if i < len(t["id"]) and t["id"][i] == fid else None

    def young(self, kind, month) -> dict:
        self.get(kind, month)
        p = self.dir / f"{kind}-{month}.json"
        return {int(k): v for k, v in json.loads(p.read_text()).items()} if p.exists() else {}


def _time(x):
    return dt.datetime.fromisoformat(x) if x else None


def _pgn(tid: str):
    """All games of a tournament, one dict of PGN tags at a time (with "moves":
    whether any move was played). One request; Lichess allows few of the others."""
    url = f"{SITE}/api/broadcast/{tid}.pgn?clocks=false&comments=false"
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/x-chess-pgn"})
            with urllib.request.urlopen(req, timeout=90) as f:
                text = f.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and spent() < BUDGET:
                time.sleep(61)
                continue
            return None
        except Exception:  # noqa: BLE001 - tried again next hour
            return None
    else:
        return None
    games, tags = [], {}
    for line in text.split("\n"):              # not splitlines: names can hold odd characters it breaks on
        line = line.rstrip("\r")
        if line.startswith("["):
            if "moves" in tags:
                games.append(tags); tags = {}
            k, _, v = line[1:].partition(" ")
            tags[k] = v.strip().rstrip("]").strip('"')
        elif tags:
            tags["moves"] = tags.get("moves", False) or line.lstrip().startswith("1.")
    if tags:
        games.append(tags)
    return games


def family(name: str) -> str:
    """The tournament's name without "Boards 1-30": Lichess splits big tournaments
    into several broadcasts, which can share one list of players and results."""
    import re
    return re.sub(r"\s*\|?\s*\bBoards?\s*\d+\s*(?:\+|(?:[-–—]|to)\s*\d+)?", "", name, flags=re.I).strip(" |")


def _plain(name: str) -> str:
    """family() without the bars, which the parts do not always share."""
    return " ".join(family(name).replace("|", " ").lower().split())


def families(store: dict) -> dict[str, list[str]]:
    """tour id -> all broadcasts of the same tournament (itself included)."""
    groups: dict = {}
    for tid, ev in store.items():
        split = family(ev.get("name", "")) != ev.get("name", "").strip(" |")
        groups.setdefault((_plain(ev["name"]), (ev.get("start") or "")[:10]) if split else tid, []).append(tid)
    return {t: ts for ts in groups.values() for t in ts}


def _found(store, tids, fid) -> int:
    return sum(len(((store[t].get("detail") or {}).get(fid) or {}).get("games") or []) for t in tids)


def details(store: dict, wanted: dict[tuple[str, str], int], log=print) -> int:
    """Look up the games of the wanted (tournament, FIDE id) pairs that are new or
    changed, tournament by tournament, best placed players first."""
    todo: dict[str, int] = {}
    sig = lambda tid, fid: [store[tid]["players"].get(k, {}).get(fid) for k in KINDS]
    for (tid, fid), rank in wanted.items():
        old = (store[tid].get("detail") or {}).get(fid)
        if not old or old["sig"] != sig(tid, fid):
            todo[tid] = min(todo.get(tid, 9999), rank)
    # Lichess' player totals can be ahead of (or behind) the games it hands out:
    # ask again while a tournament is on, as long as somebody's games are missing
    fam, now = families(store), dt.datetime.now(dt.timezone.utc)
    for (tid, fid), rank in wanted.items():
        end = _time(store[tid].get("end"))
        if tid in todo or (end and end < now - dt.timedelta(days=7)):
            continue
        played = max(x[1] for t in fam[tid] for x in sig(t, fid) + [[0, 0]] if x)
        if _found(store, fam[tid], fid) < played:
            todo[tid] = 10_000 + rank                     # after the ones known to have changed
    asked = 0
    for tid in sorted(todo, key=todo.get):
        if spent() > BUDGET:
            break
        games = _pgn(tid)
        asked += 1
        time.sleep(1.5)
        if not games:
            continue
        if asked == 1:
            log("live: a game as Lichess gives it:", json.dumps(games[0])[:900])
        ev, mine = store[tid], {fid: [] for (t, fid) in wanted if t == tid}
        for g in games:
            res = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}.get(g.get("Result", ""))
            if res is None:
                continue
            for me, op, sc in (("White", "Black", res), ("Black", "White", 1 - res)):
                fid = g.get(me + "FideId")
                if fid not in mine:
                    continue
                num = lambda x: int(x) if (x or "").isdigit() else None
                day = (g.get("UTCDate") or g.get("Date") or "").replace(".", "-")
                rd = g.get("Round", "").split(".")[0]
                mine[fid].append(dict(name=g.get(op, "?"), title=g.get(op + "Title", ""), fid=num(g.get(op + "FideId")),
                                      rating=num(g.get(op + "Elo")), color=me[0].lower(), score=sc,
                                      round=f"Round {rd}" if rd.isdigit() else rd if rd not in "?-" else "",
                                      day=day if len(day) == 10 and "?" not in day else None,
                                      moves=g["moves"] if "moves" in g else True,
                                      url=g.get("GameURL") or g.get("Site") or ev["url"]))
        for fid, gs in mine.items():
            played = max([x[1] for x in sig(tid, fid) if x] or [0])
            if len(gs) > played:                   # a win without play is not rated
                gs = [x for x in gs if x["moves"]]
            ev.setdefault("detail", {})[fid] = dict(sig=sig(tid, fid), games=gs)
        ev.pop("rounds", None)
    log(f"live: {asked} of {len(todo)} tournaments looked up ({spent():.0f} s)")
    return asked


def month_of(d: dt.datetime | dt.date) -> str:
    return f"{d:%Y-%m}"


def by_player(store: dict, kind: str, list_date: dt.date, lists: Lists | None = None, kids=None) -> dict[int, dict]:
    """fide id -> {"cur": [...], "late": [...]}, each event as a dict with name, url,
    diff (rating change), n (games) and games (None until they are looked up).
    "cur": belongs on the next list; "late": events of the list's own rating
    period, which FIDE may not have rated yet because they were sent in late."""
    closing = closing_of(list_date)
    prev_closing = closing_of((list_date.replace(day=1) - dt.timedelta(days=1)).replace(day=1))
    newest = month_of(list_date)
    before = month_of(list_date - dt.timedelta(days=1))
    out: dict[int, dict] = {}
    fam = families(store)
    for tid, ev in store.items():
        start, end = _time(ev.get("start")), _time(ev.get("end"))
        if end is not None and end <= prev_closing:
            continue
        long = bool(start and end and (end - start).days > LONG)
        for fid, (est, played) in ev["players"].get(kind, {}).items():
            i = int(fid)
            put = lambda part, e: out.setdefault(i, {"cur": [], "late": []})[part].append(e)
            det = (ev.get("detail") or {}).get(fid)
            me = (kids or {}).get(fid) or {}
            if len(fam[tid]) > 1 and not (det and det["games"]):
                # the total covers the whole tournament: never on top of a sister broadcast
                totals = {t: (store[t]["players"].get(kind, {}).get(fid) or [0, 0])[1] for t in fam[tid]}
                if _found(store, fam[tid], fid) or tid != max(totals, key=totals.get):
                    continue
            mixed = sum(k in ev["players"] and fid in ev["players"][k] for k in KINDS) > 1
            if mixed and det and det["games"] and (named := [k for k in ("rapid", "blitz") if k in ev["name"].lower()]) and len(named) == 1:
                # rapid and blitz share one total, but the games here are of the kind in the name
                mixed = named[0] != kind
                played = max(played - len(det["games"]), 1) if mixed else played
            if not det or not det["games"] or mixed:
                if not long:                       # a league's total would include games already rated
                    put("cur" if end is None or end > closing else "late",
                        dict(name=ev["name"], url=ev["url"], diff=est, n=played, games=None))
                continue
            split = {"cur": [], "late": []}
            for g in det["games"]:
                at = dt.datetime.fromisoformat(g["day"] + "T12:00:00+00:00") if g.get("day") else None
                when = at if long else end                    # what decides the rating period
                if long and at and at <= prev_closing:
                    continue
                part = "cur" if when is None or when > closing else "late"
                # ratings in force when the tournament (or this part of a league) started
                m = min(month_of((at if long else start) or at or closing), newest)
                own = lists.find(kind, m, i) if lists else None
                if not own:                                  # FIDE's list not here: our own copy
                    x = me.get("rating") if m == newest else me.get("prev") if m == before else None
                    own = (x, 0) if x else None
                opp = lists.find(kind, m, g["fid"]) if lists and g["fid"] else None
                opp_r = opp[0] if opp else g["rating"]
                ch = None
                if own and opp_r:
                    ch = change(own[0], opp_r, g["score"], own[1] if own[1] in (10, 20, 40) else k_factor(own[0], me.get("age", 17), kind), kind)
                split[part].append(dict(name=g["name"], title=g["title"], fed=(opp[2] if opp else ""), rating=opp_r,
                                        color=g["color"], score=g["score"], diff=ch, round=g["round"],
                                        # some games carry the day the broadcast was set up
                                        at=max(g["day"], f"{start:%Y-%m-%d}") if g.get("day") and start else g.get("day"),
                                        own=own[0] if own else None, url=g["url"]))
            for part, gs in split.items():
                if gs:
                    gs.sort(key=lambda g: g["at"] or "")
                    put(part, dict(name=ev["name"], url=ev["url"], n=len(gs), games=gs,
                                   diff=round(sum(g["diff"] or 0 for g in gs), 2) if long or any(g["own"] for g in gs) else est))
    for parts in out.values():
        for part, evs in parts.items():
            parts[part] = _join(evs)
    return out


def _join(events: list[dict]) -> list[dict]:
    """One entry for a tournament that was broadcast in several parts."""
    out, at = [], {}
    for e in events:
        name = family(e["name"])
        old = at.get(_plain(name))
        if old is None or not (old["games"] and e["games"]) or name == e["name"]:
            out.append(e)
            if name != e["name"]:
                at[_plain(name)] = e
            continue
        have = {(g["name"], g["round"], g["color"]) for g in old["games"]}
        new = [g for g in e["games"] if (g["name"], g["round"], g["color"]) not in have]
        old["games"] = sorted(old["games"] + new, key=lambda g: (int("".join(filter(str.isdigit, g["round"])) or 0), g["at"] or ""))
        old["n"] = len(old["games"])
        old["diff"] = round(sum(g["diff"] or 0 for g in old["games"]), 2)
    for e in at.values():
        e["name"] = family(e["name"])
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
        # 1800+: already judged when the base was made; far below: cannot reach the tables
        if not found or found[0] >= 1800 or found[0] + sum(abs(e["diff"]) for e in games[i]["cur"] + games[i]["late"]) < 1760:
            continue
        birth, known = birthdays.get(i, r[0], r[4])
        if age_at(birth, today) < JUNIOR_AGE:
            out[str(i)] = dict(name=display_name(r[0]), title=r[1], fed=r[2], f=r[3], age=round(age_at(birth, list_date), 4),
                               bk=int(bool(known)), rating=found[0], prev=None, rank={}, year={})
    return out


def update(folder: Path, today: dt.date | None = None, log=print, fetch_now=True, lists=None, quick=False) -> bool:
    """folder holds live_base.json (from the monthly build); writes live.json and games.json there.
    quick: only the rapid and blitz tournaments being played now; False if there are none."""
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
    store = json.loads(known.read_text()) if known.exists() else {}
    only = None
    if quick:
        juniors = lambda t: any(f in parts[k]["kids"] for k in store[t]["players"] if k in parts for f in store[t]["players"][k])
        # a stage that is just starting has no players yet: judge it by the rest of the event
        only = [t for t in on_now(store) if juniors(t) or not store[t]["players"] and any(juniors(x) for x in store[t].get("kin") or [] if x in store)]
        if not only:
            log("live: no rapid or blitz tournament with juniors on the tables right now")
            return False
    store = remember(folder, fetch(since, log, store, only) if fetch_now else {})
    lists = lists or Lists(folder, log)
    birthdays = Birthdays(Path(__file__).resolve().parent.parent / "data" / "birthdays.csv")

    # FIDE's lists first, the classical ones before the others; kept between runs
    for kind in sorted(parts, key=KINDS.index):
        for month in (parts[kind]["month"], parts[kind].get("prev_month")):
            if fetch_now and month and spent() < BUDGET:
                lists.get(kind, month)

    everyone = {}
    for kind, part in parts.items():
        rough = by_player(store, kind, dt.date.fromisoformat(part["month"] + "-01"))
        everyone[kind] = {**part["kids"], **_outsiders(kind, part, rough, lists, today, birthdays)}
    if fetch_now:
        # the best placed first, so that the tables are right even if there are too many
        want = {}
        for kind, kids in everyone.items():
            for tid, ev in store.items():
                if only is not None and tid not in only:
                    continue
                for fid in ev["players"].get(kind, {}):
                    if fid in kids:
                        r = min((v for w, v in kids[fid]["rank"].items() if w in SIZES), default=999)
                        want[(tid, fid)] = min(want.get((tid, fid), 9999), r)
        log(f"live: {len(want)} tournaments of juniors near the tables ({spent():.0f} s)")
        details(store, want, log)
        (folder / "events.json").write_text(json.dumps(store, separators=(",", ":")))

    kinds, played = {}, {}
    for kind, part in parts.items():
        kids = everyone[kind]
        list_date = dt.date.fromisoformat(part["month"] + "-01")
        grown = max((today - list_date).days, 0) / 365.25
        games = by_player(store, kind, list_date, lists, kids)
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
        W = part.get("world")
        place = lambda x: 1 + W["counts"][min(max(int(round(x)) + 1 - W["low"], 0), len(W["counts"]) - 1)]
        for which, size in [(p + w, n) for p in (("", "w_") if W else ("",)) for w, n in SIZES.items()]:
            byworld, sex = which.startswith("w_"), which.removeprefix("w_")
            score = (lambda x: BIG - place(x)) if byworld else (lambda x: x)
            mine = {f: v for f, v in now.items() if sex == "open" or kids[f]["f"]}
            ranker = Ranker((W if byworld else part)["peaks"][sex], {int(f): (v[0], score(v[1])) for f, v in mine.items() if v[3]})
            out = []
            for fid, (age, live, diff, evs) in mine.items():
                k = kids[fid]
                was = k["rank"].get(which)
                if live < 1800 or (was is None and not evs):      # inactive players return when they play
                    continue
                rank = ranker.rank(int(fid), age, score(live))
                if rank > size and not evs:
                    continue
                e = dict(id=int(fid), age=round(age, 2), rank=rank)
                if byworld:
                    e["world"] = place(live)
                    if evs:
                        e["was"] = place(k["rating"])             # before the live games
                if evs:
                    days = sorted(g["at"] for x, _ in evs for g in x["games"] or [] if g["at"])
                    if days:                                          # when the counted games were played
                        e["days"] = [days[0], days[-1]]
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
    if "standard" in played:                      # results good enough for a title norm (GM Watch)
        from . import norms
        np_ = folder / "norms.json"
        old = json.loads(np_.read_text())["norms"] if np_.exists() else []
        found = norms.scan(played["standard"], everyone["standard"], today, old)
        np_.write_text(json.dumps(dict(updated=stamp, norms=found), separators=(",", ":"), ensure_ascii=False))
        log(f"live: {len(found)} results at norm level or on the way")
    for k, l in kinds.items():
        log(f"live: {k}: {len(played[k])} juniors with games, {sum('row' in e for w in SIZES for e in l['lists'][w])} new on the tables")
    return True
