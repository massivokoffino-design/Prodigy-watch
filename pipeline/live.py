"""Live ratings: how this month's tables would look with the classical games
juniors have played since the last FIDE list.

Source: Lichess broadcasts (https://lichess.org/api). For every official
broadcast that is a FIDE classical (standard) event, Lichess lists the players
with their FIDE id and their rating change in that event, worked out with
FIDE's formula. Only events that end after the closing date of the current
list (3 days before it) count, because FIDE rates a tournament on the list after
it ends. Games that are not broadcast on Lichess are not included until FIDE's
next list.

Two parts:
  export_base()  monthly, with the tables: for every player on the newest list,
                 the best ratings other players ever had by the same age close
                 to theirs, so a new rating can be turned into a new rank
                 without the whole database.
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


# ------------------------------------------------------------------ monthly part

def export_base(db, site_dir: Path, out: Path, log=print) -> None:
    from .build import personal_bests, MIN_AGE
    newest = max(db.months)
    table = json.loads((site_dir / "data" / f"{newest:%Y-%m}.json").read_text())
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    pk = [p for p in db._peaks if p[3] <= newest and p[0] >= MIN_AGE]
    pk.sort(key=lambda p: p[0])
    ages = np.array([p[0] for p in pk]); rts = np.array([p[1] for p in pk], dtype=float)
    keys = [p[2] for p in pk]; girl = np.array([p[4] == "F" for p in pk])
    kid = {k: i for i, k in enumerate(dict.fromkeys(keys))}
    kix = np.array([kid[k] for k in keys])
    base = {"month": f"{newest:%Y-%m}", "lists": {}}
    for which in ("open", "girls"):
        rows = []
        for r in table.get(which, []):
            key = str(r["fide_id"])
            n = int(np.searchsorted(ages, r["age"] + 1e-9, side="right"))
            sel = np.nonzero((rts[:n] > r["rating"] - WINDOW) & (kix[:n] != kid.get(key, -1))
                             & (girl[:n] if which == "girls" else True))[0]
            # each other player's best by that age, near this player's rating
            best = {}
            for s in sel:
                if rts[s] > best.get(kix[s], -1):
                    best[kix[s]] = rts[s]
            near = sorted(v for v in best.values() if v <= r["rating"] + WINDOW)
            rows.append(dict(id=r["fide_id"], rank=r["rank"], rating=r["rating"], age=r["age"],
                             near=[int(v) for v in near]))
        base["lists"][which] = rows
    out.mkdir(parents=True, exist_ok=True)
    (out / "live_base.json").write_text(json.dumps(base, separators=(",", ":")))
    log(f"live: base written for {newest:%Y-%m}")


# ------------------------------------------------------------------- hourly part

def _get(path: str, ndjson=False, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(SITE + path, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode()
            if ndjson:
                return [json.loads(x) for x in body.splitlines() if x.strip()]
            return json.loads(body)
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


def fetch(list_date: dt.date, log=print) -> dict[int, dict]:
    """fide id -> {diff, games, events} from classical broadcasts since the list."""
    closing = dt.datetime.combine(list_date - dt.timedelta(days=3), dt.time(23, 59), dt.timezone.utc)
    def ended(b):
        d = (b.get("tour") or {}).get("dates") or []
        return dt.datetime.fromtimestamp(d[-1] / 1000, dt.timezone.utc) if d else None

    # the same order as lichess.org/broadcast: live ones, then finished, newest first
    tours, seen = [], set()
    for page in range(1, 21):
        top = _get(f"/api/broadcast/top?page={page}") or {}
        batch = (top.get("active") or []) + ((top.get("past") or {}).get("currentPageResults") or [])
        for b in batch:
            tid = (b.get("tour") or {}).get("id")
            if tid and tid not in seen:
                seen.add(tid); tours.append(b)
        past = (top.get("past") or {}).get("currentPageResults") or []
        last = ended(past[-1]) if past else None
        if not (top.get("past") or {}).get("nextPage") or (last and last < closing):
            break
        time.sleep(1)
    out: dict[int, dict] = {}
    used = 0
    for b in tours:
        t = b.get("tour", {})
        tc = (t.get("info") or {}).get("fideTc") or (t.get("info") or {}).get("fideTC")
        if tc != "standard":
            continue
        dates = t.get("dates") or []
        end = dates[-1] if dates else None
        if end is not None and dt.datetime.fromtimestamp(end / 1000, dt.timezone.utc) <= closing:
            continue                      # already on the current list
        players = _get(f"/broadcast/{t['id']}/players")
        time.sleep(1)                     # be gentle with Lichess
        if not players:
            continue
        used += 1
        for p in players:
            fid = p.get("fideId")
            diff = (p.get("ratingDiffs") or {}).get("standard")
            if not fid or diff is None:
                continue
            e = out.setdefault(int(fid), dict(diff=0.0, games=0, events=[]))
            e["diff"] += float(diff)
            e["games"] += int(p.get("played") or 0)
            e["events"].append([t.get("name", ""), t.get("url", "")])
    log(f"live: {used} classical broadcasts since {closing:%Y-%m-%d}, {len(out)} players")
    return out


def update(folder: Path, log=print) -> bool:
    """folder holds live_base.json (from the monthly build); writes live.json there."""
    bp = folder / "live_base.json"
    if not bp.exists():
        log("live: no base yet (made by the monthly build)")
        return False
    base = json.loads(bp.read_text())
    list_date = dt.date.fromisoformat(base["month"] + "-01")
    games = fetch(list_date, log)
    lists = {}
    for which, rows in base["lists"].items():
        out = []
        for r in rows:
            g = games.get(int(r["id"]))
            if not g or abs(g["diff"]) < 0.05:
                continue
            live = r["rating"] + g["diff"]
            near = np.array(r["near"], dtype=float)
            # others whose best by that age lies between the old and the new rating
            if live > r["rating"]:
                change = -int(((near > r["rating"]) & (near <= live)).sum())
            else:
                change = int(((near > live) & (near <= r["rating"])).sum())
            out.append(dict(id=r["id"], live=round(live, 1), diff=round(g["diff"], 1), games=g["games"],
                            rank=max(1, r["rank"] + change), events=g["events"][:4]))
        lists[which] = out
    doc = dict(updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), month=base["month"],
               source="Lichess broadcasts", lists=lists)
    (folder / "live.json").write_text(json.dumps(doc, separators=(",", ":")))
    log(f"live: {sum(len(v) for v in lists.values())} table entries changed")
    return True
