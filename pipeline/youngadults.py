"""Players from their 18th to their 25th birthday, for "Youngest to each rank".

The monthly lists we store hold juniors only. To answer "who reached the top 20
before 21?" we also need what happened after 18. data/young_adults.csv keeps,
for everyone aged 18 to 24 among the best 1000 in the world, the lists where
they stood higher than on any earlier one since turning 18. New lists are added
by world.refresh(); `rebuild` makes the whole file again from the open archive,
which has every FIDE list since 1971.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
from collections import Counter, defaultdict
from pathlib import Path

from .rank import Birthdays, age_at, norm_name

PLACE, FROM_AGE, TO_AGE = 1000, 18, 25
# No birthday in any list, and a namesake or nothing in our birthday files (checked on Wikipedia)
BORN = {("sokolov, andrei", "URS"): "1963-03-20", ("vaganian, rafael a.", "URS"): "1951-10-15", ("oll, lembit", "URS"): "1966-04-23",
        ("goldin, alexander", "URS"): "1964-02-27", ("horvath, jozsef", "HUN"): "1964-08-13"}
COLS = ["fide_id", "name", "fed", "sex", "byear", "bdate", "month", "rating", "rank"]


def _path(data_dir: Path) -> Path:
    return data_dir / "young_adults.csv"


def load(data_dir: Path) -> list[dict]:
    p = _path(data_dir)
    if not p.exists():
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return [dict(r, byear=int(r["byear"]), rating=int(r["rating"]), rank=int(r["rank"])) for r in csv.DictReader(f)]


def _save(data_dir: Path, rows: list[dict]) -> None:
    with open(_path(data_dir), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, COLS, lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["month"], r["rank"], r["name"])))


def is_woman(r: dict) -> bool:
    return (r.get("sex") or "").upper().startswith("F") or "w" in (r.get("flag") or "").lower() or (r.get("title") or "").upper().startswith("W")


def _birth(r: dict, bdays: Birthdays):
    """(date, exact) from the row, or a better date from our own birthday files."""
    d = None
    try:
        d = dt.date.fromisoformat((r.get("bdate") or "")[:10])
    except ValueError:
        pass
    y = d.year if d else int(r.get("byear") or 0)
    if not 1930 < y < 2100:
        return None
    b, known = bdays.get(int(r["fide_id"]) if str(r.get("fide_id") or "").lstrip("-").isdigit() else -1, r["name"], y)
    return (b, True) if known else (d, True) if d else (dt.date(y, 1, 1), False)


def pick(month: str, rows: list[dict], best: dict, bdays: Birthdays) -> list[dict]:
    """The rows of one list that are a new best place. best: player -> rank, updated here."""
    on, out = dt.date(int(month[:4]), int(month[5:7]), 1), []
    for r in rows:
        birth = _birth(r, bdays)
        if not birth or not FROM_AGE <= age_at(birth[0], on) < TO_AGE:
            continue
        who = (norm_name(r["name"]), birth[0].year)
        if r["rank"] >= best.get(who, PLACE + 1):
            continue
        best[who] = r["rank"]
        out.append(dict(fide_id=r.get("fide_id") or "", name=r["name"], fed=(r.get("fed") or "")[:3], sex="F" if is_woman(r) else "M",
                        byear=birth[0].year, bdate=birth[0].isoformat() if birth[1] else "", month=month, rating=r["rating"], rank=r["rank"]))
    return out


def ranked(rows: list[dict]) -> list[dict]:
    """The best PLACE active players of a list, with their place."""
    seen, L = set(), []
    for r in sorted((r for r in rows if r["rating"] and "i" not in (r.get("flag") or "").lower()), key=lambda r: -r["rating"]):
        if r.get("fide_id"):
            if r["fide_id"] in seen:
                continue
            seen.add(r["fide_id"])
        L.append(r)
    out, place, last = [], 0, None
    for i, r in enumerate(L):
        if r["rating"] != last:
            place, last = i + 1, r["rating"]
        if place > PLACE:
            break
        out.append(dict(r, rank=place))
    return out


def add(data_dir: Path, month: str, rows: list[dict], log=print) -> None:
    """One new list."""
    have = load(data_dir)
    if not have or any(r["month"] == month for r in have):
        return
    bdays = Birthdays(data_dir / "birthdays.csv")
    best: dict = {}
    for r in have:
        who = (norm_name(r["name"]), r["byear"])
        best[who] = min(best.get(who, PLACE + 1), r["rank"])
    new = pick(month, ranked(rows), best, bdays)
    _save(data_dir, have + new)
    log(f"young adults: {len(new)} new best places in {month}")


def rebuild(data_dir: Path, log=print) -> None:
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from . import archive
    from .world import PARTIAL, load as counted
    official = set(counted(data_dir))
    bdays = Birthdays(data_dir / "birthdays.csv")
    lists: dict[str, list[dict]] = {}
    by_id: dict = {}
    by_name = defaultdict(set)
    sexes = defaultdict(Counter)                          # single lists have the wrong sex now and then
    cols = ["list_date", "fide_id", "name", "fed", "sex", "title", "w_title", "rating", "birth_year", "birth_date", "flag", "rating_type"]
    this = dt.date.today().year
    for year in range(1971, this + 1):
        for part in [f"{year}"] if year < this else [f"{year}-{m:02d}" for m in range(1, 13)]:
            p = archive._download(f"fide-{part}.bin")
            if not p:
                continue
            t = pq.read_table(p, columns=cols)
            p.unlink()
            t = t.filter(pc.and_(pc.equal(t["rating_type"], "standard"), pc.greater_equal(pc.cast(t["rating"], pa.int32()), 2200)))
            got = defaultdict(list)
            for r in t.to_pylist():
                if not r["name"]:
                    continue
                r["name"] = re.sub(r"\s*\([^)]*\)", "", r["name"])      # "Polgar, Judit (GM)"
                r["title"] = r.pop("w_title") or r["title"] or ""
                r["byear"], r["bdate"] = r.pop("birth_year"), str(r.pop("birth_date") or "")
                r["rating"] = int(r["rating"])
                got[r["list_date"]].append(r)
                nm = norm_name(r["name"])
                if r["byear"] or r["bdate"]:
                    b = (int(r["byear"] or r["bdate"][:4]), r["bdate"])
                    if r["fide_id"] and (r["fide_id"] not in by_id or b[1]):
                        by_id[r["fide_id"]] = b
                    by_name[nm].add(b)
                sexes[nm][is_woman(r) if is_woman(r) or (r["sex"] or "").upper().startswith("M") else None] += 1
            for m, rows in got.items():
                if m in official and m not in PARTIAL:
                    lists[m] = ranked(rows)
        log(f"young adults: {year} read")
    for (nm, y), d in bdays.by_name.items():
        by_name[nm].add((y, d.isoformat()))
    best, out, unknown = {}, [], {}
    for m in sorted(lists):
        rows = []
        for r in lists[m]:
            nm = norm_name(r["name"])
            if not r["byear"] and not r["bdate"]:
                b = by_id.get(r["fide_id"]) if r["fide_id"] else None
                fix = BORN.get((r["name"].lower(), r["fed"])) if m < "1990" else None
                if fix:
                    b = (int(fix[:4]), fix)
                if not b:
                    c = by_name.get(nm) or set()
                    if len({x[0] for x in c}) == 1:
                        b = max(c, key=lambda x: x[1] or "")
                if not b:
                    if r["rank"] <= 100:
                        unknown.setdefault(r["name"], (m, r["rank"], r["fed"]))
                    continue
                r = dict(r, byear=b[0], bdate=b[1])
            r = dict(r, sex="F" if sexes[nm][True] > sexes[nm][False] else "M", flag="", title="")
            rows.append(r)
        out += pick(m, rows, best, bdays)
    _save(data_dir, out)
    log(f"young adults: {len(out)} rows, {len(best)} players, {len(lists)} lists; without a birth year in the top 100: {len(unknown)}")
    for n, u in sorted(unknown.items(), key=lambda x: x[1]):
        log("   ", n, *u)
