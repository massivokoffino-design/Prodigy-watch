"""What changed with each monthly list, in a few lines, by rating and by world rank:
data/news.json, one for classical, rapid and blitz. The page shows all three together
under "New in January", on every tab. Everything comes from the lists and the tables
already made, so it writes itself each month.

{month: {head: {...}, records, climbs, first, gains, fresh, titles, left}}, newest 24 months.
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
    # FIDE tells Chinese namesakes apart with letters: Wang, Yinuo(LN)
    return [str(r["fide_id"]), re.sub(r"\([A-Z]+\)", "", name or r["name"]).strip(), r["fed"], r.get("title") or "", round(r["age"], 2)]


def climb(now: int, moved: int) -> float:
    """19th to 2nd is bigger news than 90th to 60th."""
    return math.log((now + moved + 3) / (now + 3))


def _records(key, milestones, now, by, wanted) -> list:
    """The five youngest ever to a rating or a place in the world, when one of them is new."""
    out = []
    for sex in ("open", "girls"):
        for t, rows in milestones.get(sex, {}).items():
            if not wanted(sex, int(t)):
                continue
            then = [r for r in rows if r[4] <= key]         # the order as it was that month
            out += [[*_who(now[r[5]], r[0]), sex, int(t), place, r[2], by]
                    for place, r in enumerate(then[:5], 1) if r[4] == key and r[5] in now]
    # one line per player: the best place, then the hardest goal, then the open list
    out.sort(key=lambda r: (r[7], -r[6] if by == "rating" else r[6], r[5] != "open"))
    seen: set = set()
    return [r for r in out if not (r[0] in seen or seen.add(r[0]))]


def month_news(d: dt.date, table: dict, before: dict | None, now: dict, prev: dict, milestones: dict,
               display=lambda n: n, titles=True, world: dict | None = None, world_ms: dict | None = None,
               first=()) -> dict:
    """now and prev: {key: row} of every junior on this list and on the one before.
    world, world_ms: the same tables by world rank. first: [(key, place, goal)], new in the world's top."""
    key, out = f"{d:%Y-%m}", {}
    sexes = (("open", 50, 5, 3), ("girls", 20, 3, 2))      # list, how far down, smallest climb, lines

    out["records"] = _records(key, milestones, now, "rating", lambda sex, t: t >= (2300 if sex == "open" else 2200))[:3] \
        + _records(key, world_ms or {}, now, "world", lambda sex, t: t <= (500 if sex == "open" else 1000))[:3]

    out["climbs"] = {}
    for sex, deep, least, lines in sexes:
        moved: dict = {}                                   # key: [row, [from, to] by rating, the same by world rank]
        for i, t in enumerate((table, world or {}), 1):
            for r in t.get(sex, []):
                if isinstance(r["d_month"], int):
                    moved.setdefault(str(r["fide_id"]), [r, None, None])[i] = [r["rank"] + r["d_month"], r["rank"]]

        def size(m):
            return max([climb(p[1], p[0] - p[1]) for p in m[1:] if p and p[1] <= deep and p[0] - p[1] >= least] or [0])
        up = sorted((m for m in moved.values() if size(m) > 0), key=lambda m: -size(m))
        out["climbs"][sex] = [[*_who(m[0]), m[1], m[2]] for m in up[:lines]]
    new = sorted((r for r in table["open"] if r["d_month"] == "new" and r["rank"] <= 50), key=lambda r: r["rank"])
    out["fresh"] = [[*_who(r), r["rating"], r["rank"]] for r in new[:2]]
    out["first"] = [[*_who(now[k], display(now[k]["name"])), place, goal]
                    for k, place, goal in sorted(first, key=lambda f: (f[2], f[1]))
                    if k in now and not any(r[0] == k and r[9] == "world" and r[6] == goal for r in out["records"])][:3]

    floor = 2200
    gains = [(r["rating"] - prev[k]["rating"], k) for k, r in now.items() if k in prev and r["rating"] >= floor]
    gains.sort(key=lambda g: (-g[0], -now[g[1]]["rating"]))
    out["gains"] = [[*_who(now[k], display(now[k]["name"])), prev[k]["rating"], now[k]["rating"]] for g, k in gains[:3] if g >= 30]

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
    out["titles"] = {"named": named[:8], "rest": max(0, len(named) - 8), "more": [[t, more[t]] for t in ORDER if t in more]}

    # best placed of those who are no longer juniors
    gone = [r for r in (before or {}).get("open", []) if str(r["fide_id"]) not in now and r["age"] > 17.5]
    gone.sort(key=lambda r: r["rank"])
    out["left"] = [[*_who(r), r["rank"]] for r in gone[:4] if r["rank"] <= 100]

    out["head"] = headline(out)
    return out


def headline(n: dict) -> dict | None:
    """The one thing to say first, and how big it is: the page shows the biggest of the three lists."""
    found = []
    for r in n["records"]:
        hard = r[6] >= (2400 if r[5] == "open" else 2300) if r[9] == "rating" else r[6] <= (200 if r[5] == "open" else 500)
        found.append((90 + (r[9] == "rating") if r[7] == 1 and hard else 45 - r[7], "record", r))
    for r in n["titles"]["named"]:
        if r[3] == "GM" and r[4] < 14:
            found.append((95, "title", r))
        elif r[3] == "IM" and r[4] < 12.5:
            found.append((85, "title", r))
    for sex in ("open", "girls"):
        for r in n["climbs"][sex]:
            a, b = r[5] or (0, 0)
            if a > b:
                found.append(((80 if b == 1 else 50 if b <= 20 else 40) + 5 * climb(b, a - b) - 20 * (sex == "girls"), "climb", r + [sex]))
    for r in n["gains"]:
        found.append((10, "gain", r))
    if not found:
        return None
    score, kind, p = max(found, key=lambda f: f[0])
    return {"kind": kind, "p": p, "s": round(score, 1)}


TOPS = (10, 20, 50, 100, 200, 500, 1000)


def firsts(db, counts_dir: Path, months) -> dict:
    """{month: [(key, place, goal)]}: who stood in the world's top 1000, 500, 200 ... for the first time."""
    from . import world
    wr = world.world_ranks(counts_dir)
    best: dict = {}
    out: dict = {m: [] for m in months}
    for ld, k, a, rating, sx in sorted(db.history, key=lambda h: h[0]):
        w = wr(ld, rating) if rating >= 2250 else None
        if not w or w > TOPS[-1]:
            continue
        old = best.get(k, 10 ** 9)
        if w < old:
            best[k] = w
            goal = next(t for t in TOPS if w <= t)
            if ld in out and old > goal:
                out[ld].append((k, w, goal))
    return out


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


def export(db, data_dir: Path, titles=True, counts_dir: Path | None = None, log=print) -> None:
    """data_dir: the site's data folder, with the monthly tables and milestones.json.
    counts_dir: where the world counts are, once they are complete for this kind."""
    from .build import display_name

    def read(p, default=None):
        return json.loads(p.read_text()) if p.exists() else default
    milestones = read(data_dir / "milestones.json")
    months = [m for m in db.months if (data_dir / f"{m:%Y-%m}.json").exists()][-MONTHS - 1:]
    rows = {m: {str(r["fide_id"]): r for r in db.eligible(m)} for m in months}
    tables = {m: read(data_dir / f"{m:%Y-%m}.json") for m in months}
    places = {m: read(data_dir / "world" / f"{m:%Y-%m}.json") if counts_dir else None for m in months}
    world_ms = read(data_dir / "world_milestones.json") if counts_dir else None
    new = firsts(db, counts_dir, months) if counts_dir else {}
    out = {f"{b:%Y-%m}": month_news(b, tables[b], tables[a], rows[b], rows[a], milestones, display_name, titles,
                                    places[b], world_ms, new.get(b, ()))
           for a, b in zip(months, months[1:])}
    unlink(out, data_dir)
    (data_dir / "news.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    log(f"news: {len(out)} months")
