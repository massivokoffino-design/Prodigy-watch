"""Live ratings: how this month's tables would look today, with the games juniors
have played since the last FIDE list and their age today.

Source: Lichess broadcasts (https://lichess.org/api). For every official
broadcast, Lichess lists the players with their FIDE id and their rating change
in that event for each FIDE time control (classical, rapid, blitz), worked out
with FIDE's formula. Only events that end after the closing date of the current
list (3 days before it) count, because FIDE rates a tournament on the list after
it ends. Games that are not broadcast on Lichess are not included until FIDE's
next list.

Two parts:
  export_base()  monthly, with the tables: for every player on the newest list,
                 the other players whose best rating by about the same age is
                 close to theirs, and when those bests were set, so a new
                 rating at a new age can be turned into a new rank without the
                 whole database.
  update()       hourly: fetch the broadcasts, write live.json.
Both files live on the repository's `live` branch, so the hourly job does not
have to publish the whole site; the page reads live.json from there.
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
WINDOW = 200          # rating window around each player kept for re-ranking
AHEAD = 0.25          # years of age after the list kept (a list is valid for a month)
KINDS = ("standard", "rapid", "blitz")


# ------------------------------------------------------------------ monthly part

def export_base(db, site_dir: Path, out: Path, kind: str = "standard", log=print) -> None:
    from .build import personal_bests, MIN_AGE
    newest = max(db.months)
    table = json.loads((site_dir / "data" / f"{newest:%Y-%m}.json").read_text())
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    pk = sorted((p for p in db._peaks if p[3] <= newest and p[0] >= MIN_AGE), key=lambda p: p[0])
    ages = np.array([p[0] for p in pk]); rts = np.array([p[1] for p in pk], dtype=float)
    keys = [p[2] for p in pk]; girl = np.array([p[4] == "F" for p in pk])
    kid = {k: i for i, k in enumerate(dict.fromkeys(keys))}
    kix = np.array([kid[k] for k in keys])
    months = sorted(db.months)
    prev_month = months[-2] if len(months) > 1 else None
    prev = {k: rt for (ld, k, a, rt, sx) in db.history if ld == prev_month}
    lists = {}
    for which in ("open", "girls"):
        rows = []
        for r in table.get(which, []):
            n_now = int(np.searchsorted(ages, r["age"] + 1e-9, side="right"))
            n_end = int(np.searchsorted(ages, r["age"] + AHEAD + 1e-9, side="right"))
            sel = np.nonzero((rts[:n_end] > r["rating"] - WINDOW) & (kix[:n_end] != kid.get(str(r["fide_id"]), -1))
                             & (girl[:n_end] if which == "girls" else True))[0]
            # for each other player near this rating: best by the list age, then any
            # new bests set in the next months of age  ->  [best, age1, r1, age2, r2, ...]
            others = {}
            for s in sel:
                o = others.setdefault(int(kix[s]), [-1.0, []])
                if s < n_now:
                    o[0] = max(o[0], rts[s])
                elif rts[s] > max([o[0]] + [x[1] for x in o[1]]):
                    o[1].append((round(float(ages[s]), 3), int(rts[s])))
            near = []
            for b0, later in others.values():
                top = max([b0] + [x[1] for x in later])
                if top <= r["rating"] - WINDOW or b0 > r["rating"] + WINDOW:
                    continue
                near.append([int(b0)] + [v for x in later for v in x])
            rows.append(dict(id=r["fide_id"], rank=r["rank"], rating=r["rating"], age=r["age"], near=near,
                             prev=prev.get(str(r["fide_id"]))))
        lists[which] = rows
    out.mkdir(parents=True, exist_ok=True)
    p = out / "live_base.json"
    base = json.loads(p.read_text()) if p.exists() else {}
    if "kinds" not in base:
        base = {"kinds": {}}
    base["kinds"][kind] = {"month": f"{newest:%Y-%m}", "prev_month": f"{prev_month:%Y-%m}" if prev_month else None,
                           "lists": lists}
    p.write_text(json.dumps(base, separators=(",", ":")))
    log(f"live: {kind} base written for {newest:%Y-%m}")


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


def fetch(since: dt.datetime, log=print) -> dict[str, dict]:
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
        players = _get(f"/broadcast/{t['id']}/players")
        time.sleep(1)                     # be gentle with Lichess
        if not players:
            continue
        ev = dict(name=t.get("name", ""), url=t.get("url", ""), end=end.isoformat() if end else None, players={})
        for p in players:
            fid = p.get("fideId")
            for kind, diff in (p.get("ratingDiffs") or {}).items() if fid else ():
                if kind in KINDS and diff is not None:
                    ev["players"].setdefault(kind, {})[str(fid)] = [float(diff), int(p.get("played") or 0)]
        out[t["id"]] = ev
    log(f"live: {len(out)} broadcasts fetched from Lichess")
    return out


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
    store.update(fresh)
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=keep_days)
    store = {k: v for k, v in store.items() if not v.get("end") or dt.datetime.fromisoformat(v["end"]) > cut}
    p.write_text(json.dumps(store, separators=(",", ":")))
    return store


def by_player(store: dict, kind: str, list_date: dt.date) -> dict[int, dict]:
    """fide id -> {"cur": [...], "late": [...]}, each [name, url, change, games].
    "cur": events ending after the list's closing date (they belong on the next
    list); "late": events of the list's own rating period, which FIDE may not
    have rated yet because they were sent in late."""
    closing = closing_of(list_date)
    prev_closing = closing_of((list_date.replace(day=1) - dt.timedelta(days=1)).replace(day=1))
    out: dict[int, dict] = {}
    for ev in store.values():
        end = dt.datetime.fromisoformat(ev["end"]) if ev.get("end") else None
        if end is not None and end <= prev_closing:
            continue
        part = "cur" if end is None or end > closing else "late"
        for fid, (diff, games) in ev["players"].get(kind, {}).items():
            out.setdefault(int(fid), {"cur": [], "late": []})[part].append([ev["name"], ev["url"], diff, games])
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
        tot = sum(e[2] for i, e in enumerate(events) if mask >> i & 1)
        d = abs(tot - moved)
        if err is None or d < err - 1e-9:
            best, err = mask, d
    if err > 1.5 + 0.5 * len(events):
        return []
    return [e for i, e in enumerate(events) if not best >> i & 1 and abs(e[2]) >= 0.05]


def _above(near, age, rating):
    """How many of the other players' best ratings by `age` are above `rating`."""
    n = 0
    for o in near:
        best = o[0]
        for j in range(1, len(o), 2):
            if o[j] <= age + 1e-9:
                best = max(best, o[j + 1])
        n += best > rating
    return n


def update(folder: Path, today: dt.date | None = None, log=print, fetch_now=True) -> bool:
    """folder holds live_base.json (from the monthly build); writes live.json there."""
    bp = folder / "live_base.json"
    if not bp.exists():
        log("live: no base yet (made by the monthly build)")
        return False
    base = json.loads(bp.read_text())
    if "kinds" not in base:
        log("live: base is in an old format; waiting for the next monthly build")
        return False
    today = today or dt.datetime.now(dt.timezone.utc).date()
    earliest = min(dt.date.fromisoformat(p_["month"] + "-01") for p_ in base["kinds"].values())
    since = closing_of((earliest.replace(day=1) - dt.timedelta(days=1)).replace(day=1))
    store = remember(folder, fetch(since, log) if fetch_now else {})
    kinds = {}
    for kind, part in base["kinds"].items():
        list_date = dt.date.fromisoformat(part["month"] + "-01")
        games = by_player(store, kind, list_date)
        grown = min(max((today - list_date).days, 0) / 365.25, AHEAD)
        kinds[kind] = {"month": part["month"], "lists": {}}
        for which, rows in part["lists"].items():
            out = []
            for r in rows:
                g = games.get(int(r["id"])) or {"cur": [], "late": []}
                evs = [x + [False] for x in g["cur"]] + \
                      [x + [True] for x in not_yet_rated(g["late"], r["rating"], r.get("prev"))]
                diff = sum(x[2] for x in evs)
                if abs(diff) < 0.05:
                    diff, evs = 0.0, []
                live, age = r["rating"] + diff, r["age"] + grown
                rank = r["rank"] - _above(r["near"], r["age"], r["rating"]) + _above(r["near"], age, live)
                e = dict(id=r["id"], age=round(age, 2), rank=max(1, rank))
                if evs:
                    # events: [name, url, change, games, rated late]
                    e.update(live=round(live, 1), diff=round(diff, 1), games=sum(x[3] for x in evs),
                             events=[[x[0], x[1], round(x[2], 1), x[3], x[4]] for x in evs[:6]])
                out.append(e)
            kinds[kind]["lists"][which] = out
    doc = dict(updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
               today=today.isoformat(), source="Lichess broadcasts", kinds=kinds)
    (folder / "live.json").write_text(json.dumps(doc, separators=(",", ":")))
    log("live: " + ", ".join(f"{k} {sum(1 for v in l['lists'].values() for e in v if 'live' in e)} with games"
                             for k, l in kinds.items()))
    return True
