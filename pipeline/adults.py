"""Ratings from age 18 to 26 for players who were on our junior lists.

Our stored FIDE lists keep only players up to about 18 (see fide.py), which is all
the rankings need. The forecast page also wants to know how earlier juniors did
as young adults, so this collects their later ratings from the archive mirror
(github.com/ianrastall/fide-db-archive), one list per quarter, into
data/adult_ratings.csv.gz (fide_id, YYYY-MM, rating).
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
from pathlib import Path

from . import archive

FILE = "adult_ratings.csv.gz"
MONTHS = {1, 4, 7, 10}          # one list per quarter is plenty for a forecast
MIN_AGE, MAX_AGE = 17, 27       # by birth year, a little wider than 18-26


def path(data_dir: Path) -> Path:
    return data_dir / FILE


def load(data_dir: Path) -> dict[int, list[tuple[str, int]]]:
    out: dict[int, list[tuple[str, int]]] = {}
    p = path(data_dir)
    if not p.exists():
        return out
    with gzip.open(p, "rt", newline="") as f:
        for r in csv.reader(f):
            out.setdefault(int(r[0]), []).append((r[1], int(r[2])))
    return out


def refresh(data_dir: Path, junior_ids: set[int], log=print) -> int:
    """Rebuild the file from the mirror (one yearly file at a time)."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    rows = []
    this_year = dt.date.today().year
    ids = sorted(junior_ids)
    for year in range(2001, this_year + 1):
        names = [f"fide-{year}.bin"]
        if year == this_year:
            names = [f"fide-{year}-{m:02d}.bin" for m in sorted(MONTHS)]
        for name in names:
            p = archive._download(name)
            if p is None:
                continue
            t = pq.read_table(p, columns=["list_date", "fide_id", "rating", "birth_year", "rating_type"])
            p.unlink(missing_ok=True)
            age = pc.subtract(year, pc.cast(t["birth_year"], "int32"))
            month = pc.cast(pc.utf8_slice_codeunits(t["list_date"], 5, 7), "int32")
            keep = pc.and_(pc.and_(pc.greater_equal(age, MIN_AGE), pc.less_equal(age, MAX_AGE)),
                           pc.is_in(month, value_set=__import__("pyarrow").array(sorted(MONTHS), "int32")))
            keep = pc.and_(keep, pc.equal(t["rating_type"], "standard"))
            keep = pc.and_(keep, pc.is_in(pc.cast(t["fide_id"], "int64"),
                                          value_set=__import__("pyarrow").array(ids, "int64")))
            keep = pc.and_(keep, pc.greater(pc.cast(t["rating"], "int32"), 0))
            s = t.filter(pc.fill_null(keep, False))
            for fid, ld, rt in zip(s["fide_id"].to_pylist(), s["list_date"].to_pylist(), s["rating"].to_pylist()):
                rows.append((int(fid), str(ld)[:7], int(rt)))
            log(f"  adults {name}: {s.num_rows} ratings")
    rows = sorted(set(rows))
    with gzip.open(path(data_dir), "wt", newline="") as f:
        csv.writer(f).writerows(rows)
    return len(rows)
