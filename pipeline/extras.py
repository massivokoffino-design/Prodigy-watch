"""Two small extras kept from every full FIDE list.

data/girls_low[_rapid|_blitz]/YYYY-MM.csv.gz: girls under 18 rated 1600 to 1799.
    Used for the girls lists of single countries only (pipeline/countries.py):
    outside the largest countries, few girls are rated 1800.
data/reached[_rapid|_blitz].txt.gz: the FIDE ids of everyone ever rated 2100 or
    more at any age, so that all of them who were on a list as juniors can be
    looked up (pipeline/allplayers.py).
"""
import datetime as dt
import gzip
from pathlib import Path

from . import fide

GIRLS_FROM, REACHED = 1600, 2100
START = dt.date(2001, 1, 1)


def _name(base: str) -> str:
    return base if fide.KIND == "standard" else f"{base}_{fide.KIND}"


def girls_dir(data_dir: Path) -> Path:
    return data_dir / _name("girls_low")


def reached_path(data_dir: Path) -> Path:
    return data_dir / f"{_name('reached')}.txt.gz"


def reached(data_dir: Path) -> set[str]:
    p = reached_path(data_dir)
    return set(gzip.decompress(p.read_bytes()).decode().split()) if p.exists() else set()


def missing(data_dir: Path) -> list[str]:
    to = girls_dir(data_dir)
    return [m for m in (f"{d:%Y-%m}" for d in fide.stored_months(data_dir) if d >= START)
            if not (to / f"{m}.csv.gz").exists()]


def add(data_dir: Path, month: str, rows: list[dict]) -> None:
    """rows: one full list, as fide.parse_zip gives it."""
    year = int(month[:4])
    ids = reached(data_dir)
    more = ids | {str(r["fide_id"]) for r in rows if r["fide_id"] and (r["rating"] or 0) >= REACHED}
    if more != ids:
        reached_path(data_dir).write_bytes(gzip.compress("\n".join(sorted(more, key=int)).encode(), mtime=0))
    fide.save_list(girls_dir(data_dir) / f"{month}.csv.gz",
                   [r for r in rows if r["fide_id"] and r["byear"] and r["sex"] == "F" and r["byear"] >= year - 18
                    and GIRLS_FROM <= (r["rating"] or 0) < fide.MIN_RATING])


def girls(data_dir: Path) -> list[tuple[dt.date, dict]]:
    out = []
    for p in sorted(girls_dir(data_dir).glob("*.csv.gz")):
        d = dt.date(int(p.name[:4]), int(p.name[5:7]), 1)
        out += [(d, r) for r in fide.load_list(p)]
    return out


def refresh(data_dir: Path, log=print) -> int:
    """Classical: fill in the lists not read yet, from the open archive, else FIDE."""
    from . import archive
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    want, new = missing(data_dir), 0
    for year in sorted({m[:4] for m in want}):
        months = [m for m in want if m[:4] == year]
        try:
            f = archive._download(f"fide-{year}.bin")
        except Exception as e:  # noqa: BLE001 - try FIDE instead
            log(f"  ! archive: {e}"); f = None
        if f:
            t = pq.read_table(f, columns=archive.COLS)
            f.unlink()
            t = t.filter(pc.and_(pc.equal(t["rating_type"], "standard"), pc.greater_equal(pc.cast(t["rating"], "int32"), GIRLS_FROM)))
            for m in list(months):
                rows = [dict(r, rating=int(r["rating"]), byear=r["birth_year"], flag=(r["flag"] or "").lower(), name=r["name"] or "",
                             fed=(r["fed"] or "")[:3], title=r["title"] or "", bdate=str(r["birth_date"] or ""),
                             sex="F" if (r["sex"] or "").upper().startswith("F") or "w" in (r["flag"] or "").lower() else "M")
                        for r in t.filter(pc.equal(t["list_date"], m)).to_pylist()]
                if rows:
                    add(data_dir, m, rows); months.remove(m); new += 1
        for m in months:
            try:
                z = fide.download_month(int(m[:4]), int(m[5:]))
                rows = fide.parse_zip(z, int(m[:4])) if z else None
            except Exception as e:  # noqa: BLE001 - tried again next time
                log(f"  ! {m}: {e}"); continue
            if rows:
                add(data_dir, m, rows); new += 1
    log(f"girls from {GIRLS_FROM}: {new} new lists; {len(reached(data_dir))} players have been rated {REACHED}")
    return new
