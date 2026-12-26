"""Compute the monthly tables from the stored lists."""
from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

from . import fide
from .rank import Birthdays, Point, age_at, norm_name, prodigy_ranks

OPEN_SIZE, GIRLS_SIZE = 100, 50
JUNIOR_AGE = 18.0
INCLUDE_INACTIVE = False
MIN_AGE = 6.0
HOLD_DAYS = 400            # a rating counts for at most this long without a new list
MAX_DAYS = round(18 * 365.25)
MAX_RATING_GRID = 3000
MODERN_FROM = dt.date(2001, 1, 1)
MARGIN = 150
# Ranking method. "at_age": compare with the rating others held at exactly
# the same age (records can go down). "best_by": compare with the best rating
# others had reached at or before that age (chess.com's Prodigy Watch).
RULE = "at_age"
PRE2001_MIN_PEAK = 0          # keep pre-2001 players only if they reached this
USE_HEURISTIC = True
# switches used by tools/simulate.py (defaults = the published site)
USE_EXACT_FROM_LISTS = True   # exact birthdays printed in old lists (OlimpBase, FIDE 2002-05)
USE_BYEAR_FIX = True          # FIDE's later birth-year corrections
USE_EXCLUDE = True            # data/exclude.csv
WIKI_MIN_RATING = 2600
KEEP_FEDS = False             # remember each list entry's federation (pipeline/countries.py)
EARLY_AGE2, EARLY_RATING2 = 0, 9999
DECLINE_AGE, DECLINE_RATING = 12.0, 2200
DECLINE_BEFORE = dt.date(2012, 8, 1)
EARLY_AGE, EARLY_RATING = 9.5, 2100


def display_name(name: str) -> str:
    if "," in name:
        last, first = name.split(",", 1)
        return f"{first.strip()} {last.strip()}".strip()
    return name.strip()


def months_back(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return dt.date(y, m + 1, 1)


class Database:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.bdays = Birthdays(data_dir / "birthdays.csv")
        self.months = fide.stored_months(data_dir)
        self.lists: dict[dt.date, list[dict]] = {}
        # FIDE corrects wrong birth years over time; data/byear_fix.csv holds the
        # current year for players whose older lists show a different one
        fix_path = data_dir / "byear_fix.csv"
        byear_fix = {}
        if fix_path.exists() and USE_BYEAR_FIX:
            with open(fix_path, encoding="utf-8") as f:
                byear_fix = {int(r["fide_id"]): int(r["byear"]) for r in csv.DictReader(f)}
        loaded = {d: fide.load_list(fide.list_path(data_dir, d.year, d.month)) for d in self.months}
        # Lists before 2001 (OlimpBase) use FIDE's old id numbers, which today can
        # belong to someone else. They are kept apart: their own exact birthdays,
        # name-only birthday lookups, no FIDE birth-year fixes, and keys "o<id>".
        # Players are joined across the two eras by name and birth year.
        modern_ident: dict[int, tuple[set, set]] = {}
        for d0, rows0 in loaded.items():
            if d0 >= MODERN_FROM:
                for r in rows0:
                    names, years = modern_ident.setdefault(r["fide_id"], (set(), set()))
                    names.add(norm_name(r["name"]))
                    if r["byear"]:
                        years.add(r["byear"])

        def same_person(r) -> bool:
            """Does an old-list id still belong to this player in 2001+ lists?"""
            got = modern_ident.get(r["fide_id"])
            return bool(got) and (norm_name(r["name"]) in got[0] or r["byear"] in got[1])

        # Wikidata birthdays are used for players who reached WIKI_MIN_RATING:
        # the strongest players' birthdays are well researched (also by
        # chess.com), while lower-rated juniors keep the 1 January rule.
        peak: dict[int, int] = {}
        for rows0 in loaded.values():
            for r in rows0:
                peak[r["fide_id"]] = max(peak.get(r["fide_id"], 0), r["rating"])

        exact = {False: {}, True: {}}
        for d0, rows0 in loaded.items():
            modern0 = d0 >= MODERN_FROM
            for r in rows0:
                y = int(r["bdate"][:4]) if r["bdate"] else 0
                if y and (not modern0 or byear_fix.get(r["fide_id"], y) == y):
                    exact[modern0][r["fide_id"]] = dt.date.fromisoformat(r["bdate"])
        # (list_date, player_key, age, rating, sex)
        self.history: list[tuple[dt.date, str, float, int, str]] = []
        self.meta: dict[str, dict] = {}
        self.ident: dict[str, tuple] = {}
        self._rank_cache: dict = {}
        self.curated: set[str] = set()
        self.feds: dict[tuple, tuple] = {}      # (list, key) -> (federation, inactive)
        # data/exclude_rows.csv: single wrong entries that FIDE has since removed
        # (fide_id,list,reason). The player's other ratings are kept.
        wrong = set()
        rows_path = data_dir / "exclude_rows.csv"
        if rows_path.exists() and fide.KIND == "standard":
            with open(rows_path, encoding="utf-8") as f:
                wrong = {(int(r["fide_id"]), r["list"]) for r in csv.DictReader(f)}
        for d in self.months:
            rows = []
            modern = d >= MODERN_FROM
            for r in loaded[d]:
                if (r["fide_id"], f"{d:%Y-%m}") in wrong:
                    continue
                if modern and r["fide_id"] in byear_fix and r["byear"] != byear_fix[r["fide_id"]]:
                    r["byear"], r["bdate"] = byear_fix[r["fide_id"]], ""
                if not r["byear"]:
                    continue        # birth year unknown (e.g. Jan 2001 list)
                shared = modern or same_person(r)
                key = str(r["fide_id"]) if shared else f"o{r['fide_id']}"
                birth, known = self.bdays.get(r["fide_id"] if shared else None, r["name"], r["byear"],
                                              use_wiki=peak.get(r["fide_id"], 0) >= WIKI_MIN_RATING)
                if known and self.bdays.is_manual(r["fide_id"] if shared else None, r["name"], r["byear"]):
                    self.curated.add(key)
                ex = exact[modern].get(r["fide_id"]) or (exact[True].get(r["fide_id"]) if shared else None)
                if not known and ex and ex.year == r["byear"] and USE_EXACT_FROM_LISTS:
                    birth, known = ex, True
                r["age"] = age_at(birth, d)
                r["bday_known"] = known
                rows.append(r)
                if r["age"] < JUNIOR_AGE:
                    self.history.append((d, key, r["age"], r["rating"], r["sex"]))
                    self.ident[key] = (norm_name(r["name"]), r["byear"], d)
                    if KEEP_FEDS:
                        self.feds[(d, key)] = (r["fed"], "i" in r["flag"].lower())
                    self.meta[key] = {
                        "id": r["fide_id"], "name": display_name(r["name"]), "fed": r["fed"],
                        "sex": r["sex"], "title": r["title"], "bk": r["bday_known"]}
            self.lists[d] = rows
        self._load_extra()
        self._merge_identities()
        self._settle_sex()
        self._drop_implausible()

    def _load_extra(self):
        """data/history_extra.csv: older records (e.g. pre-2001 lists).
        columns: fide_id,name,sex,birthdate,list_date,rating"""
        p = self.data_dir / "history_extra.csv"
        if not p.exists():
            return
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if not (r.get("birthdate") and r.get("list_date") and r.get("rating")):
                    continue
                birth = dt.date.fromisoformat(r["birthdate"])
                on = dt.date.fromisoformat(r["list_date"])
                age = age_at(birth, on)
                if age < JUNIOR_AGE:
                    key = r["fide_id"].strip() or "x:" + r["name"].strip()
                    sex = "F" if r.get("sex", "").upper().startswith("F") else "M"
                    self.history.append((on, key, age, int(r["rating"]), sex))
                    prev = self.ident.get(key)
                    if not prev or prev[2] < on:
                        self.ident[key] = (norm_name(r["name"]), birth.year, on)
                    self.meta.setdefault(key, {
                        "id": int(r["fide_id"]) if r["fide_id"].strip().isdigit() else None,
                        "name": display_name(r["name"]), "fed": r.get("fed", ""),
                        "sex": sex, "title": r.get("title", ""), "bk": True})

    def _merge_identities(self):
        """One player can carry several keys: FIDE renumbered its ids around
        2000 and lists before 1990 have no ids at all. Keys with the same name
        and birth year are merged into the key seen on the most recent list."""
        groups: dict[tuple, list[str]] = {}
        for k, (nm, by, last) in self.ident.items():
            groups.setdefault((nm, by), []).append(k)
        canon = {}
        for keys in groups.values():
            if len(keys) > 1:
                main = max(keys, key=lambda k: self.ident[k][2])
                for k in keys:
                    canon[k] = main
        if not canon:
            return
        self.history = [(ld, canon.get(k, k), a, rt, sx) for (ld, k, a, rt, sx) in self.history]
        self.feds = {(ld, canon.get(k, k)): v for (ld, k), v in self.feds.items()}
        self.curated |= {canon[k] for k in self.curated if k in canon}
        for k, main in canon.items():
            if k != main:
                self.meta.pop(k, None)
        self.merged = len(canon)

    def _settle_sex(self):
        """Some lists leave out the mark for women, or put it on a man, mostly
        in a player's first years. FIDE has corrected these later, so the
        newest list a junior was on decides for all of them."""
        self.history = [(ld, k, a, rt, self.meta[k]["sex"] if k in self.meta else sx)
                        for (ld, k, a, rt, sx) in self.history]
        for d, rows in self.lists.items():
            if d >= MODERN_FROM:
                for r in rows:
                    m = self.meta.get(str(r["fide_id"])) if r["age"] < JUNIOR_AGE else None
                    if m:
                        r["sex"] = m["sex"]

    def _drop_implausible(self):
        """Source data has wrong birth years (adults shown as 6-year-olds, a
        father linked to his son's birthday). Such players would create fake
        age records, so they are removed, in this order:
          1. anyone ever listed younger than MIN_AGE;
          2. suspicious early prodigies (see _suspicious_prodigies);
          3. pre-2001 players rated more than MARGIN above the best modern
             (2001+) rating at the same age."""
        bad = {k for (_, k, a, _, _) in self.history if a < MIN_AGE}
        # data/exclude.csv: players checked by hand and found to have a wrong
        # birth year in FIDE's data (fide_id,name,reason)
        ex = self.data_dir / "exclude.csv"
        if ex.exists() and USE_EXCLUDE:
            with open(ex, encoding="utf-8") as f:
                bad |= {r["fide_id"].strip() for r in csv.DictReader(f) if r.get("fide_id")}
        if USE_HEURISTIC:
            bad |= self._suspicious_prodigies(bad)
        modern = sorted((a, rt) for (ld, k, a, rt, _) in self.history
                        if ld >= MODERN_FROM and k not in bad)
        ages, best, m = [], [], 0
        for a, rt in modern:
            m = max(m, rt)
            ages.append(a)
            best.append(m)
        import bisect

        def ceiling(a):
            i = bisect.bisect_right(ages, a + 0.5) - 1
            return (best[i] if i >= 0 else 1800) + MARGIN

        for (ld, k, a, rt, _) in self.history:
            if ld < MODERN_FROM and rt > ceiling(a) and k not in self.curated:
                bad.add(k)
        if PRE2001_MIN_PEAK:
            peak: dict[str, int] = {}
            for (_, k, _, rt, _) in self.history:
                peak[k] = max(peak.get(k, 0), rt)
            self.history = [h for h in self.history
                            if h[0] >= MODERN_FROM or peak.get(h[1], 0) >= PRE2001_MIN_PEAK]
        self.dropped = sorted(bad)
        self.history = [h for h in self.history if h[1] not in bad]
        for d, rows in self.lists.items():
            self.lists[d] = [r for r in rows if str(r["fide_id"]) not in bad]

    def _suspicious_prodigies(self, skip=frozenset()) -> set[str]:
        """Players who look like strong early prodigies only because of a wrong
        birth year. Checked for anyone rated EARLY_RATING+ before EARLY_AGE
        whose birthday is not in data/birthdays.csv:
          A. followed for 3+ more years without gaining 100 points - usually an
             inactive adult whose rating never moves (real prodigies rise fast);
          B. seen on at most 3 lists and gone for over a year - a one-off entry
             that FIDE soon corrected."""
        newest = max(self.months)
        pts: dict[str, list] = {}
        for (ld, k, a, rt, _) in self.history:
            if k not in skip:
                pts.setdefault(k, []).append((a, rt, ld))
        out = set()
        for k, p in pts.items():
            if k in self.curated:
                continue
            p.sort()
            # C. on a 2001-mid 2012 list (FIDE's quarterly TXT era, where most birth-year
            #    errors sit) rated DECLINE_RATING+ before DECLINE_AGE, never higher
            #    afterwards and falling for 3+ years while still playing: an adult with a
            #    wrong birth year (a child who stops playing keeps a frozen rating instead)
            strong = [(a, rt) for a, rt, ld in p
                      if a < DECLINE_AGE and rt >= DECLINE_RATING and MODERN_FROM <= ld < DECLINE_BEFORE]
            if strong:
                a1, r1 = max(strong, key=lambda x: x[1])
                after = [(a, rt) for a, rt, _ in p if a > a1]
                if (len(after) >= 4 and after[-1][0] >= a1 + 3 and max(r for _, r in after) <= r1
                        and min(r for _, r in after) <= r1 - 80):
                    out.add(k)
                    continue
            early = [(a, rt) for a, rt, _ in p
                     if (a < EARLY_AGE and rt >= EARLY_RATING) or (a < EARLY_AGE2 and rt >= EARLY_RATING2)]
            if not early:
                continue
            a0, r0 = max(early, key=lambda x: x[1])
            later = [rt for a, rt, _ in p if a >= a0 + 3]
            if later and max(later) < r0 + 100:
                out.add(k)
            elif len(p) <= 3 and (newest - p[-1][2]).days > 365:
                out.add(k)
        return out

    def nearest(self, target: dt.date) -> dt.date | None:
        c = [d for d in self.months if d <= target]
        return c[-1] if c else None

    def eligible(self, d: dt.date) -> list[dict]:
        return [r for r in self.lists[d]
                if r["age"] < JUNIOR_AGE and r["rating"] >= fide.MIN_RATING
                and (INCLUDE_INACTIVE or "i" not in r["flag"].lower())]

    # ---- "rating at an age" -------------------------------------------------
    # A player's rating at age A is the rating on the latest list on which they
    # were A or younger, as long as that list is less than HOLD_DAYS older (a
    # longer gap means they were not on the lists, e.g. below 1800). Ranks,
    # the record line and the players-above lists all use this, so a record
    # can go down when its holder's rating drops.

    def _intervals(self):
        """One row per history point: when (in days of age) the rating starts
        and when the player's next list takes over."""
        import numpy as np
        if hasattr(self, "_iv"):
            return self._iv
        pts = sorted(((k, a, ld, rt, sx) for (ld, k, a, rt, sx) in self.history))
        n = len(pts)
        keys = sorted({p[0] for p in pts})
        kidx = {k: i for i, k in enumerate(keys)}
        key = np.empty(n, np.int32); start = np.empty(n, np.int32); rating = np.empty(n, np.int16)
        ld = np.empty(n, np.int32); fem = np.empty(n, bool)
        nxt_start = np.full(n, 10**6, np.int32); nxt_ld = np.full(n, 10**9, np.int32)
        for i, (k, a, d, rt, sx) in enumerate(pts):
            key[i], start[i], rating[i] = kidx[k], round(a * 365.25), rt
            ld[i], fem[i] = d.toordinal(), sx == "F"
            if i and pts[i - 1][0] == k:
                nxt_start[i - 1], nxt_ld[i - 1] = start[i], ld[i]
        self._iv = dict(key=key, start=start, rating=rating, ld=ld, fem=fem,
                        nxt_start=nxt_start, nxt_ld=nxt_ld, keys=keys,
                        dates=[p[2] for p in pts])
        return self._iv

    def _active(self, d: dt.date, girls: bool):
        """Rows usable on date d (and girls only), with each rating's end age."""
        import numpy as np
        iv = self._intervals()
        o = d.toordinal()
        sel = iv["ld"] <= o
        if girls:
            sel &= iv["fem"]
        idx = np.nonzero(sel)[0]
        start = iv["start"][idx]
        end = np.where(iv["nxt_ld"][idx] <= o,
                       np.minimum(iv["nxt_start"][idx], start + HOLD_DAYS), start + HOLD_DAYS)
        # never beyond the age the player has actually reached on date d
        # (+1: the rating counts on its own day)
        end = np.minimum(end, start + (o - iv["ld"][idx]) + 1)
        return idx, start, end, iv["rating"][idx].astype(np.int32)

    def _grid(self, d: dt.date, girls: bool):
        """G[a, j] = number of players rated >= MIN + j at age a (in days)."""
        import numpy as np
        if getattr(self, "_grid_key", None) == (d, girls):
            return self._grid_val
        idx, start, end, rating = self._active(d, girls)
        A, R = MAX_DAYS + 2, MAX_RATING_GRID - fide.MIN_RATING + 2
        r = np.clip(rating - fide.MIN_RATING, 0, R - 1)
        def hist(day):
            day = np.clip(day, 0, A - 1)
            return np.bincount(day * R + r, minlength=A * R).reshape(A, R)
        G = hist(start) - hist(end)
        G = np.cumsum(G, axis=0)                     # active at age a
        G = np.cumsum(G[:, ::-1], axis=1)[:, ::-1]   # rating >= j
        self._grid_key, self._grid_val = (d, girls), G
        return G

    def ranks(self, d: dt.date, girls: bool) -> dict[str, int]:
        key = (d, girls)
        if key not in self._rank_cache and RULE == "best_by":
            if not hasattr(self, "_peaks"):
                self._peaks = personal_bests(self.history)
            pts = [Point(k, a, rt) for (a, rt, k, ld, sx) in self._peaks
                   if ld <= d and (not girls or sx == "F")]
            qs = [(str(r["fide_id"]), r["age"], r["rating"]) for r in self.eligible(d)
                  if not girls or r["sex"] == "F"]
            self._rank_cache[key] = prodigy_ranks(pts, qs, presorted=True)
        if key not in self._rank_cache:
            G = self._grid(d, girls)
            out = {}
            for r in self.eligible(d):
                if girls and r["sex"] != "F":
                    continue
                a = min(round(r["age"] * 365.25), MAX_DAYS)
                j = r["rating"] + 1 - fide.MIN_RATING
                out[str(r["fide_id"])] = 1 + (int(G[a, j]) if 0 <= j < G.shape[1] else 0)
            self._rank_cache[key] = out
        return self._rank_cache[key]


def personal_bests(history) -> list[tuple]:
    """Only points where a player beats their own earlier best matter for
    'best rating by age A', and a player's points come in date order, so this
    reduction is valid for every date cutoff. Returned sorted by age."""
    by_player: dict[str, list] = {}
    for (ld, k, a, rt, sx) in history:
        by_player.setdefault(k, []).append((a, rt, k, ld, sx))
    out = []
    for pts in by_player.values():
        pts.sort()
        best = -1
        for p in pts:
            if p[1] > best:
                best = p[1]
                out.append(p)
    out.sort()
    return out


def players_above(db: Database, d: dt.date, girls: bool, table: list[dict],
                  exact_age: dict[str, float] | None = None) -> dict:
    """For each listed player ranked below 1: the other players who held a
    higher rating at the same age, with that rating and the list it was on.
    Returns {fide_id: [[name, fed, rating, age, "YYYY-MM"], ...]}."""
    import numpy as np
    if RULE == "best_by":
        return _players_above_best(db, d, girls, table, exact_age)
    iv = db._intervals()
    idx, start, end, rating = db._active(d, girls)
    order = np.argsort(rating, kind="stable")
    idx, start, end, rating = idx[order], start[order], end[order], rating[order]
    out = {}
    for r in table:
        if r["rank"] <= 1:
            continue
        me = str(r["fide_id"])
        a = round((exact_age or {}).get(me, r["age"]) * 365.25)
        lo = np.searchsorted(rating, r["rating"], side="right")
        s, e = start[lo:], end[lo:]
        hit = np.nonzero((s <= a) & (e > a))[0] + lo
        rows = {}
        for i in hit:
            k = iv["keys"][iv["key"][idx[i]]]
            if k == me:
                continue
            m = db.meta.get(k, {})
            row = [m.get("name", "?"), m.get("fed", ""), int(rating[i]),
                   round(float(start[i]) / 365.25, 2), f"{iv['dates'][idx[i]]:%Y-%m}"]
            if k not in rows or row[2] > rows[k][2]:
                rows[k] = row
        out[me] = sorted(rows.values(), key=lambda x: -x[2])
    return out


def _players_above_best(db, d, girls, table, exact_age):
    """best_by method: others whose best rating by the same age is higher."""
    import numpy as np
    if not hasattr(db, "_peak_arr"):
        if not hasattr(db, "_peaks"):
            db._peaks = personal_bests(db.history)
        P = db._peaks
        keys = sorted({p[2] for p in P})
        kidx = {k: i for i, k in enumerate(keys)}
        db._peak_arr = (np.array([p[0] for p in P]), np.array([p[1] for p in P]),
                        np.array([kidx[p[2]] for p in P]), np.array([p[3].toordinal() for p in P]),
                        np.array([p[4] == "F" for p in P]), keys, [p[3] for p in P])
    age_a, rt_a, key_a, ld_a, fem_a, keys, lds = db._peak_arr
    keep = ld_a <= d.toordinal()
    if girls:
        keep &= fem_a
    sel = np.nonzero(keep)[0]
    ages, rts, ks = age_a[sel], rt_a[sel], key_a[sel]
    out = {}
    for r in table:
        if r["rank"] <= 1:
            continue
        me = str(r["fide_id"])
        age = (exact_age or {}).get(me, r["age"])
        n = np.searchsorted(ages, age + 1e-9, side="right")
        hit = np.nonzero(rts[:n] > r["rating"])[0]
        best: dict[int, int] = {}
        for i in hit:
            k = ks[i]
            if k not in best or rts[i] > rts[best[k]]:
                best[k] = i
        rows = []
        for k, i in best.items():
            key = keys[k]
            if key == me:
                continue
            m = db.meta.get(key, {})
            rows.append([m.get("name", "?"), m.get("fed", ""), int(rts[i]),
                         round(float(ages[i]), 2), f"{lds[sel[i]]:%Y-%m}"])
        out[me] = sorted(rows, key=lambda x: -x[2])
    return out


def _record_line_best(db, d, girls):
    if not hasattr(db, "_peaks"):
        db._peaks = personal_bests(db.history)
    out, best = [], 0
    for (a, rt, k, ld, sx) in db._peaks:
        if ld <= d and (not girls or sx == "F") and a >= MIN_AGE and rt > best:
            best = rt
            out.append([round(a, 2), rt, db.meta.get(k, {}).get("name", "")])
    return out


def record_line(db: Database, d: dt.date, girls: bool) -> list:
    """The highest rating held at each age (it can go down), as change points:
    [[age, rating, holder], ...]."""
    import numpy as np
    if RULE == "best_by":
        return _record_line_best(db, d, girls)
    G = db._grid(d, girls)
    best = (G > 0).sum(axis=1) - 1 + fide.MIN_RATING       # per day of age
    best[(G[:, 0] == 0)] = 0
    iv = db._intervals()
    idx, start, end, rating = db._active(d, girls)
    out, prev = [], None
    first = int(MIN_AGE * 365.25)
    for day in range(first, MAX_DAYS + 1):
        b = int(best[day])
        if b <= 0:
            continue
        if prev is None or b != prev[1]:
            cand = np.nonzero((rating == b) & (start <= day) & (end > day))[0]
            holder = ""
            if len(cand):
                k = iv["keys"][iv["key"][idx[cand[0]]]]
                holder = db.meta.get(k, {}).get("name", "")
            prev = [round(day / 365.25, 2), b, holder]
            out.append(prev)
    return out


def change(now: int, before: dict[str, int] | None, key: str):
    if before is None:
        return None            # no comparison list available
    if key not in before:
        return "new"
    return before[key] - now   # positive = moved up


def build_month(db: Database, d: dt.date) -> dict:
    prev_m, prev_y = db.nearest(months_back(d, 1)), db.nearest(months_back(d, 12))
    out = {"date": d.isoformat(), "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    rows = {str(r["fide_id"]): r for r in db.eligible(d)}
    above = {}
    for label, girls, size in (("open", False, OPEN_SIZE), ("girls", True, GIRLS_SIZE)):
        now = db.ranks(d, girls)
        bm = db.ranks(prev_m, girls) if prev_m and prev_m != d else None
        by = db.ranks(prev_y, girls) if prev_y and prev_y != d else None
        table = []
        for key, rk in sorted(now.items(), key=lambda kv: (kv[1], rows[kv[0]]["age"])):
            if rk > size:
                continue
            r = rows[key]
            table.append({
                "fide_id": r["fide_id"], "name": display_name(r["name"]),
                "title": r["title"], "fed": r["fed"], "rating": r["rating"],
                "age": round(r["age"], 2), "bday_known": r["bday_known"],
                "rank": rk, "d_month": change(rk, bm, key), "d_year": change(rk, by, key),
            })
        out[label] = table
        out[label + "_record"] = record_line(db, d, girls)
        above[label] = players_above(db, d, girls, table,
                                     {k: v["age"] for k, v in rows.items()})
    out["_above"] = above
    out["compared_to"] = {"month": prev_m.isoformat() if prev_m else None,
                          "year": prev_y.isoformat() if prev_y else None}
    return out


METHODS = {
    # the default site: same-age rating, our own data cleaning
    "same-age": dict(RULE="at_age", PRE2001_MIN_PEAK=0, USE_HEURISTIC=True, MIN_AGE=6.0,
                     MARGIN=150, USE_EXCLUDE=True, WIKI_MIN_RATING=2600),
    # reconstructed chess.com recipe (see tools/simulate*.py)
    "chesscom": dict(RULE="best_by", PRE2001_MIN_PEAK=2400, USE_HEURISTIC=True, MIN_AGE=6.0,
                     MARGIN=10**5, USE_EXCLUDE=True, WIKI_MIN_RATING=2600),
}


def use_method(name: str) -> None:
    for k, v in METHODS[name].items():
        globals()[k] = v


def build_all(data_dir: Path, site_dir: Path, only_latest=False, log=print,
              table_from: Path | None = None) -> list[dt.date]:
    """table_from: a data folder built with another method. Its tables (ranks,
    changes, players above, compare data) are reused, and only the record line
    for the chart is computed with the current method."""
    db = Database(data_dir)
    if not db.months:
        raise SystemExit("No lists stored yet - run `python run.py sync` first.")
    out_dir = site_dir / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = db.months[-1:] if only_latest else [m for m in db.months if m.year >= 2015]
    for d in targets:
        if table_from is not None:
            src = table_from / f"{d:%Y-%m}.json"
            if not src.exists():
                continue
            res = json.loads(src.read_text())
            # the page can show either line; the tables' own method gives the best by each age
            res["open_best"], res["girls_best"] = res["open_record"], res["girls_record"]
            res["open_record"] = record_line(db, d, False)
            res["girls_record"] = record_line(db, d, True)
            (out_dir / f"{d:%Y-%m}.json").write_text(json.dumps(res, ensure_ascii=False))
            log(f"{d:%Y-%m}: record lines")
            continue
        res = build_month(db, d)
        above = res.pop("_above")
        (out_dir / f"{d:%Y-%m}.json").write_text(json.dumps(res, ensure_ascii=False))
        (out_dir / "above").mkdir(exist_ok=True)
        (out_dir / "above" / f"{d:%Y-%m}.json").write_text(
            json.dumps(above, ensure_ascii=False, separators=(",", ":")))
        log(f"{d:%Y-%m}: {len(res['open'])} open, {len(res['girls'])} girls")
    if table_from is not None and table_from.resolve() != out_dir.resolve():
        import shutil
        shutil.copytree(table_from / "above", out_dir / "above", dirs_exist_ok=True)
        for name in ("players.json", "milestones.json", "player_ranks.json"):
            if (table_from / name).exists():
                shutil.copy(table_from / name, out_dir / name)
    index = sorted(p.stem for p in out_dir.glob("????-??.json"))
    (out_dir / "index.json").write_text(json.dumps(index))
    if table_from is None:
        ms_keys = export_milestones(db, out_dir)
        export_players(db, out_dir, index, extra=ms_keys)
        export_player_ranks(out_dir, index)
    return targets


# Players offered in the compare tool: everyone who has appeared in a published
# table, plus anyone who reached these ratings as a junior (covers pre-2015 stars).
NOTABLE_OPEN, NOTABLE_GIRLS = 2450, 2250


def export_players(db: Database, out_dir: Path, months: list[str], extra=frozenset()) -> None:
    keys = set()
    for m in months:
        res = json.loads((out_dir / f"{m}.json").read_text())
        keys |= {str(r["fide_id"]) for r in res["open"] + res["girls"]}
    keys |= set(extra)
    curves: dict[str, list] = {}
    for (ld, k, age, rating, sex) in db.history:
        curves.setdefault(k, []).append((age, rating, ld))
    for k, pts in curves.items():
        best = max(r for _, r, _ in pts)
        if best >= NOTABLE_OPEN or (db.meta[k]["sex"] == "F" and best >= NOTABLE_GIRLS):
            keys.add(k)
    players = []
    for k in sorted(keys & curves.keys()):
        pts = sorted(set(curves[k]))
        players.append({**db.meta[k], "key": k,
                        "pts": [[round(a, 2), r, f"{d:%Y-%m}"] for a, r, d in pts]})
    (out_dir / "players.json").write_text(json.dumps(players, ensure_ascii=False, separators=(",", ":")))


MILESTONES = list(range(2100, 2800, 100))
MILESTONE_TOP = 15


def export_milestones(db: Database, out_dir: Path) -> set:
    """Youngest players ever to reach each rating (before turning 18)."""
    first: dict[tuple, dict] = {}
    for (ld, k, a, rt, sx) in sorted(db.history, key=lambda h: h[2]):
        for t in MILESTONES:
            if rt < t:
                break
            for girls in ((False, True) if sx == "F" else (False,)):
                if (t, girls, k) not in first:
                    first[(t, girls, k)] = (a, rt, ld)
    out = {"thresholds": MILESTONES, "open": {}, "girls": {}}
    for t in MILESTONES:
        for girls in (False, True):
            rows = sorted((v[0], k, v) for (tt, g, k), v in first.items() if tt == t and g == girls)
            out["girls" if girls else "open"][str(t)] = [
                [db.meta.get(k, {}).get("name", "?"), db.meta.get(k, {}).get("fed", ""), round(a, 2),
                 rt, f"{ld:%Y-%m}", k]            # k: the player's key in players.json
                for a, k, (_, rt, ld) in rows[:MILESTONE_TOP]]
    (out_dir / "milestones.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return {r[5] for lab in ("open", "girls") for rows in out[lab].values() for r in rows}


def export_player_ranks(out_dir: Path, months: list[str]) -> None:
    """Prodigy rank month by month for everyone who appeared in a table."""
    out: dict[str, dict] = {}
    for m in months:
        res = json.loads((out_dir / f"{m}.json").read_text())
        for lab in ("open", "girls"):
            for r in res[lab]:
                out.setdefault(str(r["fide_id"]), {}).setdefault(lab, []).append([m, r["rank"], r["rating"]])
    (out_dir / "player_ranks.json").write_text(json.dumps(out, separators=(",", ":")))
