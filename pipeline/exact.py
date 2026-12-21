"""Exact ages for "Youngest to each rating", and who could still beat each record.

A FIDE list only says in which month a player first appeared with, say, 2500. Two
sources tell on which day it happened:

  FIDE's calculation pages (ratings.fide.com, one per player and list): every
      rated game of the period with its rating change, tournament by tournament
      with start and end dates. They exist from about 2008. The day of a
      single game is not given.
  Lichess' broadcast database (database.lichess.org, one file per month since
      2020): the same tournament games with the date each was played.

The rating changes are added game by game, ending at the rating on the list, to
find the game that first took the player to the milestone. With the date of
that game the result is marked "game" (exact). With only the tournament's dates
the day is estimated and marked with how many days it can be off.

What was fetched is kept (data/fide_games.json, data/otb_games.json), so nothing is
asked for twice, and data/exact_dates.json holds the results. `python run.py exact`
fetches (its own daily job); the site build only reads the results.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://ratings.fide.com/a_indv_calculations.php?id_number={id}&rating_period={period}&t=0"
OTB = "https://database.lichess.org/broadcast/lichess_db_broadcast_{month}.pgn.zst"
UA = "Mozilla/5.0 (prodigy-index; github.com/massivokoffino-design/Prodigy-watch)"
FIDE_FROM, OTB_FROM = "2008-01", "2020-01"


# ------------------------------------------------------------- FIDE's pages

def fetch(fide_id: int, period: str, timeout=20) -> str | None:
    req = urllib.request.Request(URL.format(id=fide_id, period=period),
                                 headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest",
                                          "Referer": "https://ratings.fide.com/calculations.phtml"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def _text(h: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", h)).replace("\xa0", " ")).strip()


def parse(page: str) -> dict | None:
    """-> {total, tours: [{name, start, end, games: [[opponent, elo, result, change], ...]}]};
    {"empty": True} when FIDE says it has no records; None if it is not such a page."""
    if "No records found" in page:
        return {"empty": True}
    m = re.search(r"Total change:.*?(-?\d+(?:\.\d+)?)", _text(page))
    total = float(m.group(1)) if m else None
    tours = []
    # each tournament is a title line, a line with two dates, then a table of games
    for block in re.split(r'(?=<div class="rtng_line01"><a )', page)[1:]:
        dates = re.findall(r"dates_span[^>]*>\s*(\d{4}-\d\d-\d\d)", block)
        name = re.search(r'rtng_line01">(.*?)</div>', block, re.S)
        if len(dates) < 2 or not name:
            continue
        games = []
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", block, re.S):
            c = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            # opponent, title, title, rating, federation, result, games, chg, K, K*chg
            if len(c) >= 10 and re.fullmatch(r"\d+\.\d\d", c[-5]) and re.fullmatch(r"-?\d+\.\d+", c[-1]) and c[0]:
                elo = re.search(r"\d{3,4}", c[-7])
                games.append([c[0], int(elo.group()) if elo else None, float(c[-5]), float(c[-1])])
        tours.append(dict(name=_text(name.group(1)), start=dates[0], end=dates[1], games=games))
    if total is None or not tours:
        return None
    return dict(total=total, tours=tours)


# ------------------------------------------------- Lichess' broadcast database

def otb_month(month: str, wanted: set[str], log=print) -> dict[str, list] | None:
    """The games of the wanted FIDE ids in one month: id -> [[date, opponent,
    opponent's elo, result, event, round, own elo], ...]. None if not reachable."""
    import zstandard
    req = urllib.request.Request(OTB.format(month=month), headers={"User-Agent": UA})
    try:
        raw = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        return {} if e.code == 404 else None
    except Exception:
        return None
    out: dict[str, list] = {}
    tags: dict[str, str] = {}

    def flush():
        res = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}.get(tags.get("Result", ""))
        name = " ".join(tags.get(x, "") for x in ("BroadcastName", "Event", "TimeControl", "StudyName")).lower()
        if res is None or re.search(r"rapid|blitz|bullet|freestyle|chess ?960|armageddon|tie-?break", name):
            return                                     # classical games only
        for me, op, r in (("White", "Black", res), ("Black", "White", 1 - res)):
            fid = tags.get(me + "FideId")
            if fid in wanted:
                day = (tags.get("UTCDate") or tags.get("Date") or "").replace(".", "-")
                elo = tags.get(op + "Elo", "")
                own = tags.get(me + "Elo", "")
                out.setdefault(fid, []).append([day, tags.get(op, "?"), int(elo) if elo.isdigit() else None, r,
                                                tags.get("BroadcastName") or tags.get("Event", ""), tags.get("Round", ""),
                                                int(own) if own.isdigit() else None])
    with raw:
        lines = io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(raw), encoding="utf-8", errors="replace")
        for line in lines:
            if line.startswith("["):
                k, _, v = line[1:].partition(" ")
                if k == "Event" and tags:
                    flush(); tags = {}
                tags[k] = v.strip().rstrip("]").strip('"')
        if tags:
            flush()
    log(f"  Lichess {month}: {sum(len(v) for v in out.values())} games of {len(out)} record holders")
    return out


def _surname(n: str) -> str:
    import unicodedata
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", n.split(",")[0].split()[0] if n.split() else "")


# ------------------------------------------------------- finding the day

def _day(x: str) -> dt.date:
    return dt.date.fromisoformat(x)


def from_fide(page: dict, listed: int, target: int, otb: list) -> dict | None:
    """The game in which the running rating first reached `target`, counting back
    from the rating on the list. `otb`: the player's dated games, if any."""
    tours = sorted(page["tours"], key=lambda t: (t["end"], t["start"]))
    total = sum(g[3] for t in tours for g in t["games"])
    if abs(total - page["total"]) > 1.0:
        return None                                   # page not read completely
    seq = []
    for t in tours:
        s, e, n = _day(t["start"]), _day(t["end"]), len(t["games"])
        left = [x for x in otb if (s - dt.timedelta(days=2)).isoformat() <= x[0] <= (e + dt.timedelta(days=2)).isoformat()]
        part = []
        for i, g in enumerate(t["games"]):
            hit = next((x for x in left if x[3] == g[2] and (_surname(x[1]) == _surname(g[0])
                                                              or (g[1] and x[2] == g[1]))), None)
            if hit:
                left.remove(hit)
            est = s + dt.timedelta(days=round((e - s).days * i / max(n - 1, 1)))
            part.append([_day(hit[0]) if hit else est, bool(hit), i + 1, n, t, g[3]])
        if part and all(x[1] for x in part):
            part.sort(key=lambda x: x[0])              # real playing order
            for i, x in enumerate(part):
                x[2] = i + 1
        seq += part
    run = listed - total
    for i, (day, dated, no, n, t, ch) in enumerate(seq):
        run += ch
        if run >= target - 0.5 or i == len(seq) - 1:
            if run < target - 1.5:
                return None
            # certain only if every game of that tournament is dated, so the order is known
            sure = all(x[1] for x in seq if x[4] is t)
            s, e = _day(t["start"]), _day(t["end"])
            off = 0 if sure else max((day - s).days, (e - day).days)
            return dict(date=day.isoformat(), tour=t["name"], game=no, games=n, off=off,
                        source="FIDE and Lichess" if sure else "FIDE")
    return None


def _expected(diff: float) -> float:
    d = max(-400.0, min(400.0, diff))
    return 1 / (1 + 10 ** (-d / 400))


def _round(g) -> int | None:
    m = re.match(r"\s*(\d+)", str(g[5] or ""))
    return int(m.group(1)) if m else None


def tidy(games: list) -> list:
    """Drop dates that cannot be playing days: some broadcasts have no date, or
    were put in afterwards with one day for the whole event."""
    count: dict[tuple, int] = {}
    for g in games:
        count[(g[4], g[0])] = count.get((g[4], g[0]), 0) + 1
    return [([""] + g[1:7] if count[(g[4], g[0])] > 2 else g[:7]) + g[7:] for g in games]


def _events(games: list, month_of: dict) -> list[dict]:
    """Games by event, each with the earliest and latest day it can have been played."""
    by: dict[str, list] = {}
    for g in games:
        by.setdefault(g[4], []).append(g)
    out = []
    for name, gs in by.items():
        gs.sort(key=lambda g: (_round(g) or 0, g[0] or "9"))
        rows = []
        for i, g in enumerate(gs):
            if g[0]:
                lo = hi = _day(g[0])
            else:
                first = dt.date.fromisoformat(month_of[id(g)] + "-01")
                last = (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
                before = [_day(x[0]) for x in gs[:i] if x[0]]
                after = [_day(x[0]) for x in gs[i + 1:] if x[0]]
                lo, hi = max(before + [first]), min(after + [last])
                if hi < lo:
                    lo, hi = first, last
            rows.append((lo, hi, i + 1, g))
        out.append(dict(name=name, rows=rows, n=len(gs), end=max(r[1] for r in rows)))
    return out


def from_otb(months: dict[str, list], listed: int, before: int | None, best_before: int, target: int,
             month: str, prev: str) -> dict | None:
    """Without FIDE's page: the changes worked out with FIDE's formula from the
    dated games. FIDE rates whole events, so every combination of the player's
    events in the period is tried. The date counts only if some combination
    explains the change between the two lists, and all that do agree on the day."""
    if before is None:
        return None
    first = _day(prev + "-01") - dt.timedelta(days=35)       # late reports included
    last = _day(month + "-01")
    month_of, games = {}, []
    for mm, gs in months.items():
        for g in tidy(gs):
            if g[2]:
                month_of[id(g)] = mm
                games.append(g)
    ev = [e for e in _events(games, month_of) if first < e["end"] < last]
    if not ev or len(ev) > 10:
        return None
    base_k = 10 if best_before >= 2400 else 20 if before >= 2300 else 40
    found = []
    for mask in range(1, 1 << len(ev)):
        use = [e for i, e in enumerate(ev) if mask >> i & 1]
        rows = sorted((r + (e,) for e in use for r in e["rows"]), key=lambda r: (r[0], r[1], r[2]))
        k = min(base_k, 700 // len(rows))                     # FIDE's cap for busy months
        ch = [k * (r[3][3] - _expected(before - r[3][2])) for r in rows]
        if abs(before + sum(ch) - listed) > 0.8 + 0.04 * k:
            continue
        run = float(before)
        for r, c in zip(rows, ch):
            run += c
            if run >= target - 0.5:
                break
        else:
            r = rows[-1]
        found.append((r[0], r[1], r[4]["name"], r[2], r[4]["n"]))
    if not found or len({f[:2] for f in found}) > 1:
        return None
    lo, hi, name, no, n = found[0]
    if (hi - lo).days > 10:
        return None
    day = lo + (hi - lo) // 2
    return dict(date=day.isoformat(), tour=name.split(" | ")[0], game=no, games=n, off=(hi - day).days, source="Lichess")


def needed(db, ms) -> list[tuple]:
    """(player key, list month, target, listed rating, rating on the list before, that
    list, best rating until then)."""
    months = sorted(db.months)
    rating_on = {(k, ld): rt for (ld, k, a, rt, sx) in db.history}
    out, seen = [], set()
    for lab in ("open", "girls"):
        for t, rows in ms[lab].items():
            for rank, r in enumerate(rows):
                rt, month, k = r[3], r[4], str(r[5])
                if k.isdigit() and (k, month, t) not in seen:
                    seen.add((k, month, t))
                    ld = dt.date.fromisoformat(month + "-01")
                    i = months.index(ld) if ld in months else 0
                    prev = months[i - 1] if i else None
                    best = max((x for (kk, ld_), x in rating_on.items() if kk == k and prev and ld_ <= prev), default=0)
                    out.append((rank, k, month, int(t), rt, rating_on.get((k, prev)), f"{prev:%Y-%m}" if prev else month, best))
    out.sort(key=lambda x: x[:4])                                         # record holders first
    return [x[1:] for x in out]


def collect(db, ms, data_dir: Path, log=print) -> int:
    """Fetch what is still missing and work out the dates. Returns how many are new."""
    def load(name):
        p = data_dir / name
        return json.loads(p.read_text()) if p.exists() else {}

    def save(name, d):
        (data_dir / name).write_text(json.dumps(d, ensure_ascii=False, indent=0, sort_keys=True))
    pages, otb, old = load("fide_games.json"), load("otb_games.json"), load("exact_dates.json")
    need = needed(db, ms)

    # 1. FIDE's pages. FIDE answers some of GitHub's machines and not others, so
    #    stop at once when it is silent; the next daily run gets another one.
    asked = misses = unread = 0
    for (k, month, t, rt, before, prev, best) in need:
        key = f"{k}|{month}"
        if key in pages or month < FIDE_FROM or misses >= 3:
            continue
        page = fetch(int(k), month + "-01")
        asked += 1
        if page is None:
            misses += 1
            continue
        misses = 0
        got = parse(page)
        if got is None:
            unread += 1                                # never stored: tried again
            if unread <= 2:
                log("  not understood:", key, repr(page[:300]))
        else:
            pages[key] = got
        time.sleep(1.0)
    save("fide_games.json", pages)
    log(f"exact ages: FIDE asked for {asked} pages"
        + (", no answer" if misses >= 3 else "") + (f", {unread} not understood" if unread else "")
        + f"; {len(pages)} stored")

    # 2. Dated games from Lichess for the months each rating period covers.
    want: dict[str, set] = {}
    for (k, month, t, rt, before, prev, best) in need:
        last = dt.date.fromisoformat(month + "-01") - dt.timedelta(days=1)
        m = dt.date.fromisoformat(prev + "-01") - dt.timedelta(days=20)
        while (m.year, m.month) <= (last.year, last.month):
            mm = f"{m:%Y-%m}"
            if mm >= OTB_FROM and k not in otb.get(mm, {}).get("asked", []):
                want.setdefault(mm, set()).add(k)
            m = (m.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    this_month = f"{dt.date.today():%Y-%m}"
    for mm in sorted(want):
        if mm >= this_month:
            continue                                   # not published yet
        got = otb_month(mm, want[mm], log)
        if got is None:
            log(f"  Lichess {mm}: no answer")
            break
        if not got and mm >= f"{dt.date.today() - dt.timedelta(days=45):%Y-%m}":
            continue                                   # the newest file may still be on its way
        e = otb.setdefault(mm, {"asked": [], "games": {}})
        e["asked"] = sorted(set(e["asked"]) | want[mm])
        e["games"].update(got)
        save("otb_games.json", otb)

    # 3. The dates.
    out, kinds = {}, {}
    for (k, month, t, rt, before, prev, best) in need:
        mine = {mm: e["games"][k] for mm, e in otb.items() if k in e["games"]}
        page = pages.get(f"{k}|{month}")
        hit = None
        if page and page.get("tours"):
            hit = from_fide(page, rt, t, [g for gs in mine.values() for g in tidy(gs) if g[0]])
        if hit is None:
            hit = from_otb(mine, rt, before, best, t, month, prev)
        if hit:
            out[f"{k}|{month}|{t}"] = hit
            kinds[hit["source"]] = kinds.get(hit["source"], 0) + 1
    # dates checked by hand against published reports win over everything else
    p = data_dir / "exact_manual.csv"
    if p.exists():
        import csv
        for r in csv.DictReader(p.open(encoding="utf-8")):
            out[f"{r['player']}|{r['list']}|{r['rating']}"] = dict(
                date=r["date"], tour=r["event"], game=int(r["game"]), games=int(r["games"]), off=0, source=r["source"])
    save("exact_dates.json", out)
    log(f"exact ages: {len(out)} of {len(need)} dates found: {kinds}")
    return sum(old.get(k_) != v for k_, v in out.items())


def enrich(db, site_dirs: list[Path], data_dir: Path, log=print) -> None:
    """Put the known dates into milestones.json, order each list by them, and add
    the players who could still beat each record. Reads only what is stored."""
    ms = json.loads((site_dirs[0] / "data" / "milestones.json").read_text())
    p = data_dir / "exact_dates.json"
    dates = json.loads(p.read_text()) if p.exists() else {}
    birth = {}
    for (ld, k, a, rt, sx) in db.history:          # exact birthday = list date - exact age
        if k not in birth and db.meta.get(k, {}).get("bk"):
            birth[k] = ld - dt.timedelta(days=round(a * 365.25))
    n = 0
    for lab in ("open", "girls"):
        for t, rows in ms[lab].items():
            for r in rows:
                del r[6:]
                hit = dates.get(f"{r[5]}|{r[4]}|{t}")
                if hit and hit.get("date") and r[5] in birth:
                    exact_age = (dt.date.fromisoformat(hit["date"]) - birth[r[5]]).days / 365.25
                    if exact_age <= r[2] + 0.01:     # never later than the list says
                        r += [round(exact_age, 3), hit["date"], hit["tour"], hit["game"], hit["games"], hit.get("off", 0)]
                        n += 1
            rows.sort(key=lambda r: r[6] if len(r) > 6 else r[2])
    ms["challengers"] = challengers(db, ms)
    ms["list_date"] = f"{max(db.months):%Y-%m-%d}"
    for d in site_dirs:
        (d / "data" / "milestones.json").write_text(json.dumps(ms, ensure_ascii=False, separators=(",", ":")))
    log(f"exact ages: {n} records on the site have a date")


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
            out[lab][t] = dict(record_age=rec_age, holder=rec[0], players=[x for i, x in enumerate(c) if i < top or x[4] <= 100])
    return out
