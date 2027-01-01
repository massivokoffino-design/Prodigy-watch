"""Prodigy Index command line.

  python run.py sync      download every FIDE list not stored yet (first run: all since 2001)
  python run.py build     build the parts of the site whose code or data changed ("build full": all)
  python run.py live [dir] live ratings from Lichess broadcasts (dir/live.json, default .cache/live)
  python run.py exact     fetch missing exact ages for Youngest to each rating (data/exact_dates.json)
  python run.py render    re-render the pages from the tables already in site/ (layout/text changes)
  python run.py update    sync + build
  python run.py history   import FIDE lists 1971-2000 from OlimpBase (once)
  python run.py birthdays refresh exact birthdays from Wikidata
"""
import sys
from pathlib import Path

from pipeline import allplayers, build, countries, exact, extras, fide, forecast, gmwatch, live, news, olimpbase, playerpages, site, titles, wikidata, world, young

from pipeline.parts import Parts

ROOT = Path(__file__).parent
DATA, SITE = ROOT / "data", ROOT / "site"


def build_site(full=False):
    """Build every part whose code or data changed (pipeline/parts.py)."""
    if full:
        for f in ("parts.json", "model.pkl"):
            (ROOT / ".cache" / f).unlink(missing_ok=True)
    parts = Parts(ROOT)
    code = [ROOT / "pipeline" / f for f in ("build.py", "rank.py", "fide.py")]
    fixes = [DATA / f for f in ("birthdays.csv", "birthdays_wikidata.csv", "byear_fix.csv", "history_extra.csv", "exclude.csv", "exclude_rows.csv")]
    LIVE = ROOT / ".cache" / "live"
    cc = SITE / "cc"
    dbs = {}

    def database():                       # loaded once, and only if something needs it
        if "db" not in dbs:
            fide.KIND = "standard"
            build.use_method("chesscom")
            dbs["db"] = build.Database(DATA)
        build.use_method("chesscom")
        return dbs["db"]

    def prepared():
        if "prep" not in dbs:
            db = database()
            if not young.up_to_date(ROOT, max(db.months)):
                try:
                    print("young players:", young.refresh(ROOT, log=lambda *a: None), "ratings")
                except Exception as e:
                    print("young players not refreshed:", e)
            dbs["prep"] = forecast.prepare(db, ROOT)
        return dbs["prep"]

    # Classical. Both pages share the tables (chess.com method, built first into
    # site/cc/); the main page only draws its own record line.
    tables = Parts.of(*code, *fixes, DATA / "lists")
    if parts.stale("classical", tables, cc / "data" / "index.json", SITE / "data" / "index.json"):
        build.use_method("chesscom")
        build.build_all(DATA, cc)
        build.use_method("same-age")
        build.build_all(DATA, SITE, table_from=cc / "data")
        parts.done("classical")

    def single_country(kind, fingerprint, dirs, wd):
        """One file per country and continent, for the country choice on the page, and
        everyone who can be looked up (dirs: the last one gets them). Never stops the site."""
        full, out, pipe = {}, dirs[-1], ROOT / "pipeline"

        def everyone():
            if not full:
                full[0] = countries.database(DATA)
            return full[0]
        fp = Parts.of(fingerprint, pipe / "countries.py", pipe / "ranks.py", pipe / "ranks.c")
        try:
            if parts.stale(f"countries {kind}", Parts.of(fp, pipe / "extras.py", extras.girls_dir(DATA)), out / "countries.json"):
                countries.export(everyone(), out, wd, DATA)
                parts.done(f"countries {kind}")
        except Exception as e:
            print("countries skipped:", kind, e)
        try:
            if parts.stale(f"players {kind}", Parts.of(fp, pipe / "allplayers.py"), out / "search.json"):
                main, line = (allplayers.database(m)(DATA) for m in ("chesscom", "same-age"))
                allplayers.export(everyone(), main, line, dirs, wd)
                parts.done(f"players {kind}")
        except Exception as e:
            print("players skipped:", kind, e)

    def monthly_news(kind, db, fingerprint, out, wd):
        """What changed with each list, shown above the tables. Never stops the site."""
        try:
            if parts.stale(f"news {kind}", Parts.of(fingerprint, ROOT / "pipeline" / "news.py"), out / "news.json"):
                news.export(db(), out, titles=kind == "standard", counts_dir=wd)
                parts.done(f"news {kind}")
        except Exception as e:
            print("news skipped:", kind, e)

    # Rapid and blitz (FIDE lists since Sep 2012).
    for kind in ("rapid", "blitz"):
        fide.KIND = kind
        try:
            if not fide.stored_months(DATA):
                continue
            fp = Parts.of(*code, *fixes, DATA / f"lists_{kind}")
            if parts.stale(kind, fp, SITE / kind / "data" / "index.json"):
                build.use_method("chesscom")
                build.PRE2001_MIN_PEAK = 0
                build.build_all(DATA, SITE / kind)
                build.use_method("same-age")
                build.build_all(DATA, SITE / kind, table_from=SITE / kind / "data")
                parts.done(kind)
            # places in the world, once the full lists are counted (counts.yml)
            counts = DATA / f"world_counts_{kind}.npz"
            wd = DATA if world.ready(DATA) else None
            fw = Parts.of(fp, ROOT / "pipeline" / "world.py", *([counts] if wd else []))
            out = [SITE / kind / "data"]
            kdb = {}

            def kind_db():
                build.use_method("chesscom")
                build.PRE2001_MIN_PEAK = 0
                if not kdb:
                    kdb[0] = build.Database(DATA)
                return kdb[0]
            if parts.stale(f"live base {kind}", Parts.of(fw, live.export_base, live._add_world, live._cutoffs, live.REACH, live.SPARE), LIVE / "live_base.json"):
                live.export_base(kind_db(), SITE / kind, LIVE, kind=kind, data_dir=wd)
                parts.done(f"live base {kind}")
            if parts.stale(f"ages {kind}", fw, out[0] / "ages.json"):
                world.export_ages(kind_db(), out, wd)
                parts.done(f"ages {kind}")
            if parts.stale(f"world rank {kind}", fw, out[0] / "ages.json"):
                if wd:
                    world.export(kind_db(), out, DATA)
                    world.export_milestones(kind_db(), out, DATA)
                    (out[0] / "world" / "index.json").write_text("[]")
                parts.done(f"world rank {kind}")
            single_country(kind, fw, out, wd)
            monthly_news(kind, kind_db, fw, out[0], wd)
        finally:
            fide.KIND = "standard"
    try:
        if {f"{d:%Y-%m}" for d in fide.stored_months(DATA)} - set(world.load(DATA)):
            world.refresh(DATA)
        if extras.missing(DATA):
            extras.refresh(DATA)
    except Exception as e:  # tried again with the next build
        print("world counts skipped:", e)
    if parts.stale("live base standard", Parts.of(tables, live.export_base, live._add_world, live._cutoffs, live.REACH, live.SPARE,
                                                  world.Peaks, DATA / "world_counts.npz"), LIVE / "live_base.json"):
        live.export_base(database(), cc, LIVE, kind="standard", data_dir=DATA)
        parts.done("live base standard")

    # Highest rating at each age, and juniors ranked by their place in the world.
    if parts.stale("ages", Parts.of(tables, world.export_ages, world.add_players, DATA / "world_counts.npz"), SITE / "data" / "ages.json"):
        world.export_ages(database(), [cc / "data", SITE / "data"], DATA)
        parts.done("ages")
    try:
        if parts.stale("world rank", Parts.of(tables, ROOT / "pipeline" / "world.py", DATA / "world_counts.npz"), SITE / "data" / "world" / "index.json"):
            world.export(database(), [cc / "data", SITE / "data"], DATA)
            (SITE / "data" / "world" / "index.json").write_text("[]")
            parts.done("world rank")
    except Exception as e:  # tried again with the next build
        print("world rank skipped:", e)

    single_country("standard", Parts.of(tables, ROOT / "pipeline" / "world.py", DATA / "world_counts.npz"), [cc / "data", SITE / "data"], DATA)

    # Experimental forecasts (GitHub Pages only) and what is worked out with the
    # same model: the chances in "Who could beat it". Never let them stop the site.
    model = Parts.of(tables, ROOT / "pipeline" / "forecast.py", ROOT / "pipeline" / "young.py")
    try:
        if parts.stale("records", Parts.of(model, ROOT / "pipeline" / "exact.py", DATA / "exact_dates.json",
                                             world.export_milestones, world.older, world.everyone, world.SHOWN, world.MOST, world.PLACES, DATA / "young_adults.csv", DATA / "world_counts.npz"),
                       cc / "data" / "milestones.json"):
            exact.enrich(database(), [cc, SITE], DATA)
            world.export_milestones(database(), [cc / "data", SITE / "data"], DATA)
            pr = prepared()
            forecast.add_challenger_chances(pr["S"], pr["tr"], pr["P1"], [cc, SITE])
            parts.done("records")
        # GM Watch: the youngest ever to each title, and who could beat them.
        gm = Parts.of(model, *[ROOT / "pipeline" / f for f in ("gmwatch.py", "titlechance.py")],
                      *[DATA / f for f in ("title_records.csv", "norms_manual.csv", "titles_fide.json", "exact_dates.json") if (DATA / f).exists()])
        if parts.stale("gm watch", gm, SITE / "data" / "gmwatch.json"):
            gmwatch.collect(database(), SITE, DATA, prepared())
            parts.done("gm watch")
        if parts.stale("forecast", model, SITE / "forecast" / "index.json"):
            forecast.build(database(), SITE / "forecast", prepared())
            parts.done("forecast")
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("forecast or records skipped:", e)
    # after the records by world rank, which it reads
    monthly_news("standard", database, Parts.of(tables, ROOT / "pipeline" / "world.py", DATA / "world_counts.npz"),
                 SITE / "data", DATA if world.ready(DATA) else None)
    print("rebuilt:", ", ".join(parts.rebuilt) or "nothing")
    (ROOT / ".cache" / "rebuilt.txt").write_text("\n".join(parts.rebuilt))


def main(cmd: str):
    if cmd == "birthdays":
        wikidata.refresh(DATA)
    if cmd == "history":
        n = olimpbase.import_history(DATA, ROOT / ".cache" / "olimpbase")
        print(f"{n} historical list(s) stored")
    if cmd in ("sync", "update"):
        for kind in ("standard", "rapid", "blitz"):
            fide.KIND = kind
            try:
                n = fide.sync(DATA)
                print(f"{kind}: {n} new list(s) downloaded")
            except SystemExit as e:
                if kind == "standard":
                    raise
                print(f"{kind}: {e}")
        fide.KIND = "standard"
    if cmd in ("build", "update"):
        build_site(full=(len(sys.argv) > 2 and sys.argv[2] == "full"))
        cmd = "render"

    if cmd == "exact":
        # daily: on which day each record was reached (FIDE's game lists, Lichess' database)
        import json
        fide.KIND = "standard"
        build.use_method("chesscom")
        db = build.Database(DATA)
        tmp = ROOT / ".cache" / "milestones"
        tmp.mkdir(parents=True, exist_ok=True)
        build.export_milestones(db, tmp)
        new = exact.collect(db, json.loads((tmp / "milestones.json").read_text()), DATA)
        print("new dates:", new)

    if cmd == "counts":
        # run.py counts standard|rapid|blitz <minutes>: what is kept from the full lists
        fide.KIND = sys.argv[2]
        if fide.KIND == "standard":
            extras.refresh(DATA)
            world.refresh(DATA)
        else:
            world.fill(DATA, float(sys.argv[3]) if len(sys.argv) > 3 else 10)
        fide.KIND = "standard"

    if cmd == "titles":
        # a few times a day: norms and titles from FIDE's register (GM Watch)
        titles.fetch(DATA)

    if cmd == "live":
        # hourly: classical games juniors have played since the list (Lichess broadcasts)
        live.update(Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / ".cache" / "live")

    if cmd == "live-quick":
        # every few minutes while a rapid or blitz tournament is on; exit code 3: nothing is on
        if not live.update(Path(sys.argv[2]), quick=True):
            sys.exit(3)

    if cmd == "render":
        # only the page itself changed (text, layout): reuse the tables built last time
        print("site written to", site.render(SITE, "chesscom"))
        print("site written to", site.render(SITE, "same-age"))
        for kind in ("rapid", "blitz"):
            if (SITE / kind / "data" / "index.json").exists():
                print("site written to", site.render(SITE, kind))
            else:
                print("no", kind, "tables yet:", site.render_placeholder(SITE, kind))
        print("site written to", gmwatch.render(SITE, site.site_url(), site.live_url(), site.report_url()))
        playerpages.write(SITE, site.site_url(), site.report_url())
        if (SITE / "forecast" / "index.json").exists():
            print("site written to", forecast.render(SITE / "forecast"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "update")
