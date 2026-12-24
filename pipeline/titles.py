"""GM Watch: norms and titles, straight from FIDE's own registers.

  fetch()   on GitHub, a few times a day: reads https://ratings.fide.com/titles_page.phtml
            - the norms FIDE has registered but that have not led to a title yet
            - the title applications (since 2003) of everyone who was young then,
              with the norms they were based on
            and stores them in data/titles_fide.json, so a day when FIDE does not
            answer changes nothing.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import time
import urllib.request
from pathlib import Path

HOST = "https://ratings.fide.com/"
UA = "Mozilla/5.0 (compatible; Prodigy Index; +https://prodigy-index.pages.dev)"
TITLES = ("GM", "IM", "WGM", "WIM")
MAX_AGE = {"GM": 17, "IM": 15, "WGM": 17, "WIM": 14}      # applications by players this old or younger (by birth year)
BUDGET = 11 * 60


def _get(path: str, tries=3) -> str:
    for i in range(tries):
        try:
            req = urllib.request.Request(HOST + path, headers={
                "User-Agent": UA, "X-Requested-With": "XMLHttpRequest", "Referer": HOST + "titles_page.phtml"})
            with urllib.request.urlopen(req, timeout=45) as f:
                return f.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - FIDE is often slow; try again
            time.sleep(4)
    return ""


def _rows(path: str) -> list | None:
    try:
        return json.loads(_get(path)).get("data") or []
    except Exception:  # noqa: BLE001
        return None


def parse_norms(page: str) -> list[dict]:
    """The norms in a record: every table row with a start and an end date."""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S | re.I):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
        days = [i for i, c in enumerate(cells) if re.fullmatch(r"\d{4}-\d\d-\d\d", c)]
        if len(days) < 2:
            m = next((i for i, c in enumerate(cells) if len(re.findall(r"\d{4}-\d\d-\d\d", c)) == 2), None)
            if m is None:
                continue
            a, b = re.findall(r"\d{4}-\d\d-\d\d", cells[m])
            rest = cells[m + 1:]
        else:
            a, b = cells[days[0]], cells[days[1]]
            rest = cells[days[1] + 1:]
        rest = [c for c in rest if c not in ("", "\xa0")]
        fed = next((i for i, c in enumerate(rest[:3]) if re.fullmatch(r"[A-Z]{3}", c)), None)
        out.append(dict(start=a, end=b, city=" ".join(rest[:fed]) if fed else "", fed=rest[fed] if fed is not None else "",
                        event=rest[fed + 1] if fed is not None and len(rest) > fed + 1 else "",
                        cells=rest[fed + 2:] if fed is not None else rest))
    return out


def fetch(data_dir: Path, log=print) -> bool:
    t0 = time.time()
    left = lambda: BUDGET - (time.time() - t0)
    p = data_dir / "titles_fide.json"
    db = json.loads(p.read_text()) if p.exists() else {"norms": {}, "titles": {}, "meetings": {}}
    page = _get("titles_page.phtml")
    if not page:
        log("titles: FIDE does not answer; kept what we have")
        return False
    year = dt.date.today().year
    today = dt.date.today().isoformat()

    # registered norms, country by country
    countries = sorted(set(re.findall(r'<option[^>]*value="([A-Z]{3})"', page)))
    now, failed = {}, set()
    for c in countries:
        if left() < 120:
            failed.add(c)
            continue
        rows = _rows(f"a_titles.php?country={c}")
        time.sleep(0.8)
        if rows is None:
            failed.add(c)
            continue
        for _, rec, name, fed, high, by, title, *_x in rows:
            if title in TITLES and by.isdigit() and year - int(by) <= 18:
                now[f"{rec}|{title}"] = dict(rec=rec, name=name, fed=fed, high=int(high or 0), by=int(by), title=title)
    asked = 0
    order = sorted(now, key=lambda k: (now[k]["title"] != "GM", now[k]["title"] != "IM", -now[k]["by"]))
    for k in order:
        old = db["norms"].get(k)
        # a new norm can be added to a record: look again every other day, new records at once
        if old and old.get("list") is not None and old["seen"] >= (dt.date.today() - dt.timedelta(days=1)).isoformat():
            now[k].update(list=old["list"], seen=old["seen"])
            continue
        if left() < 60:
            if old:
                now[k].update(list=old.get("list"), seen=old.get("seen", ""))
            continue
        d = _get(f"a_titles.php?record2={now[k]['rec']}", 2)
        asked += 1
        time.sleep(0.8)
        if d:
            now[k].update(list=parse_norms(d), seen=today)
            m = re.search(r"(?:profile/|event=|ID[^0-9]{0,20})(\d{5,10})", d)
            if m:
                now[k]["id"] = int(m.group(1))
        elif old:
            now[k].update(list=old.get("list"), seen=old.get("seen", ""))
    for k, old in db["norms"].items():           # countries FIDE did not answer for: keep the old rows
        if k not in now and old["fed"] in failed:
            now[k] = old
    if len(now) > 50 or not db["norms"]:
        db["norms"] = now

    # title applications, meeting by meeting; old meetings do not change
    newest = max([int(x) for x in re.findall(r'j_pb\s*=\s*"(\d+)"', page)] + [1])
    for pb in range(newest + 1, 0, -1):
        if left() < 30:
            break
        if str(pb) in db["meetings"] and pb < newest - 1:
            continue
        rows = _rows(f"a_titles.php?pb={pb}")
        time.sleep(0.8)
        if rows is None:
            continue
        complete = True
        for _, rec, fid, day, name, fed, high, by, title, *_x in rows:
            y = int(day[:4]) if day[:4].isdigit() else year
            if title not in TITLES or not by.isdigit() or y - int(by) > MAX_AGE[title] or f"{rec}|{title}" in db["titles"]:
                continue
            if left() < 20:
                complete = False
                break
            d = _get(f"a_titles.php?record={rec}", 2)
            time.sleep(0.8)
            if not d:
                complete = False
                continue
            db["titles"][f"{rec}|{title}"] = dict(rec=rec, id=int(fid) if fid.isdigit() else None, pb=pb, publ=day, name=name, fed=fed,
                                                  high=int(high or 0), by=int(by), title=title, list=parse_norms(d))
        if complete:
            db["meetings"][str(pb)] = len(rows)
    if not db["norms"]:
        log("titles: no norms came through; nothing stored")
        return False
    db["fetched"] = today
    p.write_text(json.dumps(db, ensure_ascii=False, indent=0, sort_keys=True))
    log(f"titles: {len(db['norms'])} norm records ({asked} looked up, {len(failed)} countries without an answer), "
        f"{len(db['titles'])} titles from {len(db['meetings'])} meetings, {time.time() - t0:.0f} s")
    return True
