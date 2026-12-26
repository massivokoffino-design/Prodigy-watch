"""Everyone who has ever been a prodigy somewhere, for the search box and Compare.

players.json holds the players of the main tables. Here come all the others who
once had a prodigy rank of 100 or better in their own country or in the world, in
the open or the girls list, on the lists of their own time. There are tens of
thousands of them, so the page fetches a list of names when someone searches
(search.json) and then one small file with the player (p/<number>.json, the number
being the digits of the player's key modulo SHARDS).
"""
import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import build, countries, fide, ranks, world

TOP, SHARDS = 100, 512


def shard(key: str) -> int:
    return int(re.sub(r"\D", "", key) or 0) % SHARDS


def prodigies(db) -> set[str]:
    """Those who had a rank of TOP or better in the country they then played for."""
    by = defaultdict(list)
    for h in db.history:
        by[countries.fed_of(db, h[0], h[1])].append(h)
    out = set()
    for H in [db.history, *by.values()]:
        for girls in (False, True):
            Q = [h for h in H if not girls or h[4] == "F"]
            for h, r in zip(Q, ranks.ranks(H, [(h[1], h[0], h[2], h[3]) for h in Q], girls)):
                if r <= TOP:
                    out.add(h[1])
    return out


def own_line(db, score, girls: bool) -> dict:
    """The record line as it was when each player was that age: the best score anyone
    held at the age, among those who had already been that old. score: per interval of
    db, higher is better, 0 for none. Gives {(key, list date): score}."""
    iv, days = db._intervals(), build.MAX_DAYS + 2
    ok = (score > 0) & (iv["fem"] if girls else True)
    start = np.maximum(iv["start"], 0)
    end = np.minimum(np.minimum(np.maximum(iv["nxt_start"], start + 1), start + build.HOLD_DAYS), days)
    born = iv["ld"] - iv["start"]
    idx = np.nonzero(ok & (start < days))[0]
    idx = idx[np.argsort(born[idx], kind="stable")]
    best, out, i, n = np.zeros(days, np.int64), {}, 0, len(idx)
    B, S, E, V = born[idx].tolist(), start[idx].tolist(), end[idx].tolist(), score[idx].tolist()
    keys, dates, key = iv["keys"], iv["dates"], iv["key"][idx].tolist()
    while i < n:
        j = i
        while j < n and B[j] == B[i]:
            if best[S[j]:E[j]].size and V[j] > best[S[j]:E[j]].min():
                np.maximum(best[S[j]:E[j]], V[j], out=best[S[j]:E[j]])
            j += 1
        for x in range(i, j):
            out[keys[key[x]], dates[idx[x]]] = int(best[S[x]])
        i = j
    return out


def eras(db, line_db, points: dict[str, list], data_dir: Path | None) -> dict[str, list]:
    """points: key -> [(list date, age, rating)]. For each point: the prodigy rank in
    the player's own time (open, girls), the world rank, the rank by world rank (open,
    girls); the same four ranks counted today; then the record line of the player's own
    time, by rating and by world rank (the girls line for girls)."""
    wr = world.world_ranks(data_dir) if data_dir else (lambda ld, r: None)
    H, today = db.history, max(h[0] for h in db.history)
    W = world.world_history(db, wr) if data_dir else []
    flat = [(k, ld, a, rt, wr(ld, rt) or 0) for k, pts in points.items() for (ld, a, rt) in pts]
    fem = {k for k in points if db.meta.get(k, {}).get("sex") == "F" or line_db.meta.get(k, {}).get("sex") == "F"}
    q = [(k, ld, a, rt) for k, ld, a, rt, w in flat]
    qg = [x if x[0] in fem else (*x[:3], None) for x in q]
    qw = [(k, ld, a, -w if w else None) for k, ld, a, rt, w in flat]
    qwg = [x if x[0] in fem else (*x[:3], None) for x in qw]
    col = []
    for day in (None, today):
        col.append([ranks.ranks(H, q, False, day), ranks.ranks(H, qg, True, day),
                    ranks.ranks(W, qw, False, day) if W else [0] * len(q), ranks.ranks(W, qwg, True, day) if W else [0] * len(q)])
    lines = [own_line(line_db, line_db._intervals()["rating"].astype(np.int64), g) for g in (False, True)]
    if W:
        held = world.Held(db, wr).w
        wlines = [own_line(db, np.where(held > 0, 10**7 - held, 0), g) for g in (False, True)]
    out, x = {}, 0
    for k, pts in points.items():
        s, f = slice(x, x + len(pts)), k in fem
        x += len(pts)
        w = [r[4] for r in flat[s]]
        (e, g, we, wg), (ne, ng, nwe, nwg) = [[c[s] for c in cc] for cc in col]
        if not f:
            g = wg = ng = nwg = []
        ln = [lines[f].get((k, ld), 0) for (ld, _, _) in pts]
        wl = [10**7 - v if v else 0 for v in (wlines[f].get((k, ld), 0) for (ld, _, _) in pts)] if W else []
        out[k] = [e, g, w, we, wg, ne, ng, nwe, nwg, ln, wl] if any(w) else [e, g, [], [], [], ne, ng, [], [], ln, []]
    return out


def database(method: str):
    """The database with one of the site's methods, for the kind chosen now."""
    def load(data_dir):
        build.use_method(method)
        if fide.KIND != "standard":
            build.PRE2001_MIN_PEAK = 0
        return build.Database(data_dir)
    return load


def export(everyone, db, line_db, dirs: list[Path], data_dir: Path | None, log=print) -> None:
    """everyone: the database with all players (countries.database); the last of
    dirs gets the extra players too."""
    curves: dict[str, list] = defaultdict(list)
    for (ld, k, a, rt, sx) in sorted(everyone.history, key=lambda h: h[0]):
        curves[k].append((ld, a, rt))
    ages = {(k, f"{ld:%Y-%m}"): (ld, a) for (ld, k, a, rt, sx) in db.history}
    known = {}
    for x in dirs:
        for p in json.loads((x / "players.json").read_text()):
            known[p["key"]] = [(*ages.get((p["key"], m), (dt.date(int(m[:4]), int(m[5:]), 1), a)), rt) for a, rt, m in p["pts"]]
    more = {k: curves[k] for k in sorted(prodigies(everyone) - set(known)) if k in curves}
    E = eras(db, line_db, {**known, **more}, data_dir)
    for x in dirs:
        keys = [p["key"] for p in json.loads((x / "players.json").read_text())]
        (x / "player_eras.json").write_text(json.dumps({k: E[k] for k in keys}, separators=(",", ":")))
    to = dirs[-1] / "p"
    to.mkdir(parents=True, exist_ok=True)
    files, index = defaultdict(dict), []
    for k, pts in more.items():
        m = everyone.meta[k]
        files[shard(k)][k] = [{**m, "key": k, "pts": [[round(a, 2), rt, countries.month_no(ld)] for ld, a, rt in pts]}, E[k]]
        index.append([k, m["name"], m["fed"], int(pts[0][0].year + (pts[0][0].month - 1) / 12 - pts[0][1] + 1e-6), m["title"], max(p[2] for p in pts)])
    for n in range(SHARDS):
        (to / f"{n}.json").write_text(json.dumps(files.get(n, {}), ensure_ascii=False, separators=(",", ":")))
    (dirs[-1] / "search.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")))
    log(f"players, {fide.KIND}: {len(known)} in the tables, {len(more)} more who once had a rank of {TOP} or better")
