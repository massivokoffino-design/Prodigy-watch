"""Compute the monthly tables from the stored lists."""
from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

from . import fide
from .rank import Birthdays, Point, age_at, prodigy_ranks

OPEN_SIZE, GIRLS_SIZE = 100, 50
JUNIOR_AGE = 18.0
INCLUDE_INACTIVE = False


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
        loaded = {d: fide.load_list(fide.list_path(data_dir, d.year, d.month)) for d in self.months}
        # exact birthdays found in any list (OlimpBase has many) apply to every list
        exact = {r["fide_id"]: dt.date.fromisoformat(r["bdate"])
                 for rows in loaded.values() for r in rows if r["bdate"]}
        # (list_date, player_key, age, rating, sex)
        self.history: list[tuple[dt.date, str, float, int, str]] = []
        self.meta: dict[str, dict] = {}
        for d in self.months:
            rows = loaded[d]
            for r in rows:
                birth, known = self.bdays.get(r["fide_id"], r["name"], r["byear"])
                if not known and r["fide_id"] in exact and exact[r["fide_id"]].year == r["byear"]:
                    birth, known = exact[r["fide_id"]], True
                r["age"] = age_at(birth, d)
                r["bday_known"] = known
                if r["age"] < JUNIOR_AGE:
                    self.history.append((d, str(r["fide_id"]), r["age"], r["rating"], r["sex"]))
                    self.meta[str(r["fide_id"])] = {
                        "id": r["fide_id"], "name": display_name(r["name"]), "fed": r["fed"],
                        "sex": r["sex"], "title": r["title"], "bk": r["bday_known"]}
            self.lists[d] = rows
        self._load_extra()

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
                    self.meta.setdefault(key, {
                        "id": int(r["fide_id"]) if r["fide_id"].strip().isdigit() else None,
                        "name": display_name(r["name"]), "fed": r.get("fed", ""),
                        "sex": sex, "title": r.get("title", ""), "bk": True})

    def nearest(self, target: dt.date) -> dt.date | None:
        c = [d for d in self.months if d <= target]
        return c[-1] if c else None

    def eligible(self, d: dt.date) -> list[dict]:
        return [r for r in self.lists[d]
                if r["age"] < JUNIOR_AGE and r["rating"] >= fide.MIN_RATING
                and (INCLUDE_INACTIVE or "i" not in r["flag"].lower())]

    def ranks(self, d: dt.date, girls: bool) -> dict[str, int]:
        pts = [Point(k, a, rt) for (ld, k, a, rt, sx) in self.history
               if ld <= d and (not girls or sx == "F")]
        qs = [(str(r["fide_id"]), r["age"], r["rating"]) for r in self.eligible(d)
              if not girls or r["sex"] == "F"]
        return prodigy_ranks(pts, qs)


def record_line(db: Database, d: dt.date, girls: bool) -> list:
    """Progression of the all-time best rating by age: [[age, rating, name], ...]."""
    pts = sorted((a, rt, k) for (ld, k, a, rt, sx) in db.history
                 if ld <= d and (not girls or sx == "F"))
    out, best = [], 0
    for a, rt, k in pts:
        if rt > best:
            best = rt
            out.append([round(a, 2), rt, db.meta.get(k, {}).get("name", "")])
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
    out["compared_to"] = {"month": prev_m.isoformat() if prev_m else None,
                          "year": prev_y.isoformat() if prev_y else None}
    return out


def build_all(data_dir: Path, site_dir: Path, only_latest=False, log=print) -> list[dt.date]:
    db = Database(data_dir)
    if not db.months:
        raise SystemExit("No lists stored yet - run `python run.py sync` first.")
    out_dir = site_dir / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = db.months[-1:] if only_latest else [m for m in db.months if m.year >= 2015]
    for d in targets:
        res = build_month(db, d)
        (out_dir / f"{d:%Y-%m}.json").write_text(json.dumps(res, ensure_ascii=False))
        log(f"{d:%Y-%m}: {len(res['open'])} open, {len(res['girls'])} girls")
    index = sorted(p.stem for p in out_dir.glob("????-??.json"))
    (out_dir / "index.json").write_text(json.dumps(index))
    export_players(db, out_dir, index)
    return targets


# Players offered in the compare tool: everyone who has appeared in a published
# table, plus anyone who reached these ratings as a junior (covers pre-2015 stars).
NOTABLE_OPEN, NOTABLE_GIRLS = 2450, 2250


def export_players(db: Database, out_dir: Path, months: list[str]) -> None:
    keys = set()
    for m in months:
        res = json.loads((out_dir / f"{m}.json").read_text())
        keys |= {str(r["fide_id"]) for r in res["open"] + res["girls"]}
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
