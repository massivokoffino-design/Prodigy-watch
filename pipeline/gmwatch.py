"""GM Watch: who is close to a title, and the youngest ever to each title.

  collect()  part of the build: data/title_records.csv (record lists, each with
             two sources where there are two), FIDE's registers (pipeline/titles.py)
             and data/norms_manual.csv (norms FIDE has not registered, with a
             source) become site/data/gmwatch.json, with who could beat each
             record and how likely that is (pipeline/titlechance.py)
  render()   the page site/gm-watch/index.html; live ratings and tournaments at
             norm level (norms.json) are added in the browser.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import json
import math
from pathlib import Path

import numpy as np

LISTS = [("GM", "GM"), ("IM", "IM"), ("WGM", "WGM"), ("WIM", "WIM"), ("GMW", "GM, women"), ("GMN", "First GM norm"),
         ("FM", "FM"), ("CM", "CM"), ("WFM", "WFM")]
BY_RATING = {"FM": ("open", "2300"), "CM": ("open", "2200"), "WFM": ("girls", "2100")}      # no norms needed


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


def rating_titles(db, ms: dict) -> dict:
    """FM, CM and WFM are won by reaching a rating, so their lists are the ones in
    "Youngest to each rating" (milestones.json)."""
    out = {}
    for t, (lab, goal) in BY_RATING.items():
        out[t] = []
        for r in (ms.get(lab) or {}).get(goal) or []:
            exact = len(r) > 6
            date = r[7] if exact else r[4] + "-01"
            years = r[6] if exact else r[2]
            e = dict(id=r[5], name=r[0], fed=r[1], age=None, text=f"{years:.2f} years", key=[years], date=date, src=[], note="",
                     how="day" if exact else "list")
            out[t].append(e)
    return out


def challengers(db, data_dir: Path, register: dict, rec: dict, prep: dict, log=print) -> dict:
    """For each record: juniors who are younger today than the record holder was,
    do not have the title, and are within reach. What they have, what they still
    need, the last day it would be a record, and how likely it is."""
    from . import forecast, titlechance as tc
    from .build import display_name
    from .rank import norm_name
    S, tr, P = prep["S"], prep["tr"], prep["P1"]
    newest = max(db.months)
    juniors = [r for r in db.lists[newest] if r["age"] < 18]
    who = {(norm_name(r["name"]), r["byear"]): r["fide_id"] for r in juniors}
    peak, norms = {}, {}
    for (ld, k, a, rt, sx) in db.history:
        peak[k] = max(peak.get(k, 0), rt)
    for n in register.get("norms", {}).values():
        fid = who.get((norm_name(n["name"]), n["by"]))
        if fid and n.get("list"):
            norms.setdefault((fid, n["title"]), []).extend(norm_facts(x) for x in n["list"])
    for r in csv.DictReader(open(data_dir / "norms_manual.csv", encoding="utf-8")):
        have = norms.setdefault((int(r["fide_id"]), r["title"]), [])
        if not any(abs((dt.date.fromisoformat(x["end"]) - dt.date.fromisoformat(r["end"])).days) <= 7 for x in have):
            have.append(dict(start=r["start"], end=r["end"], event=r["event"], city="", fed=r["fed"], system=r["system"], avg=None, need=None,
                             score=float(r["score"]), games=float(r["games"]), src=r["source"]))
    # a rating passed in a tournament that is not on a list yet (it gave a place in a record list)
    passed = {(int(e["id"])): (tc.RATING[t], e["date"]) for t in ("GM", "IM") for e in rec[t]
              if e["id"].isdigit() and e["date"] > newest.isoformat()}
    first = rec["GMN"][0]["key"]
    first_age = first[0] + first[2] / 365.25               # nobody this young has had a GM norm
    fits = {t: tc.fit(db, t, log) for t in ("GM", "IM", "WGM", "WIM")}
    held = {"FM": {"FM", "IM", "GM"}, "CM": {"CM", "FM", "IM", "GM"}, "WFM": {"WFM", "WIM", "WGM", "FM", "IM", "GM"}}
    out = {}
    for lab, rows in rec.items():
        if not rows:
            continue
        t, first_norm, girls = {"GMW": "GM", "GMN": "GM"}.get(lab, lab), lab == "GMN", lab in ("GMW", "WGM", "WIM", "WFM")
        plain = lab in BY_RATING                           # rating only
        rec_age = None if plain else tuple(first) if first_norm else tuple(rows[0]["age"])
        limit, need, f = rows[0]["key"][0] if plain else rec_age[0] + rec_age[1] / 12 + rec_age[2] / 365.25, tc.RATING[t], fits.get(t)
        L = []
        for r in juniors:
            fid = r["fide_id"]
            if fid in passed:
                r = dict(r, rating=max(r["rating"], passed[fid][0]))
            top = max(peak.get(str(fid), 0), r["rating"])
            if r["age"] >= limit or (plain and top >= need) or (r["title"] in held[t] if plain else tc.ORDER.get(r["title"], 0) >= tc.ORDER[t]) or (girls and r["sex"] != "F") or r["rating"] < need - (300 if first_norm else 400):
                continue
            mine = sorted(norms.get((fid, t), []), key=lambda n: n["end"])
            if first_norm and mine:
                continue
            born, known = db.bdays.get(fid, r["name"], r["byear"])
            until = turns(born, rec_age) - dt.timedelta(days=1) if known and born and not plain else newest + dt.timedelta(days=int((limit - r["age"]) * 365.25))
            if plain and rows[0]["how"] == "list":         # a record from a list is beaten on a list
                until = until.replace(day=1)
            years, i = (until - newest).days / 365.25, tr.index.get(str(fid))
            if years <= 0 or i is None:
                continue
            a = tr.A[i]
            steps = np.minimum(np.diff(a), 0.5) if len(a) > 1 else np.zeros(0)
            past = 0.0 if plain else float((tc.rate(tr.R[i][:-1], t, f) * steps).sum())
            left = max(0, 3 - len(mine)) if mine else 3 if t == "GM" and r["age"] <= first_age else None
            year_gain = min(200, max(0, r["rating"] - float(np.nan_to_num(tr.at(i, [a[-1] - 1.0])[0], nan=r["rating"] - 100))))

            def chance(o):
                now = r["rating"] + o
                if first_norm:
                    return 1 - math.exp(-tc.expected(now, now + year_gain * years, years, t, f))
                p = 1.0 if max(top, now) >= need else forecast.chance_by(S, tr, P, i, need, float(a[-1]) + years, now - float(tr.R[i][-1]))
                return p if p is None or plain else tc.chance(p, now, t, years, f, left, past)
            curve = [chance(o) for o in range(0, 100, 10)]
            L.append(dict(id=fid, name=display_name(r["name"]), fed=r["fed"], has=r["title"], age=round(r["age"], 3), bk=int(bool(known)),
                          rating=r["rating"], peak=top, norms=mine, passed=list(passed[fid]) if fid in passed else None, until=until.isoformat(),
                          ch=None if curve[0] is None else [round(c or 0, 4) for c in curve]))
        L.sort(key=lambda e: (-(e["ch"] or [-1])[0], -e["rating"]))
        out[lab] = dict(title=t, need=0 if first_norm else need, norms=0 if plain else 1 if first_norm else 3, holder=rows[0]["name"], players=L[:20])
    return out


def collect(db, site: Path, data_dir: Path, prep: dict, log=print) -> None:
    from .forecast import LIKELY, graphs
    p = data_dir / "titles_fide.json"
    register = json.loads(p.read_text()) if p.exists() else {}
    rec = records(data_dir, register)
    rec.update(rating_titles(db, json.loads((site / "data" / "milestones.json").read_text())))
    ch = challengers(db, data_dir, register, rec, prep, log)
    doc = dict(date=max(db.months).isoformat(), fetched=register.get("fetched"), records=rec, challengers=ch, labels=[list(x) for x in LIKELY], graphs=graphs(prep["S"]))
    (site / "data" / "gmwatch.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    log(f"GM Watch: {sum(len(v) for v in rec.values())} records, {sum('fide' in e for v in rec.values() for e in v)} of them found in FIDE's register, "
        f"{sum(len(c['players']) for c in ch.values())} challengers")


# ------------------------------------------------------------------ the page

def shared(template: str, assets: str) -> tuple[str, str]:
    """The main page's styles and flag code, so that all pages look the same."""
    import re
    css = re.search(r"<style>(.*?)</style>", template, re.S).group(1).replace("__ASSETS__", assets)
    js = "\n".join(l for l in template.splitlines() if l.startswith(("const FLAGS=", "const ISO=", "const OLDNAME=", "const flag=")))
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
    d = (f"The youngest ever to become GM, IM, WGM and WIM, and the juniors who could beat them: norms, rating, days left and how likely it is. "
         f"Record: {rec['name']}, {rec['age'][0]} years, {rec['age'][1]} months, {rec['age'][2]} days.")
    out = site / "gm-watch"
    out.mkdir(exist_ok=True)
    known = {str(p["key"]) for p in json.loads((site / "data" / "players.json").read_text())}
    ids = [i for i in {str(x["id"]) for v in doc["records"].values() for x in v} | {str(c["id"]) for v in doc["challengers"].values() for c in v["players"]} if i in known]
    for k, v in {"__HEAD__": head(t, d, base_url + "gm-watch/", base_url + "og.png", "../assets/"), "__FLAGS__": js,
                 "__DATA__": data.replace("</", "<\\/"), "__KNOWN__": json.dumps(sorted(ids)), "__LIVE_URL__": live_url,
                 "__REPORT_URL__": report_url}.items():
        page = page.replace(k, v)
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"
