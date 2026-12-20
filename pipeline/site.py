"""Render the site. Two versions share the assets:
  site/        ranking method "same-age"  (default)
  site/cc/     ranking method "chesscom"
"""
import json
import shutil
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")

VARIANTS = {
    "same-age": dict(
        subdir="", assets="assets/", link_same="./", link_cc="cc/",
        lede="Each month, every junior under 18 is compared with the rating every player in history "
             "held at exactly the same age. Rank 1 means no one else has ever been rated higher at that age.",
        legend="Highest rating anyone has held at that age",
        aside="A dot on the red line is a record. The line can dip when a record holder's rating fell. "
              "Point at it to see who held the record.",
        rank_note="A junior's current rating is compared with the rating every other player held at exactly "
                  "the same age, taken from the rating list in force at that moment. Earlier peaks that had "
                  "already been lost do not count. The open list shows ranks 1 to 100; the girls list compares "
                  "only with past female players and shows ranks 1 to 50. Several players can share a rank.",
        data_note="FIDE's monthly lists since 2001 and the historical lists from 1971 to 2000. Entries with "
                  "impossible birth years in FIDE's data (adults listed as small children) are removed.",
    ),
    "chesscom": dict(
        subdir="cc", assets="../assets/", link_same="../", link_cc="./",
        lede="Each month, every junior under 18 is compared with the best rating any player in history had "
             "reached by the same age, the way Chess.com's Prodigy Watch counted. Rank 1 means no one else "
             "had ever been rated higher by that age.",
        legend="Best rating anyone had reached by that age",
        aside="A dot on the red line is a record. Point at the line to see who set the record.",
        rank_note="A junior's current rating is compared with the best rating every other player had reached "
                  "at or before the same age. This version follows Chess.com's Prodigy Watch as closely as we "
                  "could reconstruct it: it matches their last published lists within about four places on "
                  "average. The open list shows ranks 1 to 100; the girls list shows ranks 1 to 50.",
        data_note="FIDE's monthly lists since 2001, plus players from 1971 to 2000 who reached 2400, as "
                  "Chess.com's own database appears to do. Entries with impossible birth years in FIDE's data "
                  "(adults listed as small children) are removed; Chess.com seems to have kept some of them, "
                  "so their ranks for 8 to 10 year olds were a little stricter.",
    ),
}


def render(site_dir: Path, variant: str = "same-age") -> Path:
    v = VARIANTS[variant]
    page_dir = site_dir / v["subdir"] if v["subdir"] else site_dir
    data = page_dir / "data"
    index = json.loads((data / "index.json").read_text())
    latest = (data / f"{index[-1]}.json").read_text()
    html = TEMPLATE.read_text(encoding="utf-8")
    cur = 'aria-current="page"'
    for k, val in {
        "__ASSETS__": v["assets"], "__LINK_SAME__": v["link_same"], "__LINK_CC__": v["link_cc"],
        "__CUR_SAME__": cur if variant == "same-age" else "", "__CUR_CC__": cur if variant == "chesscom" else "",
        "__LEDE__": v["lede"], "__LEGEND__": v["legend"], "__ASIDE__": v["aside"],
        "__RANK_NOTE__": v["rank_note"], "__DATA_NOTE__": v["data_note"],
    }.items():
        html = html.replace(k, val)
    html = html.replace("__LATEST__", latest.replace("</", "<\\/"))
    shutil.copytree(TEMPLATE.parent / "assets", site_dir / "assets", dirs_exist_ok=True)
    out = page_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    return out
