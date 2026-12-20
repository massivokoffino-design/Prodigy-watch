"""Exact birthdays from Wikidata for players with a FIDE id.

Wikidata links many titled players to their FIDE id (property P1440) and has
their date of birth (P569). Only dates given to the day are used, and an id
with more than one different date is skipped. The result is written to
data/birthdays_wikidata.csv; entries in data/birthdays.csv always win.

query.wikidata.org is reachable from GitHub's servers; the monthly job runs
`python run.py birthdays` before building.
"""
from __future__ import annotations

import csv
import json
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://query.wikidata.org/sparql"
QUERY = """
SELECT ?fide ?dob WHERE {
  ?p wdt:P1440 ?fide ;
     p:P569/psv:P569 [ wikibase:timeValue ?dob ; wikibase:timePrecision 11 ] .
}
"""
UA = "ProdigyIndex/1.0 (https://github.com/massivokoffino-design/Prodigy-watch)"


def fetch() -> dict[int, str]:
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": QUERY, "format": "json"})
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.load(r)
    dates: dict[int, set] = {}
    for b in data["results"]["bindings"]:
        fide, dob = b["fide"]["value"].strip(), b["dob"]["value"][:10]
        if fide.isdigit() and not dob.startswith("-"):
            dates.setdefault(int(fide), set()).add(dob)
    return {i: next(iter(d)) for i, d in dates.items() if len(d) == 1}


def refresh(data_dir: Path, log=print) -> int:
    births = fetch()
    if len(births) < 1000:            # something went wrong; keep the old file
        raise RuntimeError(f"only {len(births)} birthdays returned")
    path = data_dir / "birthdays_wikidata.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["fide_id", "birthdate"])
        w.writerows(sorted(births.items()))
    log(f"{len(births)} birthdays from Wikidata written to {path.name}")
    return len(births)
