"""Quarterly rating histories of every young player (about 5 to 31 years old)
from the archive mirror (github.com/ianrastall/fide-db-archive).

Our stored FIDE lists keep only juniors rated 1800 or more (that is all the
rankings need). The forecast page also wants players who were weaker as juniors,
who started late, and how everyone did as young adults, so this collects one
list per quarter since 2001 into .cache/young.npz (not committed: it is rebuilt
from the mirror by the monthly job in about a minute).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from . import archive

MONTHS = (1, 4, 7, 10)
MIN_AGE, MAX_AGE = 5, 31        # by birth year
MIN_RATING = 1000


def path(root: Path) -> Path:
    return root / ".cache" / "young.npz"


def refresh(root: Path, log=print) -> int:
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    ids, ts, rts, bys = [], [], [], []
    info: dict[int, tuple] = {}
    this_year = dt.date.today().year
    for year in range(2001, this_year + 1):
        names = [f"fide-{year}.bin"] if year < this_year else [f"fide-{year}-{m:02d}.bin" for m in MONTHS]
        for name in names:
            p = archive._download(name)
            if p is None:
                continue
            t = pq.read_table(p, columns=["list_date", "fide_id", "rating", "birth_year", "rating_type",
                                          "name", "fed", "sex", "title"])
            p.unlink(missing_ok=True)
            by = pc.cast(t["birth_year"], "int32")
            month = pc.cast(pc.utf8_slice_codeunits(t["list_date"], 5, 7), "int32")
            age = pc.subtract(year, by)
            keep = pc.and_(pc.greater_equal(age, MIN_AGE), pc.less_equal(age, MAX_AGE))
            keep = pc.and_(keep, pc.is_in(month, value_set=pa.array(MONTHS, "int32")))
            keep = pc.and_(keep, pc.equal(t["rating_type"], "standard"))
            keep = pc.and_(keep, pc.greater_equal(pc.cast(t["rating"], "int32"), MIN_RATING))
            s = t.filter(pc.fill_null(keep, False))
            for fid, nm, fd, sx, ti in zip(s["fide_id"].to_pylist(), s["name"].to_pylist(), s["fed"].to_pylist(),
                                           s["sex"].to_pylist(), s["title"].to_pylist()):
                info[int(fid)] = (nm or "", fd or "", sx or "", ti or "")      # latest list wins
            m = np.asarray(pc.cast(pc.utf8_slice_codeunits(s["list_date"], 5, 7), "int32"))
            ids.append(np.asarray(pc.cast(s["fide_id"], "int64")).astype(np.int64))
            ts.append((year + (m - 1) / 12.0).astype(np.float32))
            rts.append(np.asarray(pc.cast(s["rating"], "int32")).astype(np.int16))
            bys.append(np.asarray(pc.cast(s["birth_year"], "int32")).astype(np.int16))
            log(f"  young players {name}: {s.num_rows}")
    out = path(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    id_, t_, r_, b_ = (np.concatenate(x) for x in (ids, ts, rts, bys))
    o = np.lexsort((t_, id_))
    np.savez_compressed(out, id=id_[o], t=t_[o], rating=r_[o], byear=b_[o])
    import gzip, json
    with gzip.open(out.with_name("young_names.json.gz"), "wt") as f:
        json.dump({str(k): v for k, v in info.items()}, f, separators=(",", ":"))
    return int(len(id_))


def up_to_date(root: Path, newest: dt.date) -> bool:
    """Is the newest quarterly list (up to the newest FIDE list) already stored?"""
    p = path(root)
    if not p.exists() or not p.with_name("young_names.json.gz").exists():
        return False
    q = max(m for m in MONTHS if m <= newest.month)
    return float(np.load(p)["t"].max()) >= newest.year + (q - 1) / 12.0 - 0.01


def load(root: Path):
    p = path(root)
    if not p.exists():
        return None
    import gzip, json
    z = np.load(p)
    out = {k: z[k] for k in ("id", "t", "rating", "byear")}
    n = p.with_name("young_names.json.gz")
    out["names"] = json.load(gzip.open(n, "rt")) if n.exists() else {}
    return out
