"""The site for one country: every junior who has played for it, on one file.

data/c/NOR.json holds the under-18 rating points of everyone who represented
Norway on a FIDE list, and the page works out the ranks, record lines and record
tables from them (the country part of template.html). A point counts for the
country the player represented on that very list, so a player who has moved counts
for each country with the results from their time there.

Unlike the main tables, players from before 2001 are included even if they never
reached 2400: a single country has few juniors that far back, and without them its
older records would be missing.
"""
import datetime as dt
import json
from collections import Counter, defaultdict
from pathlib import Path

from . import build, fide, world

MIN_NOW = 10                     # active juniors on the newest list for a country to be offered
SAME = {"FRG": "GER", "ROM": "ROU"}     # codes that have changed for the same federation


def month_no(d: dt.date) -> int:
    return (d.year - 1970) * 12 + d.month - 1


def database(data_dir: Path):
    build.use_method("chesscom")
    build.PRE2001_MIN_PEAK, build.KEEP_FEDS = 0, True
    try:
        return build.Database(data_dir)
    finally:
        build.KEEP_FEDS = False


def export(db, out_dir: Path, data_dir: Path | None = None, log=print) -> None:
    """data_dir: with the counts of the full lists, for each point's place in the world."""
    wr = world.world_ranks(data_dir) if data_dir else lambda ld, rating: None
    newest = max(db.months)
    now = Counter()
    points: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for (ld, k, a, rt, sx) in sorted(db.history, key=lambda h: h[0]):
        fed, idle = db.feds.get((ld, k)) or (db.meta[k]["fed"], False)
        fed = SAME.get(fed, fed)
        points[fed][k].append((ld, round(a * 365.25), rt, idle))
        if ld == newest and not idle and rt >= fide.MIN_RATING:
            now[fed] += 1
    to = out_dir / "c"
    to.mkdir(parents=True, exist_ok=True)
    keep, index = set(), []
    ranks: dict[tuple, int] = {}
    for fed, n in now.items():
        if n < MIN_NOW or not fed:
            continue
        players = []
        for k, pts in points[fed].items():
            m, flat, last, shift = db.meta[k], [], 0, []
            born = pts[-1][0].toordinal() - pts[-1][1]
            for i, (ld, days, rt, idle) in enumerate(pts):
                if ld.toordinal() - days != born:         # another birthday on older lists
                    shift += [i, days - (ld.toordinal() - born)]
                if (ld, rt) not in ranks:
                    ranks[ld, rt] = wr(ld, rt) or 0
                # months since the point before, rating (minus: inactive), place in the world
                flat += [month_no(ld) - last, -rt if idle else rt, ranks[ld, rt]]
                last = month_no(ld)
            players.append([k, m["name"], m["title"], m["sex"], int(bool(m["bk"])),
                            born - dt.date(1970, 1, 1).toordinal(), m["id"], flat] + ([shift] if shift else []))
        (to / f"{fed}.json").write_text(json.dumps(players, ensure_ascii=False, separators=(",", ":")))
        keep.add(f"{fed}.json")
        index.append([fed, n, len(players)])
    for f in to.glob("???.json"):
        if f.name not in keep:
            f.unlink()
    (out_dir / "countries.json").write_text(json.dumps(
        {"months": [month_no(d) for d in db.months], "list": sorted(index)}, separators=(",", ":")))
    log(f"countries, {fide.KIND}: {len(index)}")
