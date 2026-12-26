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


# These look like the entries below, but are real juniors: Samantha Edithso, Islombek
# Sindarov, Nicholas Nip
REAL = {"7111924", "14205475", "2005786"}


def adult_like(key: str, fed: str, exact: bool, pts: list) -> bool:
    """An entry that must have a wrong birth year: rated like a prodigy on the very
    first list, and never better in the many years after. Only when FIDE is the one
    source for the birth year, and only for classical ratings: a real junior's first
    rapid or blitz rating can easily be their best. The 1999 and 2000 lists also gave
    a group of Chinese children ratings that none of them came near later.
    In the main tables such entries hardly matter, but in one country they could take
    the records. Anyone who reached 2400 is kept, as in the main tables."""
    ld, days, first, _ = pts[0]
    age, top = days / 365.25, max(p[2] for p in pts)
    if fide.KIND != "standard" or key in REAL or top >= 2400 or top - first >= 30:
        return False
    limit = next((r for a, r in ((8, 1900), (9, 1950), (10, 2000), (11, 2050), (12, 2120), (13, 2250)) if age < a), None)
    if limit is None or first < limit:
        return False
    if ld.year in (1999, 2000) and fed == "CHN":
        return True
    return ld.year >= 2001 and not exact and pts[-1][1] - days >= 5 * 365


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
    keep, index, dropped = set(), [], []
    ranks: dict[tuple, int] = {}
    for fed, n in now.items():
        if n < MIN_NOW or not fed:
            continue
        players = []
        for k, pts in points[fed].items():
            if adult_like(k, fed, bool(db.meta[k]["bk"]), pts):
                dropped.append(f"{db.meta[k]['name']} ({fed}, {pts[0][2]} at {pts[0][1] / 365.25:.2f})")
                continue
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
    log(f"countries, {fide.KIND}: {len(index)}; left out as adults with a wrong birth year: {'; '.join(dropped) or 'none'}")
