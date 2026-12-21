"""Exact ages for "Youngest to each rating", and who could still beat each record.

FIDE publishes ratings once a month, so the list only says in which month a
player first appeared with, say, 2500. FIDE's individual calculation pages
(ratings.fide.com, one per player and rating period) list every rated game of
that period with its rating change, tournament by tournament with start and end
dates. Adding the changes game by game to the rating the player started the
period with shows in which game the rating first reached the milestone; the day
of that game is estimated from the tournament's dates and its number of games.
With an exact birthday this gives the age on that day.

Results are kept in data/exact_dates.json so each player is fetched only once.
FIDE often refuses GitHub's servers; what could not be fetched is tried again
next month, and the list age is shown meanwhile.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import json
import re
import time
import urllib.request
from pathlib import Path

URL = "https://ratings.fide.com/a_indv_calculations.php?id_number={id}&rating_period={period}&t=0"
UA = "Mozilla/5.0 (prodigy-index; github.com/massivokoffino-design/Prodigy-watch)"
DATES = re.compile(r"^(.*?)\s*(\d{4}-\d\d-\d\d)\s+(\d{4}-\d\d-\d\d)\s*$")
GAME = re.compile(r"(-?\d+\.\d\d)\s*$")


def fetch(fide_id: int, period: str, tries=2, timeout=20) -> str | None:
    req = urllib.request.Request(URL.format(id=fide_id, period=period),
                                 headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest",
                                          "Referer": "https://ratings.fide.com/calculations.phtml"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            time.sleep(3)
    return None


def parse(page: str):
    """-> (total change, [ {name, start, end, ro, games: [k*chg, ...]} ]) or None."""
    text = htmllib.unescape(re.sub(r"<[^>]+>", "\n", page)).replace("\xa0", " ")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    m = re.search(r"Total change:\s*(-?\d+(?:\.\d+)?)", " ".join(lines))
    total = float(m.group(1)) if m else None
    tours, cur, i = [], None, 0
    while i < len(lines):
        l = lines[i]
        d = DATES.match(l)
        if d and i > 0:
            cur = dict(name=lines[i - 1], start=d.group(2), end=d.group(3), ro=None, games=[])
            tours.append(cur)
            i += 1
            continue
        if cur is not None and l.startswith("Rc") and "K*chg" in l:
            nums = []
            j = i + 1
            while j < len(lines) and len(nums) < 7:
                nums += re.findall(r"-?\d+(?:\.\d+)?", lines[j]); j += 1
            if len(nums) >= 2:
                cur["ro"] = float(nums[1])
            # games: each ends with  result, 1, chg, K, K*chg  (one value per line)
            k = j
            while k < len(lines) and not DATES.match(lines[k]):
                if (re.fullmatch(r"[01]\.\d\d", lines[k]) and k + 4 < len(lines) and lines[k + 1] == "1"
                        and re.fullmatch(r"-?\d+\.\d\d", lines[k + 2]) and re.fullmatch(r"\d+", lines[k + 3])
                        and re.fullmatch(r"-?\d+\.\d\d", lines[k + 4])):
                    cur["games"].append(float(lines[k + 4]))
                    k += 5
                    continue
                k += 1
            i = k - 1 if k > j else j
        i += 1
    if not tours:
        return None
    return total, tours


def crossing(parsed, start_rating: float, target: int):
    """The game in which the running rating first reached `target`."""
    total, tours = parsed
    if total is not None and abs(sum(sum(t["games"]) for t in tours) - total) > 1.0:
        return None                                  # page not read completely
    run = start_rating
    for t in sorted(tours, key=lambda t: (t["end"], t["start"])):
        n = len(t["games"])
        for g, ch in enumerate(t["games"], 1):
            run += ch
            if run >= target - 0.5:                  # FIDE rounds the new rating
                s, e = dt.date.fromisoformat(t["start"]), dt.date.fromisoformat(t["end"])
                day = s + dt.timedelta(days=round((e - s).days * (g - 1) / max(n - 1, 1)))
                return dict(date=day.isoformat(), tour=t["name"], start=t["start"], end=t["end"], game=g, games=n)
    return None


def enrich(db, site_dirs: list[Path], data_dir: Path, log=print, budget=400) -> None:
    """Add exact ages to milestones.json, re-order each list by them, and add the
    players who could still beat each record."""
    src = site_dirs[0] / "data" / "milestones.json"
    ms = json.loads(src.read_text())
    cache_p = data_dir / "exact_dates.json"
    cache = json.loads(cache_p.read_text()) if cache_p.exists() else {}
    birth = {}
    for (ld, k, a, rt, sx) in db.history:          # exact birthday = list date - exact age
        if k not in birth and db.meta.get(k, {}).get("bk"):
            birth[k] = ld - dt.timedelta(days=round(a * 365.25))
    rating_on = {(k, ld): rt for (ld, k, a, rt, sx) in db.history}
    months = sorted(db.months)
    fetched = 0
    fails = 0                  # FIDE often stops answering GitHub: give up after a few misses
    started = time.time()
    for lab in ("open", "girls"):
        for t, rows in ms[lab].items():
            for r in rows:
                name, fed, age, rt, month, k = r[:6]
                if not str(k).isdigit():
                    continue
                key = f"{k}|{month}|{t}"
                if key not in cache and fetched < budget and fails < 6 and time.time() - started < 900:
                    ld = dt.date.fromisoformat(month + "-01")
                    i = months.index(ld) if ld in months else -1
                    page = fetch(int(k), f"{ld:%Y-%m-%d}")
                    fetched += 1
                    time.sleep(1.5)
                    if page is None:
                        fails += 1
                        continue                     # try again next time
                    fails = 0
                    parsed = parse(page)
                    # start from the rating on the previous list (FIDE's own "Ro" can be
                    # an older one for tournaments that were sent in late)
                    ro = rating_on.get((k, months[i - 1])) if i > 0 else None
                    if ro is None and parsed:
                        late = sorted((x for x in parsed[1] if x["ro"]), key=lambda x: x["start"])
                        ro = late[-1]["ro"] if late else None
                    hit = crossing(parsed, ro, int(t)) if parsed and ro else None
                    cache[key] = hit or {"none": True}
                hit = cache.get(key)
                if hit and not hit.get("none") and k in birth:
                    d = dt.date.fromisoformat(hit["date"])
                    exact_age = (d - birth[k]).days / 365.25
                    if exact_age <= age + 0.01:      # never later than the list says
                        r[6:] = [round(exact_age, 3), hit["date"], hit["tour"], hit["game"], hit["games"]]
            rows.sort(key=lambda r: r[6] if len(r) > 6 else r[2])
    cache_p.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True))
    ms["challengers"] = challengers(db, ms)
    ms["list_date"] = f"{max(db.months):%Y-%m-%d}"
    for d in site_dirs:
        (d / "data" / "milestones.json").write_text(json.dumps(ms, ensure_ascii=False, separators=(",", ":")))
    n_exact = sum(len(r) > 6 for lab in ("open", "girls") for rows in ms[lab].values() for r in rows)
    log(f"exact ages: {n_exact} records with an exact date ({fetched} FIDE pages asked for"
        + (", FIDE stopped answering" if fails >= 6 else "") + ")")


def challengers(db, ms, top=40, skip=("2100",)):
    """Juniors on the newest list who are younger now than each record holder was
    and have not reached the rating yet: how much they still need, by when."""
    newest = max(db.months)
    now = {}
    for (ld, k, a, rt, sx) in db.history:
        if ld == newest:
            now[k] = (a, rt, sx)
    out = {"open": {}, "girls": {}}
    for lab in ("open", "girls"):
        for t, rows in ms[lab].items():
            if not rows or t in skip:          # too little data below 2100 for a fair list
                continue
            rec = rows[0]
            rec_age = rec[6] if len(rec) > 6 else rec[2]
            reached = {r[5] for r in rows}
            c = []
            for k, (a, rt, sx) in now.items():
                if lab == "girls" and sx != "F":
                    continue
                if rt >= int(t) or a >= rec_age or k in reached or int(t) - rt > 400:
                    continue
                m = db.meta.get(k, {})
                c.append([m.get("name", "?"), m.get("fed", ""), round(a, 3), int(rt), int(t) - int(rt),
                          k, bool(m.get("bk"))])
            # most likely first: fewest points needed per year left
            c.sort(key=lambda x: x[4] / max(rec_age - x[2], 0.02))
            out[lab][t] = dict(record_age=rec_age, holder=rec[0], players=c[:top])
    return out
