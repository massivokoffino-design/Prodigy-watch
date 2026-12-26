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

from . import build, extras, fide, ranks, world

MIN_NOW = 10                     # active juniors on the newest list for a country to be offered
CONTINENT_TOP = 250
CONTINENT = {c: name for name, codes in {
    # FIDE's own division for Israel, Turkey, Cyprus and the Caucasus: they play in Europe
    "EUROPE": "ALB AND ARM AUT AZE BEL BIH BLR BUL CRO CSR CYP CZE DEN ENG ESP EST FAI FIN FRA GCI GDR GEO GER GRE HUN IOM IRL ISL ISR ITA "
              "JCI KOS LAT LIE LTU LUX MDA MKD MLT MNC MNE NED NOR POL POR ROU RUS SCG SCO SLO SMR SRB SUI SVK SWE TCH TUR UKR URS WLS YUG",
    "ASIA": "AFG BAN BHU BRN BRU CAM CHN HKG INA IND IRI IRQ JOR JPN KAZ KGZ KOR KSA KUW LAO LBN MAC MAS MDV MGL MYA NEP OMA PAK PHI PLE "
            "QAT SGP SIN SRI SYR THA TJK TKM TLS TPE UAE UZB VIE YEM",
    "AFRICA": "ALG ANG BDI BEN BOT BUR CAF CGO CHA CIV CMR COD COM CPV DJI EGY ERI ETH GAB GAM GEQ GHA GUI KEN LBA LBR LES MAD MAR MAW "
              "MLI MOZ MRI MTN NAM NGR NIG RSA RWA SEN SEY SLE SOM SSD STP SUD SWZ TAN TOG TUN UGA ZAM ZIM",
    "NAMERICA": "AHO ANT ARU BAH BAR BER BIZ CAN CAY CRC CUB CUR DMA DOM ESA GRN GUA HAI HON ISV IVB JAM LCA MEX NCA PAN PUR SKN TRI TTO USA VIN",
    "SAMERICA": "ARG BOL BRA CHI COL ECU GUY PAR PER SUR URU VEN",
    "OCEANIA": "AUS FIJ GUM NRU NZL PLW PNG SOL TGA VAN"}.items() for c in codes.split()}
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


def fed_of(db, ld, key) -> str:
    fed = (db.feds.get((ld, key)) or (db.meta[key]["fed"],))[0].upper()
    return SAME.get(fed, fed)


def continents(db) -> dict[str, str]:
    """player key -> continent. Players under the FIDE flag, mostly from
    Russia and Belarus, go with the last other federation they played for."""
    own: dict[str, str] = {}
    for (ld, k) in sorted(db.feds, key=lambda x: x[0]):
        c = CONTINENT.get(fed_of(db, ld, k))
        if c:
            own[k] = c
    return own


def girls_below(db, data_dir: Path) -> tuple[list, dict]:
    """(list date, key, age in days, rating, inactive, federation) for the girls rated
    1600 to 1799. People: name and so on for those who never reached 1800 as juniors."""
    out, people = [], {}
    born = {}
    for (ld, k, a, rt, sx) in db.history:
        born[k] = ld.toordinal() - round(a * 365.25)
    low = extras.girls(data_dir)
    last = {str(r["fide_id"]): r for d, r in low}             # the newest birth year counts
    for k, r in last.items():
        if k not in born:
            born[k], known = db.bdays.get(r["fide_id"], r["name"], r["byear"], use_wiki=False)
            born[k] = born[k].toordinal()
            if k not in db.meta:
                people[k] = dict(name=build.display_name(r["name"]), title=r["title"], sex="F", bk=known, id=r["fide_id"], fed=r["fed"])
    for d, r in low:
        k = str(r["fide_id"])
        m = db.meta.get(k)
        if m and m["sex"] != "F":
            continue
        days = d.toordinal() - born[k]
        if not build.MIN_AGE * 365.25 <= days < build.JUNIOR_AGE * 365.25:
            continue
        fed = r["fed"].upper()
        out.append((d, k, days, r["rating"], "i" in r["flag"].lower(), SAME.get(fed, fed)))
    return out, people


def export(db, out_dir: Path, data_dir: Path | None = None, extra_dir: Path | None = None, log=print) -> None:
    """data_dir: with the counts of the full lists, for each point's place in the world.
    extra_dir: with the girls rated 1600 to 1799."""
    wr = world.world_ranks(data_dir) if data_dir else lambda ld, rating: None
    newest = max(db.months)
    low, people = girls_below(db, extra_dir) if extra_dir else ([], {})
    meta = {**people, **db.meta}
    now, home = Counter(), continents(db)
    points: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    rows = [(ld, k, round(a * 365.25), rt, (db.feds.get((ld, k)) or ("", False))[1], fed_of(db, ld, k)) for (ld, k, a, rt, sx) in db.history]
    for (ld, k, days, rt, idle, fed) in sorted(rows + low, key=lambda h: h[0]):
        for group in (fed, CONTINENT.get(fed) or home.get(k)):
            if group:
                points[group][k].append((ld, days, rt, idle))
                if ld == newest and not idle and rt >= fide.MIN_RATING:
                    now[group] += 1
    to = out_dir / "c"
    to.mkdir(parents=True, exist_ok=True)
    keep, index, dropped = set(), [], []
    places: dict[tuple, int] = {}
    for group, n in now.items():
        if n < MIN_NOW:
            continue
        big, players = len(group) > 3, []
        mine = {}
        for k, pts in points[group].items():
            m = meta[k]
            if adult_like(k, m["fed"], bool(m["bk"]), pts):
                if not big:
                    dropped.append(f"{m['name']} ({group}, {pts[0][2]} at {pts[0][1] / 365.25:.2f})")
                continue
            for (ld, _, rt, idle) in pts:
                if (ld, rt) not in places:
                    places[ld, rt] = wr(ld, rt) or 0
            mine[k] = pts
        if big:
            mine = strongest(mine, meta, places)
        for k, pts in mine.items():
            m, flat, last, shift = meta[k], [], 0, []
            born = pts[-1][0].toordinal() - pts[-1][1]
            for i, (ld, days, rt, idle) in enumerate(pts):
                if ld.toordinal() - days != born:         # another birthday on older lists
                    shift += [i, days - (ld.toordinal() - born)]
                # months since the point before, rating (minus: inactive), place in the world
                flat += [month_no(ld) - last, -rt if idle else rt, places[ld, rt]]
                last = month_no(ld)
            row = [k, m["name"], m["title"], m["sex"], int(bool(m["bk"])),
                   born - dt.date(1970, 1, 1).toordinal(), m["id"], flat]
            players.append(row + [shift, m["fed"]] if big else row + ([shift] if shift else []))
        (to / f"{group}.json").write_text(json.dumps(players, ensure_ascii=False, separators=(",", ":")))
        keep.add(f"{group}.json")
        index.append([group, n, len(players)])
    for f in to.glob("*.json"):
        if f.name not in keep:
            f.unlink()
    (out_dir / "countries.json").write_text(json.dumps(
        {"months": [month_no(d) for d in db.months], "list": sorted(index), "of": CONTINENT}, separators=(",", ":")))
    log(f"countries, {fide.KIND}: {len(index)}; {len(people)} girls who were never rated 1800; "
        f"left out as adults with a wrong birth year: {'; '.join(dropped) or 'none'}")


def strongest(mine: dict, meta: dict, places: dict) -> dict:
    """A continent has too many juniors for one file, so only those who once had a rank
    of CONTINENT_TOP or better in their own time. Whoever is ahead of such a player had
    an even better rank themselves, so all ranks down to CONTINENT_TOP stay right."""
    keep = set()
    for value in (lambda ld, rt: rt, lambda ld, rt: -places[ld, rt] if places[ld, rt] else None):
        for girls in (False, True):
            H = [(ld, k, days / 365.25, v, "F" if girls else "M") for k, pts in mine.items() if not girls or meta[k]["sex"] == "F"
                 for (ld, days, rt, _) in pts if (girls or rt >= fide.MIN_RATING) and (v := value(ld, rt)) is not None]
            for h, r in zip(H, ranks.ranks(H, [h[1:2] + h[:1] + h[2:4] for h in H])):
                if r <= CONTINENT_TOP:
                    keep.add(h[1])
    return {k: p for k, p in mine.items() if k in keep}
