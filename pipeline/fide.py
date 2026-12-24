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
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

HOSTS = [
    "https://ratings.fide.com/download/",
    "http://ratings.fide.com/download/",
    "https://ratings1090.fide.com/download/",
]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
MIN_RATING = 1800
# Which rating list: "standard" (classical), "rapid" or "blitz". FIDE publishes
# rapid and blitz lists only since September 2012.
KIND = "standard"
RAPID_BLITZ_FROM = (2012, 9)


def lists_dir(data_dir: Path) -> Path:
    return data_dir / ("lists" if KIND == "standard" else f"lists_{KIND}")
PARSER_VERSION = "2"
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun",
          "jul", "aug", "sep", "oct", "nov", "dec"]
FIELDS = ["fide_id", "name", "fed", "sex", "title", "rating", "byear", "flag", "bdate"]


class Unreachable(Exception):
    """The FIDE server could not be contacted at all (timeout, DNS, refused)."""


def candidate_files(year: int, month: int) -> list[str]:
    tag = f"{MONTHS[month - 1]}{year % 100:02d}frl"
    if KIND != "standard":
        return [f"{KIND}_{tag}_xml.zip", f"{KIND}_{tag}.zip"]
    return [f"standard_{tag}_xml.zip", f"standard_{tag}.zip",
            f"{tag}_xml.zip", f"{tag}.zip"]


def fetch(url: str, timeout: int = 45, tries: int = 3) -> bytes | None:
    """Returns the zip bytes, None if the file does not exist,
    or raises Unreachable if the server never answers."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            # FIDE sometimes serves an HTML error page with status 200
            return data if data[:2] == b"PK" else None
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return None
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
        time.sleep(5 * (attempt + 1))
    raise Unreachable(f"{url}: {last}")


_dead_hosts: set[str] = set()


def download_month(year: int, month: int) -> bytes | None:
    for host in HOSTS:
        if host in _dead_hosts:
            continue
        try:
            for name in candidate_files(year, month):
                data = fetch(host + name)
                if data:
                    return data
            return None            # host answered, file just doesn't exist
        except Unreachable as e:
            print(f"  ! {e} - trying next host")
            _dead_hosts.add(host)
    raise Unreachable("No FIDE download host could be reached from this machine.")


# ---------------------------------------------------------------- parsing

def _int(s) -> int | None:
    s = (s or "").strip()
    return int(s) if s.isdigit() else None


def parse_zip(data: bytes, list_year: int | None = None) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
        raw = z.read(name)
    if name.lower().endswith(".xml") or raw.lstrip()[:1] == b"<":
        return list(parse_xml(raw))
    return list(parse_txt(raw.decode("latin-1"), list_year))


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
            "k": _int(g("k")),
        }
        el.clear()


_ROW = re.compile(
    r"^\s*(?P<id>\d{3,})\s+(?P<name>\S.*?)\s{2,}"
    r"(?:(?P<title>[A-Za-z]{1,3})\s+)?(?P<fed>[A-Z]{3})\s+"
    r"(?P<rating>\d{3,4})\s+(?P<games>\d{1,3})"
    r"(?:\s+(?P<birth>\d{4}|\d{1,2}\.\d{1,2}\.\d{2,4}|\.\s*\.))?"
    r"(?:\s+(?P<flag>[wWiI]{1,2}))?\s*$")


def _birth(raw: str | None, list_year: int):
    """Returns (byear, exact_date_iso) from '1993', '17.01.72', '17.01.1972'."""
    if not raw:
        return None, ""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})", raw)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        if y < 100:
            y = 2000 + y if 2000 + y <= list_year else 1900 + y
        try:
            return y, dt.date(y, mo, d).isoformat()
        except ValueError:
            return y, ""
    if re.fullmatch(r"(19|20)\d{2}", raw):
        return int(raw), ""
    return None, ""


def parse_txt(text: str, list_year: int | None = None):
    """Parses every FIDE TXT layout used since 2001 (header names and column
    positions changed several times, so rows are read by pattern)."""
    lines = text.splitlines()
    if not lines:
        return
    if list_year is None:
        m = re.search(r"\b[A-Za-z]{3}(\d{2})\b", lines[0])
        list_year = 2000 + int(m.group(1)) if m else dt.date.today().year
    for line in lines[1:]:
        m = _ROW.match(line)
        if not m:
            continue
        byear, bdate = _birth(m.group("birth"), list_year)
        if byear is not None and not (1900 <= byear <= list_year):
            byear, bdate = None, ""
        flag = (m.group("flag") or "").lower()
        title = m.group("title") or ""
        if title.lower() in ("w", "i", "wi"):   # a flag mistaken for a title
            title = ""
        yield {
            "fide_id": int(m.group("id")),
            "name": m.group("name").strip(),
            "fed": m.group("fed"),
            "sex": "F" if "w" in flag else "M",
            "title": title,
            "rating": int(m.group("rating")),
            "byear": byear,
            "flag": flag,
            "bdate": bdate,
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
    return lists_dir(data_dir) / f"{year:04d}-{month:02d}.csv.gz"


def save_list(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, restval="", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def load_list(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["fide_id"] = int(r["fide_id"])
        r["rating"] = int(r["rating"])
        r["byear"] = int(r["byear"] or 0)
        r["bdate"] = r.get("bdate") or ""
    return rows


def stored_months(data_dir: Path) -> list[dt.date]:
    out = []
    for p in sorted(lists_dir(data_dir).glob("*.csv.gz")):
        y, m = p.name[:7].split("-")
        out.append(dt.date(int(y), int(m), 1))
    return out


ARCHIVE_BEFORE = dt.date(2012, 8, 1)   # older FIDE TXT files: use the mirror


def _from_archive(data_dir: Path, y: int, m: int, log) -> bool:
    try:
        from . import archive
        return archive.fetch_month(data_dir, y, m, log=log)
    except ImportError:
        log("  ! pyarrow not installed - archive mirror unavailable")
    except Exception as e:  # noqa: BLE001 - mirror is a best-effort fallback
        log(f"  ! archive mirror failed for {y}-{m:02d}: {e}")
    return False


def sync(data_dir: Path, start=(2001, 1), end: dt.date | None = None,
         log=print) -> int:
    """Store every month not stored yet, from FIDE or (for 2001 - Jul 2012,
    and whenever FIDE does not answer) from the archive mirror.
    Returns the number of new lists."""
    end = end or dt.date.today()
    have = set(stored_months(data_dir))
    standard = KIND == "standard"
    if not standard:
        start = max(tuple(start), RAPID_BLITZ_FROM)
    version_file = lists_dir(data_dir) / "_parser_version.txt"
    old = standard and (not version_file.exists() or version_file.read_text().strip() < PARSER_VERSION)
    if old:   # TXT-era lists (2001 - mid 2012) were read by an older parser
        have = {d for d in have if not (dt.date(2001, 1, 1) <= d < ARCHIVE_BEFORE)}
    missing_file = lists_dir(data_dir) / "_missing.txt"
    known_missing = set(missing_file.read_text().split()) if missing_file.exists() else set()
    y, m, new, fide_down = start[0], start[1], 0, False
    latest_full: list = [None]          # every row of the newest list fetched
    while (y, m) <= (end.year, end.month):
        key = f"{y:04d}-{m:02d}"
        is_recent = (end.year - y) * 12 + end.month - m <= 2
        if dt.date(y, m, 1) not in have and (key not in known_missing or is_recent):
            got = False
            if standard and dt.date(y, m, 1) < ARCHIVE_BEFORE:
                got = _from_archive(data_dir, y, m, log)
            else:
                data = None
                if not fide_down:
                    try:
                        data = download_month(y, m)
                    except Unreachable as e:
                        if not standard:      # no mirror for rapid/blitz: try again next run
                            log(f"  ! FIDE not reachable ({e}); {KIND} lists stop at {key} this run")
                            break
                        log(f"  ! FIDE not reachable ({e}); using the archive mirror instead")
                        fide_down = True
                if data:
                    full = parse_zip(data, y)
                    rows = junior_rows(full, y)
                    save_list(list_path(data_dir, y, m), rows)
                    latest_full[0] = full
                    log(f"{key}: {len(rows)} junior rows")
                    got = True
                elif fide_down:
                    got = _from_archive(data_dir, y, m, log)
                    if got:
                        from . import archive
                        latest_full[0] = archive.last_rows.get(key)
            if got:
                new += 1
            elif not is_recent:
                known_missing.add(key)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    missing_file.parent.mkdir(parents=True, exist_ok=True)
    missing_file.write_text("\n".join(sorted(known_missing)) + "\n")
    version_file.write_text(PARSER_VERSION + "\n")
    if latest_full[0] and standard:
        update_byear_fix(data_dir, latest_full[0], log)
    return new


def update_byear_fix(data_dir: Path, current_rows: list[dict], log=print) -> None:
    """FIDE corrects wrong birth years over time. Record the current year for
    every stored player whose older lists show another one (data/byear_fix.csv)."""
    current = {r["fide_id"]: r["byear"] for r in current_rows if r["fide_id"] and r["byear"]}
    fix_path = data_dir / "byear_fix.csv"
    fixes = {}
    if fix_path.exists():
        with open(fix_path, encoding="utf-8") as f:
            fixes = {int(r["fide_id"]): int(r["byear"]) for r in csv.DictReader(f)}
    for d in stored_months(data_dir):
        if d.year < 2001:
            continue
        for r in load_list(list_path(data_dir, d.year, d.month)):
            i = r["fide_id"]
            if i in current and r["byear"] and r["byear"] != current[i]:
                fixes[i] = current[i]
    with open(fix_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["fide_id", "byear"])
        w.writerows(sorted(fixes.items()))
    log(f"{len(fixes)} birth-year corrections from FIDE recorded")
