"""Prodigy Index command line.

  python run.py sync      download every FIDE list not stored yet (first run: all since 2001)
  python run.py build     compute tables for every month since 2015 and render the site
  python run.py forecast  rating forecasts for today's juniors (site/forecast/, GitHub Pages only)
  python run.py live [dir] live ratings from Lichess broadcasts (dir/live.json, default .cache/live)
  python run.py exact     fetch missing exact ages for Youngest to each rating (data/exact_dates.json)
  python run.py render    re-render the pages from the tables already in site/ (layout/text changes)
  python run.py update    sync + build latest month only (what the monthly job runs)
  python run.py history   import FIDE lists 1971-2000 from OlimpBase (once)
  python run.py birthdays refresh exact birthdays from Wikidata
"""
import sys
from pathlib import Path

from pipeline import build, exact, fide, forecast, live, olimpbase, site, wikidata, young

ROOT = Path(__file__).parent
DATA, SITE = ROOT / "data", ROOT / "site"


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
        # Both pages share the tables (chess.com method, built first into site/cc/);
        # the main page only draws its own record line (rating held at each age).
        build.use_method("chesscom")
        build.build_all(DATA, SITE / "cc", only_latest=(cmd == "update"))
        print("site written to", site.render(SITE, "chesscom"))
        build.use_method("same-age")
        build.build_all(DATA, SITE, only_latest=(cmd == "update"), table_from=SITE / "cc" / "data")
        print("site written to", site.render(SITE, "same-age"))
        # rapid and blitz (FIDE lists since Sep 2012): chess.com-method tables,
        # record line of rating held at each age
        for kind in ("rapid", "blitz"):
            fide.KIND = kind
            try:
                if not fide.stored_months(DATA):
                    print("no", kind, "lists yet:", site.render_placeholder(SITE, kind))
                    continue
                build.use_method("chesscom")
                build.PRE2001_MIN_PEAK = 0
                build.build_all(DATA, SITE / kind, only_latest=(cmd == "update"))
                build.use_method("same-age")
                build.build_all(DATA, SITE / kind, only_latest=(cmd == "update"),
                                table_from=SITE / kind / "data")
                print("site written to", site.render(SITE, kind))
                try:      # base for the hourly live ratings
                    build.use_method("chesscom")
                    build.PRE2001_MIN_PEAK = 0
                    live.export_base(build.Database(DATA), SITE / kind, ROOT / ".cache" / "live", kind=kind)
                except Exception as e:
                    print("live ratings skipped for", kind, e)
            finally:
                fide.KIND = "standard"


    if cmd in ("build", "update", "forecast"):
        # experimental rating forecasts, GitHub Pages only (left out of the Cloudflare upload)
        try:
            fide.KIND = "standard"
            build.use_method("chesscom")
            db = build.Database(DATA)
            try:      # what the hourly live update needs to re-rank players
                live.export_base(db, SITE / "cc", ROOT / ".cache" / "live", kind="standard")
            except Exception as e:
                print("live ratings skipped:", e)
            try:      # exact ages for "Youngest to each rating" (FIDE's game-by-game pages)
                exact.enrich(db, [SITE / "cc", SITE], DATA)
            except Exception as e:
                print("exact ages skipped:", e)
            try:      # quarterly histories of all young players (from the archive mirror)
                print("young players:", young.refresh(ROOT, log=lambda *a: None), "ratings")
            except Exception as e:
                print("young players not refreshed:", e)
            print("site written to", forecast.build(db, SITE / "forecast", ROOT))
        except Exception as e:                    # never let it stop the main site
            print("forecast skipped:", e)

    if cmd == "exact":
        # daily: exact ages FIDE did not answer for at the monthly build
        fide.KIND = "standard"
        build.use_method("chesscom")
        exact.enrich(build.Database(DATA), [SITE / "cc", SITE], DATA)

    if cmd == "live":
        # hourly: classical games juniors have played since the list (Lichess broadcasts)
        live.update(Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / ".cache" / "live")

    if cmd == "render":
        # only the page itself changed (text, layout): reuse the tables built last time
        print("site written to", site.render(SITE, "chesscom"))
        print("site written to", site.render(SITE, "same-age"))
        for kind in ("rapid", "blitz"):
            if (SITE / kind / "data" / "index.json").exists():
                print("site written to", site.render(SITE, kind))
            else:
                print("no", kind, "tables yet:", site.render_placeholder(SITE, kind))
        if (SITE / "forecast" / "index.json").exists():
            print("site written to", forecast.render(SITE / "forecast"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "update")
