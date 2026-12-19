"""Download and parse FIDE standard rating lists.

FIDE has published downloadable lists since 2001:
  * 2001-2008: quarterly (Jan/Apr/Jul/Oct)
  * 2009-mid 2012: every two months
  * Jul/Sep 2012 onward: monthly
File names changed several times, so every month is tried against a list of
known name patterns and missing months are simply skipped.

Only the rows we need are kept: players young enough to be juniors (birth
year >= list year - 18) with a standard rating >= MIN_RATING.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = "https://ratings.fide.com/download/"
MIN_RATING = 1800
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun",
          "jul", "aug", "sep", "oct", "nov", "dec"]
FIELDS = ["fide_id", "name", "fed", "sex", "title", "rating", "byear", "flag"]


def candidate_urls(year: int, month: int) -> list[str]:
    tag = f"{MONTHS[month - 1]}{year % 100:02d}frl"
    return [
        f"{BASE}standard_{tag}_xml.zip",
        f"{BASE}standard_{tag}.zip",
        f"{BASE}{tag}_xml.zip",
        f"{BASE}{tag}.zip",
    ]


def fetch(url: str, timeout: int = 120) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "prodigy-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise
    # FIDE sometimes serves an HTML error page with status 200
    return data if data[:2] == b"PK" else None


def download_month(year: int, month: int) -> bytes | None:
    for url in candidate_urls(year, month):
        data = fetch(url)
        if data:
            return data
    return None


# ---------------------------------------------------------------- parsing

def _int(s) -> int | None:
    s = (s or "").strip()
    return int(s) if s.isdigit() else None


def parse_zip(data: bytes) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
        raw = z.read(name)
    if name.lower().endswith(".xml") or raw.lstrip()[:1] == b"<":
        return list(parse_xml(raw))
    return list(parse_txt(raw.decode("latin-1")))


def parse_xml(raw: bytes):
    for _, el in ET.iterparse(io.BytesIO(raw)):
        if el.tag != "player":
            continue
        g = lambda t: (el.findtext(t) or "").strip()
        flag = g("flag")
        sex = g("sex") or ("F" if "w" in flag.lower() else "M")
        yield {
            "fide_id": _int(g("fideid")),
            "name": g("name"),
            "fed": g("country"),
            "sex": "F" if sex.upper().startswith("F") else "M",
            "title": g("title"),
            "rating": _int(g("rating")),
            "byear": _int(g("birthday")),
            "flag": flag,
        }
        el.clear()


_RATING_HDR = re.compile(r"^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}$|^RTG$|^RATING$", re.I)


def _column_map(header: str) -> dict[str, int]:
    """Find the start position of each column from the header line."""
    cols = {}
    for m in re.finditer(r"\S+(?: (?=Number)\S+)?", header):
        tok, pos = m.group(0).upper(), m.start()
        if tok.startswith("ID") and "id" not in cols:
            cols["id"] = pos
        elif tok == "NAME":
            cols["name"] = pos
        elif tok in ("FED", "COUNTRY"):
            cols["fed"] = pos
        elif tok == "SEX":
            cols["sex"] = pos
        elif tok in ("TIT", "TITL", "TITLE") and "title" not in cols:
            cols["title"] = pos
        elif _RATING_HDR.match(tok) and "rating" not in cols:
            cols["rating"] = pos
        elif tok in ("B-DAY", "BORN", "BDAY", "B-YEAR", "BIRTHDAY"):
            cols["byear"] = pos
        elif tok == "FLAG":
            cols["flag"] = pos
    return cols


def parse_txt(text: str):
    lines = text.splitlines()
    if not lines:
        return
    cols = _column_map(lines[0])
    order = sorted(cols.items(), key=lambda kv: kv[1])
    spans = {k: (s, order[i + 1][1] if i + 1 < len(order) else None)
             for i, (k, s) in enumerate(order)}

    def cut(line, key):
        if key not in spans:
            return ""
        a, b = spans[key]
        # numbers are right aligned and can start a char or two left of header
        if key in ("rating", "byear"):
            a = max(0, a - 2)
        return line[a:b].strip()

    for line in lines[1:]:
        if not line.strip():
            continue
        flag = cut(line, "flag")
        sex = cut(line, "sex") or ("F" if "w" in flag.lower() else "M")
        rating = re.search(r"\d{3,4}", cut(line, "rating"))
        byear = re.search(r"(19|20)\d{2}", cut(line, "byear"))
        yield {
            "fide_id": _int(cut(line, "id").split()[0] if cut(line, "id") else ""),
            "name": cut(line, "name"),
            "fed": cut(line, "fed")[:3],
            "sex": "F" if sex.upper().startswith(("F", "W")) else "M",
            "title": (cut(line, "title").split() or [""])[0],
            "rating": int(rating.group()) if rating else None,
            "byear": int(byear.group()) if byear else None,
            "flag": flag,
        }


def junior_rows(rows, year: int) -> list[dict]:
    out = []
    for r in rows:
        if r["fide_id"] and r["rating"] and r["byear"] \
                and r["rating"] >= MIN_RATING and r["byear"] >= year - 18:
            out.append(r)
    return out


# ---------------------------------------------------------------- storage

def list_path(data_dir: Path, year: int, month: int) -> Path:
    return data_dir / "lists" / f"{year:04d}-{month:02d}.csv.gz"


def save_list(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)


def load_list(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["fide_id"] = int(r["fide_id"])
        r["rating"] = int(r["rating"])
        r["byear"] = int(r["byear"])
    return rows


def stored_months(data_dir: Path) -> list[dt.date]:
    out = []
    for p in sorted((data_dir / "lists").glob("*.csv.gz")):
        y, m = p.name[:7].split("-")
        out.append(dt.date(int(y), int(m), 1))
    return out


def sync(data_dir: Path, start=(2001, 1), end: dt.date | None = None,
         log=print) -> int:
    """Download every month not stored yet. Returns number of new lists."""
    end = end or dt.date.today()
    have = set(stored_months(data_dir))
    missing_file = data_dir / "lists" / "_missing.txt"
    known_missing = set(missing_file.read_text().split()) if missing_file.exists() else set()
    y, m, new = start[0], start[1], 0
    while (y, m) <= (end.year, end.month):
        key = f"{y:04d}-{m:02d}"
        is_recent = (end.year - y) * 12 + end.month - m <= 2
        if dt.date(y, m, 1) not in have and (key not in known_missing or is_recent):
            data = download_month(y, m)
            if data:
                rows = junior_rows(parse_zip(data), y)
                save_list(list_path(data_dir, y, m), rows)
                log(f"{key}: {len(rows)} junior rows")
                new += 1
            elif not is_recent:
                known_missing.add(key)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    missing_file.parent.mkdir(parents=True, exist_ok=True)
    missing_file.write_text("\n".join(sorted(known_missing)) + "\n")
    return new
