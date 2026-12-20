"""Read FIDE lists from the public mirror github.com/ianrastall/fide-db-archive.

The mirror keeps every FIDE standard list as one Parquet file per year
(data/fide-YYYY.bin) and, for the running year, one file per month
(data/fide-YYYY-MM.bin). It is used for 2001-2012, where FIDE's own TXT files
changed format many times, and as a fallback when ratings.fide.com does not
answer (it often times out from GitHub's servers).

Needs pyarrow (pip install pyarrow).
"""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import fide

RAW = "https://raw.githubusercontent.com/ianrastall/fide-db-archive/main/data/"
COLS = ["list_date", "fide_id", "name", "fed", "sex", "title", "rating",
        "birth_year", "birth_date", "flag", "rating_type"]


def _download(name: str) -> Path | None:
    req = urllib.request.Request(RAW + name, headers={"User-Agent": fide.UA})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    if data[:4] != b"PAR1":
        return None
    p = Path(tempfile.gettempdir()) / name
    p.write_bytes(data)
    return p


def _lists_in(path: Path) -> dict[str, list[dict]]:
    import pyarrow.parquet as pq
    table = pq.read_table(path, columns=COLS)
    out: dict[str, list[dict]] = {}
    for row in table.to_pylist():
        if row["rating_type"] != "standard" or len(row["list_date"] or "") != 7:
            continue
        flag = (row["flag"] or "").lower()
        out.setdefault(row["list_date"], []).append({
            "fide_id": row["fide_id"], "name": row["name"] or "", "fed": (row["fed"] or "")[:3],
            "sex": "F" if (row["sex"] or "").upper().startswith("F") or "w" in flag else "M",
            "title": row["title"] or "", "rating": row["rating"],
            "byear": row["birth_year"], "flag": flag, "bdate": row["birth_date"] or "",
        })
    return out


_cache: dict[str, dict] = {}
last_rows: dict[str, list[dict]] = {}   # full rows of months imported, for byear fixes


def _period(period: str) -> dict[str, list[dict]]:
    """All lists in one mirror file, downloaded once per run."""
    if period not in _cache:
        path = _download(f"fide-{period}.bin")
        try:
            _cache[period] = _lists_in(path) if path else {}
        finally:
            if path:
                path.unlink(missing_ok=True)
    return _cache[period]


def import_period(data_dir: Path, period: str, only: set[str] | None = None, log=print) -> list[str]:
    """period: 'YYYY' (whole year file) or 'YYYY-MM'. Returns stored months."""
    stored = []
    if True:
        for month, rows in sorted(_period(period).items()):
            if only and month not in only:
                continue
            y, m = map(int, month.split("-"))
            last_rows[month] = rows
            juniors = fide.junior_rows(rows, y)
            fide.save_list(fide.list_path(data_dir, y, m), juniors)
            stored.append(month)
            log(f"{month}: {len(juniors)} junior rows (archive)")
    return stored


def fetch_month(data_dir: Path, year: int, month: int, log=print) -> bool:
    """Fallback for one recent month: monthly file first, then the year file."""
    key = f"{year:04d}-{month:02d}"
    for period in (key, f"{year:04d}"):
        if key in import_period(data_dir, period, only={key}, log=log):
            return True
    return False
