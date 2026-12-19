"""Prodigy Index command line.

  python run.py sync      download every FIDE list not stored yet (first run: all since 2001)
  python run.py build     compute tables for every month since 2015 and render the site
  python run.py update    sync + build latest month only (what the monthly job runs)
"""
import sys
from pathlib import Path

from pipeline import build, fide, site

ROOT = Path(__file__).parent
DATA, SITE = ROOT / "data", ROOT / "site"


def main(cmd: str):
    if cmd in ("sync", "update"):
        n = fide.sync(DATA)
        print(f"{n} new list(s) downloaded")
    if cmd == "build":
        build.build_all(DATA, SITE)
    if cmd == "update":
        build.build_all(DATA, SITE, only_latest=True)
    if cmd in ("build", "update"):
        print("site written to", site.render(SITE))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "update")
