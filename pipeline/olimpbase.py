"""Import historical FIDE lists 1971-2000 from OlimpBase (olimpbase.org/Elo).

OlimpBase has every FIDE list from July 1971 until FIDE's own downloads begin
in 2001, as preformatted text pages: https://olimpbase.org/Elo/Elo<YYYY><MM>e.html

Lists before 1990 carry neither player IDs nor birthdays, so each name is
linked to later lists (that do have them) and to data/birthdays.csv. A row is
only used when its birth year can be resolved without ambiguity.

The junior rows are stored in data/lists/YYYY-MM.csv.gz exactly like FIDE
lists, so the rest of the pipeline treats them the same way.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import zlib
from pathlib import Path

from . import fide
from .rank import Birthdays, age_at, norm_name

BASE = "https://olimpbase.org/Elo/"
LIST_DATES = (
    [(1971, 7), (1972, 7), (1973, 7), (1974, 5), (1975, 1), (1976, 1), (1977, 1), (1978, 1), (1978, 7)]
    + [(y, m) for y in range(1979, 2000) for m in (1, 7)]
    + [(2000, 1), (2000, 7), (2000, 10)]
)


def page_url(y: int, m: int) -> str:
    return f"{BASE}Elo{y:04d}{m:02d}e.html"


def fetch_page(y: int, m: int) -> str | None:
    import urllib.error
    import urllib.request
    req = urllib.request.Request(page_url(y, m), headers={"User-Agent": fide.UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except Exception:  # noqa: BLE001 - network hiccup, retry
            pass
        import time
        time.sleep(5 * (attempt + 1))
    raise fide.Unreachable(page_url(y, m))


def parse_page(page: str) -> list[dict]:
    m = re.search(r"<pre[^>]*>(.*?)</pre>", page, re.S | re.I)
    text = m.group(1) if m else page
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = text.splitlines()
    hi = next((i for i, l in enumerate(lines) if "Player_ID" in l and "Name" in l), None)
    if hi is None:
        return []
    header = lines[hi]
    names = ["pos", "Player_ID", "Name", "Title", "Fed", "Rtng", "+/-", "gms", "Birthday", "Sex", "Flag"]
    starts = sorted((header.find(n), n) for n in names if header.find(n) >= 0)
    spans = {n: (s, starts[i + 1][0] if i + 1 < len(starts) else None) for i, (s, n) in enumerate(starts)}

    def cut(line, n, pad=0):
        if n not in spans:
            return ""
        a, b = spans[n]
        return line[max(0, a - pad):b].strip()

    rows = []
    for line in lines[hi + 1:]:
        if not line.strip() or not re.search(r"\d{4}", line):
            continue
        rating = re.search(r"\b(\d{4})\b", cut(line, "Rtng", 2))
        if not rating:
            continue
        pid = re.search(r"\d+", cut(line, "Player_ID"))
        sex = cut(line, "Sex").lower()
        flag = cut(line, "Flag").lower()
        rows.append({
            "id": int(pid.group()) if pid else None,
            "name": cut(line, "Name"),
            "title": cut(line, "Title").split()[0] if cut(line, "Title") else "",
            "fed": cut(line, "Fed")[:3],
            "rating": int(rating.group(1)),
            "birth": parse_birth(cut(line, "Birthday", 2)),
            "female": sex.startswith(("w", "f")) or "w" in flag,
        })
    return rows


def parse_birth(s: str):
    """Returns (date, exact) or None."""
    s = s.strip()
    for pat, order in ((r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", "ymd"),
                       (r"(\d{1,2})[-./](\d{1,2})[-./](\d{4})", "dmy")):
        m = re.search(pat, s)
        if m:
            a, b, c = map(int, m.groups())
            y, mo, d = (a, b, c) if order == "ymd" else (c, b, a)
            try:
                return dt.date(y, mo, d), True
            except ValueError:
                return dt.date(y, 1, 1), False
    m = re.search(r"\b(19\d{2})\b", s)
    return (dt.date(int(m.group(1)), 1, 1), False) if m else None


def synthetic_id(name: str, byear: int) -> int:
    """Stable negative id for players who never had a FIDE id."""
    return -(zlib.crc32(f"{norm_name(name)}|{byear}".encode()) & 0x7FFFFFFF)


def import_history(data_dir: Path, cache_dir: Path, log=print) -> int:
    cache_dir.mkdir(parents=True, exist_ok=True)
    lists: dict[tuple[int, int], list[dict]] = {}
    for y, m in LIST_DATES:
        cache = cache_dir / f"{y:04d}-{m:02d}.html"
        if cache.exists():
            page = cache.read_text(encoding="utf-8")
        else:
            page = fetch_page(y, m)
            if page is None:
                log(f"{y}-{m:02d}: not found")
                continue
            cache.write_text(page, encoding="utf-8")
        lists[(y, m)] = parse_page(page)
        log(f"{y}-{m:02d}: {len(lists[(y, m)])} players parsed")

    # ---- what each name / id tells us about birth date and id
    bdays = Birthdays(data_dir / "birthdays.csv")
    by_id: dict[int, tuple[dt.date, bool]] = {}
    by_name: dict[str, set] = {}
    for rows in lists.values():
        for r in rows:
            if r["birth"]:
                if r["id"] and (r["id"] not in by_id or r["birth"][1]):
                    by_id[r["id"]] = r["birth"]
                by_name.setdefault(norm_name(r["name"]), set()).add((r["id"], r["birth"]))
    for (nm, _y), d in bdays.by_name.items():
        by_name.setdefault(nm, set()).add((None, (d, True)))

    def resolve(r):
        if r["id"] and r["id"] in by_id:
            birth, pid = by_id[r["id"]], r["id"]
        else:
            cands = by_name.get(norm_name(r["name"]), set())
            years = {b[0].year for _, b in cands}
            if len(years) != 1:
                return None            # unknown or ambiguous (two players, same name)
            exact = [b for _, b in cands if b[1]]
            birth = exact[0] if exact else next(iter(cands))[1]
            ids = {i for i, _ in cands if i}
            pid = r["id"] or (ids.pop() if len(ids) == 1 else None)
        known = bdays.get(pid, r["name"], birth[0].year)
        if known[1]:
            birth = known
        return pid, birth

    saved = 0
    for (y, m), rows in lists.items():
        on, out = dt.date(y, m, 1), []
        for r in rows:
            res = resolve(r)
            if not res or r["rating"] < fide.MIN_RATING:
                continue
            pid, (birth, exact) = res
            if age_at(birth, on) >= 18:
                continue
            out.append({
                "fide_id": pid or synthetic_id(r["name"], birth.year), "name": r["name"],
                "fed": r["fed"], "sex": "F" if r["female"] else "M", "title": r["title"],
                "rating": r["rating"], "byear": birth.year, "flag": "",
                "bdate": birth.isoformat() if exact else "",
            })
        fide.save_list(fide.list_path(data_dir, y, m), out)
        saved += 1
        log(f"{y}-{m:02d}: {len(out)} junior rows stored")
    return saved
