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
            rows.append(dict(id=r["fide_id"], rank=r["rank"], rating=r["rating"], age=r["age"], near=near))
        lists[which] = rows
    out.mkdir(parents=True, exist_ok=True)
    p = out / "live_base.json"
    base = json.loads(p.read_text()) if p.exists() else {}
    if "kinds" not in base:
        base = {"kinds": {}}
    base["kinds"][kind] = {"month": f"{newest:%Y-%m}", "lists": lists}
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
            if e.code == 404:
                return None
            raise
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def fetch(list_date: dt.date, log=print) -> dict[str, dict[int, dict]]:
    """kind -> fide id -> {diff, games, events}, from broadcasts since the list."""
    closing = dt.datetime.combine(list_date - dt.timedelta(days=3), dt.time(23, 59), dt.timezone.utc)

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
        if not (top.get("past") or {}).get("nextPage") or (last and last < closing):
            break
        time.sleep(1)
    out = {k: {} for k in KINDS}
    used = 0
    for b in tours:
        t = b.get("tour", {})
        end = ended(b)
        if end is not None and end <= closing:
            continue                      # already on the current list
        players = _get(f"/broadcast/{t['id']}/players")
        time.sleep(1)                     # be gentle with Lichess
        if not players:
            continue
        used += 1
        for p in players:
            fid = p.get("fideId")
            if not fid:
                continue
            for kind, diff in (p.get("ratingDiffs") or {}).items():
                if kind not in out or diff is None:
                    continue
                e = out[kind].setdefault(int(fid), dict(diff=0.0, games=0, events=[]))
                e["diff"] += float(diff)
                e["games"] += int(p.get("played") or 0)
                e["events"].append([t.get("name", ""), t.get("url", "")])
    log(f"live: {used} broadcasts since {closing:%Y-%m-%d}; "
        + ", ".join(f"{k} {len(v)} players" for k, v in out.items()))
    return out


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


def update(folder: Path, today: dt.date | None = None, log=print) -> bool:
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
    fetched: dict[str, dict] = {}
    kinds = {}
    for kind, part in base["kinds"].items():
        list_date = dt.date.fromisoformat(part["month"] + "-01")
        if part["month"] not in fetched:
            fetched[part["month"]] = fetch(list_date, log)
        games = fetched[part["month"]].get(kind, {})
        grown = min(max((today - list_date).days, 0) / 365.25, AHEAD)
        kinds[kind] = {"month": part["month"], "lists": {}}
        for which, rows in part["lists"].items():
            out = []
            for r in rows:
                g = games.get(int(r["id"]))
                diff = g["diff"] if g and abs(g["diff"]) >= 0.05 else 0.0
                live, age = r["rating"] + diff, r["age"] + grown
                rank = r["rank"] - _above(r["near"], r["age"], r["rating"]) + _above(r["near"], age, live)
                e = dict(id=r["id"], age=round(age, 2), rank=max(1, rank))
                if diff:
                    e.update(live=round(live, 1), diff=round(diff, 1), games=g["games"], events=g["events"][:4])
                out.append(e)
            kinds[kind]["lists"][which] = out
    doc = dict(updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
               today=today.isoformat(), source="Lichess broadcasts", kinds=kinds)
    (folder / "live.json").write_text(json.dumps(doc, separators=(",", ":")))
    log("live: " + ", ".join(f"{k} {sum(1 for v in l['lists'].values() for e in v if 'live' in e)} with games"
                             for k, l in kinds.items()))
    return True
