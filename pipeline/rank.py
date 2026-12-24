"""Prodigy rank.

A player's prodigy rank is 1 + the number of OTHER players in history whose
best rating at or before the same age is strictly higher than the player's
current rating. Ties share a rank.

Implementation: sweep over age. Every historical rating is a point
(age, rating, player). Processing points in age order while keeping each
player's running maximum in a Fenwick tree over rating values lets us answer
"how many players had already reached > R by age A" in O(log n).
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

MAX_RATING = 3200
# Rank counts OTHER players only: own earlier, higher ratings never lower the rank
COUNT_OWN_PEAK = False


@dataclass
class Point:
    player: str          # unique key (fide id or "x:<name>")
    age: float
    rating: int


class Fenwick:
    def __init__(self, n: int):
        self.n, self.t = n, [0] * (n + 1)

    def add(self, i: int, v: int):
        i += 1
        while i <= self.n:
            self.t[i] += v
            i += i & -i

    def prefix(self, i: int) -> int:       # sum of [0, i]
        i += 1
        s = 0
        while i > 0:
            s += self.t[i]
            i -= i & -i
        return s


def prodigy_ranks(points: list[Point], queries: list[tuple[str, float, int]],
                  presorted: bool = False) -> dict[str, int]:
    """queries: (player, age, rating). Returns {player: rank}."""
    pts = points if presorted else sorted(points, key=lambda p: p.age)
    qs = sorted(queries, key=lambda q: q[1])
    bit, best, total = Fenwick(MAX_RATING + 1), {}, 0
    out, i = {}, 0
    for player, age, rating in qs:
        while i < len(pts) and pts[i].age <= age + 1e-9:
            p = pts[i]
            old = best.get(p.player)
            if old is None or p.rating > old:
                if old is not None:
                    bit.add(old, -1)
                else:
                    total += 1
                bit.add(min(p.rating, MAX_RATING), 1)
                best[p.player] = p.rating
            i += 1
        above = total - bit.prefix(min(rating, MAX_RATING))
        own = best.get(player)
        if own is not None and own > rating and not COUNT_OWN_PEAK:
            above -= 1            # don't count the player's own earlier peak
        out[player] = above + 1
    return out


# ---------------------------------------------------------------- birthdays

def norm_name(name: str) -> str:
    """'Oro, Faustino' and 'Faustino Oro' -> 'faustino oro' (sorted tokens)."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    toks = re.findall(r"[a-z]+", s)
    return " ".join(sorted(toks))


class Birthdays:
    """data/birthdays.csv: fide_id,name,birthdate(YYYY-MM-DD),source  (hand-kept)
    data/birthdays_wikidata.csv: fide_id,birthdate  (refreshed automatically)
    Hand-kept entries win."""

    def __init__(self, path: Path):
        self.by_id, self.by_name = {}, {}
        self.manual_ids: set[int] = set()
        self.rough: set = set()          # hand-kept, but only right to within a few days
        self.wiki: dict[int, dt.date] = {}
        wiki = path.with_name("birthdays_wikidata.csv")
        if wiki.exists():
            with open(wiki, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    try:
                        self.wiki[int(r["fide_id"])] = dt.date.fromisoformat(r["birthdate"])
                    except (ValueError, KeyError):
                        pass
        if path.exists():
            with open(path, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if not r.get("birthdate"):
                        continue
                    d = dt.date.fromisoformat(r["birthdate"].strip())
                    if r.get("fide_id", "").strip():
                        self.by_id[int(r["fide_id"])] = d
                        self.manual_ids.add(int(r["fide_id"]))
                    if r.get("name", "").strip():
                        self.by_name[(norm_name(r["name"]), d.year)] = d
                        if (r.get("source") or "").startswith("approx"):
                            self.rough.add((norm_name(r["name"]), d.year))

    def is_manual(self, fide_id, name, byear) -> bool:
        """True when the birthday comes from the hand-kept data/birthdays.csv."""
        if fide_id in self.manual_ids:
            return True
        d = self.by_name.get((norm_name(name), byear))
        return bool(d and d.year == byear)

    def get(self, fide_id, name, byear, use_wiki=True) -> tuple[dt.date, bool]:
        d = self.by_id.get(fide_id) or self.by_name.get((norm_name(name), byear))
        if not d and use_wiki:
            d = self.wiki.get(fide_id)
        elif d and use_wiki and (norm_name(name), byear) in self.rough:      # an exact date beats a rough one
            w = self.wiki.get(fide_id)
            d = w if w and abs((w - d).days) <= 5 else d
        if d and d.year == byear:
            return d, True
        # conservative default: 1 January of the birth year (oldest possible)
        return dt.date(byear, 1, 1), False


def age_at(birth: dt.date, on: dt.date) -> float:
    return (on - birth).days / 365.25
