"""One page per player at its own address (players/<name>-<id>/), so that search
engines can find them. The main page shows players on #player=ID, which Google
counts as one single page. The pages are plain HTML made from the same data as
the main page. In a browser they open the main page itself on that player (OPEN
below), so visitors always get the usual player page; the plain version is what
is left when that cannot be loaded.

Also writes players/ (everyone by name), sitemap.xml and robots.txt.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import unicodedata
from pathlib import Path

from .gmwatch import head, shared

MASTERS = {"GM", "IM", "WGM", "WIM"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
esc = html.escape


def slug(name: str, key: str) -> str:
    s = unicodedata.normalize("NFKD", name.replace("ı", "i").replace("ø", "o").replace("ł", "l")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") + "-" + str(key).lower()


def month(m: str) -> str:
    return f"{MONTHS[int(m[5:7]) - 1]} {m[:4]}"


def nf(n) -> str:
    return f"{n:,}"


def birth_year(p: dict) -> int:
    """From the age on the first list; an unknown birthday counts as 1 January."""
    a, _, m = p["pts"][0]
    return (dt.date(int(m[:4]), int(m[5:7]), 1) - dt.timedelta(days=a * 365.25 - (0 if p.get("bk") else 5))).year


def quiet(p: dict, year: int) -> bool:
    """Children who hold no master title are not offered to search engines."""
    return bool(p.get("by")) and year - p["by"] < 16 and p.get("title") not in MASTERS


def _chart(pts, record) -> str:
    """Rating by age as an SVG, with the record line dashed."""
    W, H, L, R, T, B = 960, 340, 64, 12, 18, 34
    lo, hi = max(6, int(pts[0][0]) - 1), 18
    before = [r for r in record if r[0] <= lo][-1:]
    rec = before + [r for r in record if lo < r[0] <= hi]
    ys = [p[1] for p in pts] + [r[1] for r in rec if r[0] >= lo]
    y0, y1 = (min(p[1] for p in pts) // 100) * 100, (max(ys) // 100 + 1) * 100
    X = lambda a: L + (a - lo) / (hi - lo) * (W - L - R)
    Y = lambda v: T + (y1 - v) / (y1 - y0) * (H - T - B)

    def steps(q, end):
        d, last = "", None
        for a, v in q:
            if last is None:
                d = f"M{X(max(a, lo)):.1f} {Y(max(v, y0)):.1f}"
            else:
                d += f"H{X(max(a, lo)):.1f}V{Y(max(v, y0)):.1f}"
            last = a
        return d + f"H{X(end):.1f}"
    stepv = 200 if y1 - y0 > 700 else 100
    g = "".join(f'<line x1="{L}" x2="{W - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text x="{L - 8}" y="{Y(v) + 4:.1f}" text-anchor="end">{v}</text>'
                for v in range(y0, y1 + 1, stepv))
    g += "".join(f'<text x="{X(a):.1f}" y="{H - 10}" text-anchor="middle">{a}</text>' for a in range(lo, hi + 1))
    red = f'<path class="r" d="{steps(rec, hi)}"/>' if rec else ""
    return (f'<svg class="pc" viewBox="0 0 {W} {H}" role="img" aria-label="Rating by age, from {pts[0][1]} at {pts[0][0]:.1f} to {pts[-1][1]} at {pts[-1][0]:.1f}">'
            f'<g class="g">{g}</g>{red}<path class="b" d="{steps([(p[0], p[1]) for p in pts], pts[-1][0])}"/></svg>')


CSS = """
.pp .home{font-weight:900;font-size:22px;letter-spacing:-.03em;text-decoration:none}.pp nav.top{display:flex;flex-wrap:wrap;gap:6px 22px;align-items:baseline;border-bottom:3px solid var(--ink);padding:18px 0 12px;font-weight:600}
.pp nav.top a:not(.home){color:var(--muted);text-decoration:none}.pp nav.top a:hover{color:var(--ink)}
.pp h1{margin-top:24px}.pp h2{font-size:20px;font-weight:800;letter-spacing:-.02em;margin:32px 0 6px}.pp .lead{font-size:17px;max-width:66ch;margin:0 0 18px}
.pc{width:100%;height:auto;display:block}.pc .g line{stroke:var(--rule)}.pc text{fill:var(--muted);font-size:13px}.pc path{fill:none}.pc .b{stroke:var(--blue);stroke-width:2.5}.pc .r{stroke:var(--record);stroke-width:1.5;stroke-dasharray:5 4}
.pp table{width:auto;min-width:min(100%,560px)}.pp th:nth-child(2),.pp td:nth-child(2){text-align:right}.pp th:first-child,.pp td:first-child{text-align:left}
.go{display:inline-block;background:var(--ink);color:#fff;text-decoration:none;font-weight:600;padding:9px 16px;margin:6px 12px 0 0}.go:hover{background:var(--blue)}
.near{list-style:none;margin:0;padding:0;columns:3 220px;font-size:15px}.near li{padding:3px 0}.near small{color:var(--muted)}
.idx{columns:4 200px;list-style:none;padding:0;font-size:15px}.idx li{padding:2px 0;break-inside:avoid}.idx small{color:var(--muted)}
@media (max-width:640px){.pc text{font-size:25px}.pp td,.pp th{padding:7px 7px;white-space:normal;font-size:14px}.pp table{width:100%}}
"""


# Loads the main page in place of this one, with this player open and this page's
# own title, description and address.
OPEN = """<script>(function(){var d=document.documentElement,up=new URL('../../',location.href).href;if(location.hash){location.replace(up+location.hash);return}
d.style.visibility='hidden';var show=function(){d.style.visibility=''},t=setTimeout(show,6000);
fetch(up).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(h){
if(h.indexOf('OWN_PLAYER')<0)throw 0;clearTimeout(t);
var keep=[].map.call(document.querySelectorAll('title,meta[name=description],meta[name=robots],link[rel=canonical],meta[property^="og:"]'),function(e){return e.outerHTML}).join('');
h=h.replace(/<title>[\\s\\S]*?<\\/title>/,'').replace(/<meta name="description"[^>]*>/,'').replace(/<link rel="canonical"[^>]*>/,'').replace(/<meta property="og:[^>]*>/g,'');
h=h.replace(/<head>/,function(){return '<head><base href="'+up+'"><script>window.OWN_PLAYER=__KEY__<\\/script>'+keep});
document.open();document.write(h);document.close()}).catch(show)})()</script>
"""


def _top(up: str) -> str:
    return (f'<nav class="top" aria-label="Site"><a class="home" href="{up}">Prodigy Index</a><a href="{up}">Rankings</a>'
            f'<a href="{up}gm-watch/">GM Watch</a><a href="{up}players/">All players</a></nav>')


def page(p, er, record, near, base, stamp, report, year) -> str:
    pts, name, key = p["pts"], p["name"], p["key"]
    peak = max(pts, key=lambda x: x[1])
    pick = lambda i: er[i] if len(er) > i else []
    then, today, world = pick(0), pick(5), pick(2)
    best = min((i for i, v in enumerate(then) if v), key=lambda i: then[i], default=None)
    girls = pick(1)
    gbest = min((i for i, v in enumerate(girls) if v), key=lambda i: girls[i], default=None)
    wbest = min((i for i, v in enumerate(world) if v), key=lambda i: world[i], default=None)
    active = p.get("by") and year - p["by"] < 18
    t = f"{name}: chess rating by age and prodigy rank"
    s = f"{name}{' (' + p['fed'] + ')' if p.get('fed') else ''} " + ("has reached" if active else "reached") + f" {peak[1]} in classical chess at age {peak[0]:.1f}"
    if best is not None:
        s += f", and ranked {'no. ' + nf(then[best])} in history for that age in {month(pts[best][2])}" if best == pts.index(peak) else \
             f". The best prodigy rank was {nf(then[best])}, at age {pts[best][0]:.1f} in {month(pts[best][2])}"
    s += "."
    lead = s
    if best is not None and len(today) > best and today[best] != then[best]:
        lead += f" Against everyone who has come later too, the same result would rank {nf(today[best])} today."
    st = [f"<div>best junior rating<b>{peak[1]}</b>at {peak[0]:.2f}</div>"]
    if best is not None:
        st.append(f"<div>best prodigy rank<b{' class=rec1' if then[best] == 1 else ''}>{nf(then[best])}</b>{month(pts[best][2])}</div>")
    if gbest is not None:
        st.append(f"<div>best rank among girls<b{' class=rec1' if girls[gbest] == 1 else ''}>{nf(girls[gbest])}</b>{month(pts[gbest][2])}</div>")
    if wbest is not None:
        st.append(f"<div>best world rank before 18<b>{nf(world[wbest])}</b>at {pts[wbest][0]:.2f}</div>")
    rows = []
    for a in range(int(pts[0][0]) + 1, 19):
        i = max((i for i, x in enumerate(pts) if x[0] < a), default=None)
        if i is None or (a > pts[-1][0] and a - pts[-1][0] >= 1):
            continue
        j = max(range(i + 1), key=lambda q: pts[q][1])
        cell = lambda A: nf(A[j]) if len(A) > j and A[j] else "–"
        rows.append(f"<tr><td>{a}</td><td><b>{pts[j][1]}</b></td><td>{cell(then)}</td><td>{cell(today)}</td><td>{month(pts[j][2])}</td></tr>")
    steps, lim = [], 2000
    for a, r, m in pts:
        while r >= lim:
            steps.append(f"<tr><td>{lim}</td><td>{a:.2f}</td><td>{month(m)}</td></tr>") if (a, r, m) != tuple(pts[0]) else None
            lim += 100
    url = f"{base}players/{slug(name, key)}/"
    ld = {"@context": "https://schema.org", "@type": "ProfilePage", "url": url,
          "mainEntity": {"@type": "Person", "name": name, **({"sameAs": [f"https://ratings.fide.com/profile/{key}"]} if str(key).isdigit() else {})}}
    body = f"""<body class="pp"><div class="wrap">{_top('../../')}
<h1 class="pname">{esc(name)}</h1>
<p class="pmeta">{esc(', '.join(x for x in (p.get('title'), p.get('fed'), f"born {p['by']}" if p.get('by') else '') if x))}</p>
<p class="lead">{esc(lead)}</p>
<div class="pstats">{''.join(st)}</div>
<a class="go" href="../../#player={key}">{'Live rating and all graphs' if active else 'All graphs'}</a>
<h2>Rating by age</h2>
{_chart(pts, record)}
<p class="small">Blue: {esc(name)}'s FIDE rating before turning 18. Dashed red: the highest rating anyone{' (girls)' if p.get('sex') == 'F' else ''} held at that age.</p>
{'<h2>Best rating at each age</h2><div class="scroll"><table><thead><tr><th>Before turning</th><th>Best rating</th><th>Rank then</th><th>Rank today</th><th>List</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div><p class="small">Prodigy rank is 1 plus the number of players who had been rated higher by the same age. "Then" counts only lists up to that month. "Today" counts everyone since as well.</p>' if rows else ''}
{'<h2>Age at each rating</h2><div class="scroll"><table><thead><tr><th>Rating</th><th>Age</th><th>First list</th></tr></thead><tbody>' + ''.join(steps) + '</tbody></table></div>' if steps else ''}
<h2>Similar players as juniors</h2>
<ul class="near">{''.join(f'<li><a href="../{slug(q["name"], q["key"])}/">{esc(q["name"])}</a> <small>{max(x[1] for x in q["pts"])}</small></li>' for q in near)}</ul>
<footer><p>From FIDE's monthly rating lists up to {stamp}. <a href="{esc(report)}&title={esc(re.sub(r'[^A-Za-z0-9]+', '+', 'Data error or removal: ' + name))}" rel="nofollow noopener" target="_blank">Report a mistake, or ask to have this page removed</a>.</p></footer>
</div></body></html>"""
    return head(t, s, url, base + "og.png", "../../assets/",
                '<link rel="stylesheet" href="../../assets/player.css">\n<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>\n" + OPEN.replace("__KEY__", json.dumps(str(key))),
                index=not quiet(p, year)) + body


def write(site: Path, base: str, report: str, log=print) -> int:
    import shutil
    data = site / "data"
    P = [p for p in json.loads((data / "players.json").read_text()) if p["pts"]]
    for p in P:
        p["by"] = birth_year(p)
    E = json.loads((data / "player_eras.json").read_text()) if (data / "player_eras.json").exists() else {}
    last = json.loads((data / "index.json").read_text())[-1]
    cur = json.loads((data / f"{last}.json").read_text())
    year, stamp = int(last[:4]), month(last)
    template = Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    (site / "assets" / "site.css").write_text(shared(template, "")[0], encoding="utf-8")
    (site / "assets" / "player.css").write_text(CSS, encoding="utf-8")
    top = {p["key"]: max(x[1] for x in p["pts"]) for p in P}
    order = sorted(P, key=lambda p: top[p["key"]])
    at = {p["key"]: i for i, p in enumerate(order)}
    out = site / "players"
    shutil.rmtree(out, ignore_errors=True)
    urls = [base, base + "gm-watch/", base + "players/", base + "rapid/", base + "blitz/"]
    for p in P:
        i = at[p["key"]]
        near = sorted((q for q in order[max(0, i - 30):i + 31] if q is not p and q.get("sex") == p.get("sex") and not quiet(q, year)),
                      key=lambda q: abs(top[q["key"]] - top[p["key"]]) + 4 * abs((q.get("by") or 1990) - (p.get("by") or 1990)))[:9]
        rec = [(r[0], r[1]) for r in cur.get("girls_record" if p.get("sex") == "F" else "open_record") or []]
        d = out / slug(p["name"], p["key"])
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page(p, E.get(p["key"], []), rec, near, base, stamp, report, year), encoding="utf-8")
        if not quiet(p, year):
            urls.append(f"{base}players/{slug(p['name'], p['key'])}/")
    P.sort(key=lambda p: unicodedata.normalize("NFKD", p["name"]).lower())
    li = "".join(f'<li><a href="{slug(p["name"], p["key"])}/">{esc(p["name"])}</a> <small>{p.get("by") or ""}</small></li>' for p in P if not quiet(p, year))
    (out / "index.html").write_text(
        head("All players on Prodigy Index", f"{len(P)} chess players with their rating before turning 18 and how they compared with every junior in history.",
             base + "players/", base + "og.png", "../assets/", '<link rel="stylesheet" href="../assets/player.css">\n') +
        f'<body class="pp"><div class="wrap">{_top("../")}<h1 class="pname">All players</h1><p class="lead">Players who were among the best juniors of their time, by first name, with birth year. '
        f'Children under 16 without a master title are found through the search on the front page.</p><ul class="idx">{li}</ul></div></body></html>', encoding="utf-8")
    (site / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
                                      "".join(f"<url><loc>{esc(u)}</loc><lastmod>{last}-01</lastmod></url>\n" for u in urls) + "</urlset>\n", encoding="utf-8")
    (site / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}sitemap.xml\n")
    log(f"player pages: {len(P)}, {len(urls)} addresses in the sitemap")
    return len(P)
