"""What changed with each monthly list, in a few lines: data/news.json, shown under
"New in January" on the page. Everything comes from the lists and the tables already
made, so it writes itself each month.

{month: {head: {...}, records, climbs, gains, fresh, titles, left}}, newest 24 months.
A player is [key, name, fed, title, age] followed by what the line needs."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from pathlib import Path

MONTHS = 24
BIG = ("GM", "IM", "WGM", "WIM")                 # named one by one; the others are counted
ORDER = ("GM", "IM", "WGM", "WIM", "FM", "WFM", "CM", "WCM")


def _who(r, name=None) -> list:
    return [str(r["fide_id"]), name or r["name"], r["fed"], r.get("title") or "", round(r["age"], 2)]


def climb(now: int, moved: int) -> float:
    """19th to 2nd is bigger news than 90th to 60th."""
    return math.log((now + moved + 3) / (now + 3))


def month_news(d: dt.date, table: dict, before: dict | None, now: dict, prev: dict, milestones: dict,
               display=lambda n: n, titles=True) -> dict:
    """now and prev: {key: row} of every junior on this list and on the one before."""
    key, out = f"{d:%Y-%m}", {}
    sexes = (("open", 50, 5, 4), ("girls", 20, 3, 3))      # list, how far down, smallest climb, lines

    records = []
    for sex, *_ in sexes:
        for t, rows in milestones.get(sex, {}).items():
            if int(t) < (2300 if sex == "open" else 2200):
                continue
            then = [r for r in rows if r[4] <= key]         # the order as it was that month
            for place, r in enumerate(then[:5], 1):
                if r[4] == key and r[5] in now:
                    records.append([*_who(now[r[5]], r[0]), sex, int(t), place, r[2]])
    # one line per player: the best place, then the highest rating
    records.sort(key=lambda r: (r[7], -r[6], r[5] != "open"))
    seen: set = set()
    out["records"] = [r for r in records if not (r[0] in seen or seen.add(r[0]))][:5]

    for name in ("climbs", "fresh"):
        out[name] = {}
    for sex, deep, least, lines in sexes:
        rows = [r for r in table[sex] if r["rank"] <= deep]
        up = [r for r in rows if isinstance(r["d_month"], int) and r["d_month"] >= least]
        up.sort(key=lambda r: -climb(r["rank"], r["d_month"]))
        out["climbs"][sex] = [[*_who(r), r["rank"] + r["d_month"], r["rank"]] for r in up[:lines]]
        new = sorted((r for r in rows if r["d_month"] == "new"), key=lambda r: r["rank"])
        out["fresh"][sex] = [[*_who(r), r["rating"], r["rank"]] for r in new[:lines]]

    floor = 2200
    gains = [(r["rating"] - prev[k]["rating"], k) for k, r in now.items() if k in prev and r["rating"] >= floor]
    gains.sort(key=lambda g: (-g[0], -now[g[1]]["rating"]))
    out["gains"] = [[*_who(now[k], display(now[k]["name"])), prev[k]["rating"], now[k]["rating"]] for g, k in gains[:4] if g >= 30]

    named, more = [], {}
    if titles:
        for k, r in now.items():
            t, old = r.get("title") or "", (prev.get(k) or {}).get("title") or ""
            if k not in prev or t == old or t not in ORDER or (old in ORDER and ORDER.index(old) < ORDER.index(t)):
                continue
            if t in BIG:
                named.append(_who(r, display(r["name"])))
            else:
                more[t] = more.get(t, 0) + 1
        named.sort(key=lambda r: (BIG.index(r[3]), r[4]))
    out["titles"] = {"named": named[:10], "rest": max(0, len(named) - 10), "more": [[t, more[t]] for t in ORDER if t in more]}

    # best placed of those who are no longer juniors
    gone = [r for r in (before or {}).get("open", []) if str(r["fide_id"]) not in now and r["age"] > 17.5]
    gone.sort(key=lambda r: r["rank"])
    out["left"] = [[*_who(r), r["rank"]] for r in gone[:4] if r["rank"] <= 100]

    out["head"] = headline(out)
    return out


def headline(n: dict) -> dict | None:
    """The one thing to say first."""
    top = [r for r in n["records"] if r[7] == 1 and r[6] >= (2400 if r[5] == "open" else 2300)]
    if top:
        return {"kind": "record", "p": top[0]}
    first = [r for r in n["climbs"]["open"] if r[6] == 1]
    high = [r for r in n["climbs"]["open"] if r[6] <= 20]
    if first:
        return {"kind": "climb", "p": first[0]}
    gm = [r for r in n["titles"]["named"] if r[3] == "GM" and r[4] < 14]
    if gm:
        return {"kind": "title", "p": gm[0]}
    for kind, rows in (("climb", high), ("climb", n["climbs"]["open"]), ("record", n["records"]), ("climb", n["climbs"]["girls"]), ("gain", n["gains"])):
        if rows:
            return {"kind": kind, "p": rows[0], **({"girls": True} if rows is n["climbs"]["girls"] else {})}
    return None


def unlink(out: dict, data_dir: Path) -> None:
    """Players without a page of their own lose their key, so the site shows the name without a link."""
    if not (data_dir / "search.json").exists():
        return
    players = json.loads((data_dir / "players.json").read_text())
    have = {str(p["key"]) for p in players} if isinstance(players, list) else set(players)
    have |= {str(r[0]) for r in json.loads((data_dir / "search.json").read_text())}

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            if len(x) >= 5 and isinstance(x[0], str) and isinstance(x[1], str):
                if x[0] not in have:
                    x[0] = ""
            else:
                for v in x:
                    walk(v)
    walk(out)


def export(db, data_dir: Path, titles=True, log=print) -> None:
    """data_dir: the site's data folder, with the monthly tables and milestones.json."""
    from .build import display_name as plain

    def display_name(n):                                   # FIDE tells Chinese namesakes apart with letters: Wang, Yinuo(LN)
        return re.sub(r"\([A-Z]+\)", "", plain(n)).strip()
    milestones = json.loads((data_dir / "milestones.json").read_text())
    months = [m for m in db.months if (data_dir / f"{m:%Y-%m}.json").exists()][-MONTHS - 1:]
    rows = {m: {str(r["fide_id"]): r for r in db.eligible(m)} for m in months}
    tables = {m: json.loads((data_dir / f"{m:%Y-%m}.json").read_text()) for m in months}
    out = {f"{b:%Y-%m}": month_news(b, tables[b], tables[a], rows[b], rows[a], milestones, display_name, titles)
           for a, b in zip(months, months[1:])}
    unlink(out, data_dir)
    (data_dir / "news.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    log(f"news: {len(out)} months")
