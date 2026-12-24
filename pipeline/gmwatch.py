"""GM Watch: who is close to a title, and the youngest ever to each title.

  collect()  part of the build: data/title_records.csv (record lists, each with
             two sources where there are two), FIDE's registers (pipeline/titles.py)
             and data/norms_manual.csv (norms FIDE has not registered, with a
             source) become site/data/gmwatch.json
  render()   the page site/gm-watch/index.html; results from games being played
             now (norms.json) and live ratings are added in the browser.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import json
from pathlib import Path

NEED = {"GM": 2500, "IM": 2400, "WGM": 2300, "WIM": 2200}
LISTS = [("GM", "GM"), ("IM", "IM"), ("WGM", "WGM"), ("WIM", "WIM"), ("GMW", "GM, women"), ("GMN", "First GM norm")]
DAY = 86400


def ymd(born: dt.date, day: dt.date) -> tuple[int, int, int]:
    """Age in whole years, months and days, the way the record lists count."""
    m = (day.year - born.year) * 12 + day.month - born.month - (day.day < born.day)
    y, mm = born.year + (born.month - 1 + m) // 12, (born.month - 1 + m) % 12 + 1
    d = born.day
    while True:
        try:
            last = dt.date(y, mm, d)
            break
        except ValueError:
            d -= 1
    return m // 12, m % 12, (day - last).days


def turns(born: dt.date, age: tuple[int, int, int]) -> dt.date:
    """The day someone born then is exactly that old."""
    y, m = born.year + age[0] + (born.month - 1 + age[1]) // 12, (born.month - 1 + age[1]) % 12 + 1
    d = born.day
    while True:
        try:
            return dt.date(y, m, d) + dt.timedelta(days=age[2])
        except ValueError:
            d -= 1


def _age(s: str):
    return tuple(int(x) for x in s.split(".")) if s else None


def _iso(s: str):
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def norm_facts(n: dict) -> dict:
    """FIDE's columns after the event: TS, Rc, Req., Pts, No., ..."""
    c = n.get("cells") or []
    num = lambda i: float(c[i].replace(",", ".")) if len(c) > i and c[i].replace(".", "").replace(",", "").isdigit() else None
    return dict(start=n["start"], end=n["end"], event=n.get("event", ""), city=n.get("city", ""), fed=n.get("fed", ""),
                system=c[0] if c else "", avg=num(1), need=num(2), score=num(3), games=num(4), src="FIDE")


def records(data_dir: Path, register: dict) -> dict:
    out = {k: [] for k, _ in LISTS}
    by = {(t["id"], t["title"]): t for t in register.get("titles", {}).values() if t.get("id")}
    for r in csv.DictReader(open(data_dir / "title_records.csv", encoding="utf-8")):
        born, day, a, b = _iso(r["born"]), _iso(r["date"]), _age(r["age_a"]), _age(r["age_b"])
        age = ymd(born, day) if born and day else a or b
        src = [[u, x == age] for u, x in ((r["source_a"], a), (r["source_b"], b)) if u]
        e = dict(id=r["fide_id"], name=r["name"], fed=r["fed"], age=age, date=r["date"], src=src, note=r["note"])
        if r["title"] == "GMN":                       # the source counts years and days
            y, _, d = b
            e.update(age=None, text=f"{y} years, {d} days", key=[y, 0, d], src=[[r["source_b"], not r["note"]]])
        t = by.get((int(r["fide_id"]) if r["fide_id"].isdigit() else -1, {"GMW": "GM"}.get(r["title"], r["title"])))
        ends = [n["end"] for n in (t or {}).get("list") or []]
        if ends and day and r["title"] != "GMN":
            last = max(ends)
            e["fide"] = [last, abs((dt.date.fromisoformat(last) - day).days)]
        out[r["title"]].append(e)
    for v in out.values():
        v.sort(key=lambda e: e.get("key") or list(e["age"]))
    return out


def chasers(db, data_dir: Path, register: dict, rec: dict) -> list[dict]:
    from .build import display_name
    from .rank import norm_name
    newest = max(db.months)
    juniors = [r for r in db.lists[newest] if r["age"] < 18]
    who = {(norm_name(r["name"]), r["byear"]): r for r in juniors}
    ids = {str(r["fide_id"]): r for r in juniors}
    peak = {}
    for (ld, k, a, rt, sx) in db.history:
        peak[k] = max(peak.get(k, 0), rt)
    found: dict[tuple[str, str], list] = {}
    unread = set()                                         # FIDE has norms, but the record was not opened yet
    for n in register.get("norms", {}).values():
        r = who.get((norm_name(n["name"]), n["by"]))
        if not r:
            continue
        key = (str(r["fide_id"]), n["title"])
        if n.get("list"):
            found.setdefault(key, []).extend(norm_facts(x) for x in n["list"])
        else:
            unread.add(key)
    for r in csv.DictReader(open(data_dir / "norms_manual.csv", encoding="utf-8")):
        if r["fide_id"] not in ids:
            continue
        have = found.setdefault((r["fide_id"], r["title"]), [])
        if any(abs((dt.date.fromisoformat(x["end"]) - dt.date.fromisoformat(r["end"])).days) <= 7 for x in have):
            continue                                       # FIDE has registered it since
        have.append(dict(start=r["start"], end=r["end"], event=r["event"], city="", fed=r["fed"], system=r["system"],
                         avg=float(r["opp_avg"]) if r["opp_avg"] else None, need=None, score=float(r["score"]), games=float(r["games"]),
                         src=r["source"]))
    order = {"GM": 4, "IM": 3, "WGM": 2, "WIM": 1}
    out = []
    for (fid, title), norms in found.items():
        r = ids[fid]
        if order.get(r["title"], 0) >= order[title]:
            continue
        norms.sort(key=lambda n: n["end"])
        games = int(sum(n["games"] or 0 for n in norms))
        born = r.get("birth")
        e = dict(id=int(fid), name=display_name(r["name"]), has=r["title"], fed=r["fed"], f=int(r["sex"] == "F"), title=title,
                 age=round(r["age"], 3), bk=int(bool(r["bday_known"])), rating=r["rating"], peak=max(peak.get(fid, 0), r["rating"]),
                 norms=norms, games=games, need=NEED[title], swiss=any(n["system"] == "SS" for n in norms))
        born, known = db.bdays.get(int(fid), r["name"], r["byear"]) if hasattr(db, "bdays") else (None, False)
        if born and known and rec[title]:
            until = turns(born, tuple(rec[title][0]["age"])) - dt.timedelta(days=1)
            if until > newest:
                e["until"] = until.isoformat()             # last day a title would be a record
        out.append(e)
    out.sort(key=lambda e: (-order[e["title"]], -min(len(e["norms"]), 3), max(0, e["need"] - e["peak"]), e["age"]))
    return out


def collect(db, site: Path, data_dir: Path, log=print) -> None:
    p = data_dir / "titles_fide.json"
    register = json.loads(p.read_text()) if p.exists() else {}
    rec = records(data_dir, register)
    ch = chasers(db, data_dir, register, rec)
    doc = dict(date=max(db.months).isoformat(), fetched=register.get("fetched"), records=rec, chasers=ch,
               waiting=len([n for n in register.get("norms", {}).values() if not n.get("list")]))
    (site / "data" / "gmwatch.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    log(f"GM Watch: {len(ch)} players with norms, {sum(len(v) for v in rec.values())} records, "
        f"{sum('fide' in e for v in rec.values() for e in v)} of them found in FIDE's register")


# ------------------------------------------------------------------ the page

def shared(template: str, assets: str) -> tuple[str, str]:
    """The main page's styles and flag code, so that all pages look the same."""
    import re
    css = re.search(r"<style>(.*?)</style>", template, re.S).group(1).replace("__ASSETS__", assets)
    js = "\n".join(l for l in template.splitlines() if l.startswith(("const FLAGS=", "const ISO=", "const flag=")))
    return css, js


def head(title: str, desc: str, url: str, image: str, assets: str, extra: str = "", index=True) -> str:
    t, d = html.escape(title, quote=True), html.escape(desc, quote=True)
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<title>{t}</title>\n<meta name="description" content="{d}">\n<link rel="canonical" href="{url}">\n'
            + ("" if index else '<meta name="robots" content="noindex">\n') +
            f'<meta property="og:type" content="website"><meta property="og:site_name" content="Prodigy Index">'
            f'<meta property="og:title" content="{t}"><meta property="og:description" content="{d}"><meta property="og:url" content="{url}">'
            f'<meta property="og:image" content="{image}"><meta name="twitter:card" content="summary_large_image">\n'
            f'<link rel="stylesheet" href="{assets}site.css">\n{extra}</head>\n')


def render(site: Path, base_url: str, live_url: str, report_url: str) -> Path | None:
    src = site / "data" / "gmwatch.json"
    if not src.exists():
        return None
    data = src.read_text(encoding="utf-8")
    page = Path(__file__).with_name("gmwatch.html").read_text(encoding="utf-8")
    template = Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    css, js = shared(template, "")
    (site / "assets" / "site.css").write_text(css, encoding="utf-8")
    doc = json.loads(data)
    rec = doc["records"]["GM"][0]
    t = "GM Watch: who could be the next youngest grandmaster?"
    d = (f"Juniors with grandmaster and international master norms, results at norm level right now, and the youngest ever to each title. "
         f"Record: {rec['name']}, {rec['age'][0]} years, {rec['age'][1]} months, {rec['age'][2]} days.")
    out = site / "gm-watch"
    out.mkdir(exist_ok=True)
    known = {str(p["key"]) for p in json.loads((site / "data" / "players.json").read_text())}
    ids = [i for i in {str(x["id"]) for v in doc["records"].values() for x in v} | {str(c["id"]) for c in doc["chasers"]} if i in known]
    for k, v in {"__HEAD__": head(t, d, base_url + "gm-watch/", base_url + "og.png", "../assets/"), "__FLAGS__": js,
                 "__DATA__": data.replace("</", "<\\/"), "__KNOWN__": json.dumps(sorted(ids)), "__LIVE_URL__": live_url,
                 "__REPORT_URL__": report_url}.items():
        page = page.replace(k, v)
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"
