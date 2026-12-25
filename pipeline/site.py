"""Render the site. Two versions share the assets:
  site/        ranking method "same-age"  (default)
  site/cc/     ranking method "chesscom"
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")

VARIANTS = {
    "same-age": dict(
        subdir="", assets="assets/", link_same="./", link_cc="cc/",
        lede="Each month, every junior under 18 is compared with the best rating any player in history had "
             "reached by the same age, the way Chess.com's Prodigy Watch counted. Rank 1 means no one else "
             "had ever been rated higher by that age.",
        legend="Highest rating anyone held at that age",
        aside="The red line shows the rating players actually held at each age, so it dips when a record "
              "holder's rating fell. Point at it to see who held the record. The table counts each player's "
              "best rating by that age.",
        rank_note="A junior's current rating is compared with the best rating every other player had reached "
                  "at or before the same age. This follows Chess.com's Prodigy Watch as closely as we could "
                  "reconstruct it. The open list shows ranks 1 to 100; the girls list compares only with past "
                  "female players and shows ranks 1 to 50. Several players can share a rank.",
        data_note="FIDE's monthly lists since 2001, plus players from 1971 to 2000 who reached 2400. Entries "
                  "with impossible birth years in FIDE's data (adults listed as small children) are removed; "
                  "Chess.com seems to have kept some of them, so their ranks for 8 to 10 year olds were a "
                  "little stricter.",
    ),
    "chesscom": dict(
        subdir="cc", assets="../assets/", link_same="../", link_cc="./",
        lede="Each month, every junior under 18 is compared with the best rating any player in history had "
             "reached by the same age, the way Chess.com's Prodigy Watch counted. Rank 1 means no one else "
             "had ever been rated higher by that age.",
        legend="Best rating anyone had reached by that age",
        aside="The red line shows the best rating anyone had reached by each age, so it never goes down. A "
              "dot on it is a record. Point at the line to see who set it.",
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


_RB_NOTE = ('<p class="tcnote"><strong>{label} lists only start in September 2012.</strong> FIDE did not '
            'publish {kind} ratings before then, so "in history" here means since 2012. Players who were '
            'juniors earlier, such as Carlsen or Polgar, have no {kind} rating to compare with, and the '
            'records are weaker than for classical chess.</p>')
for _kind, _label in (("rapid", "Rapid"), ("blitz", "Blitz")):
    VARIANTS[_kind] = dict(
        VARIANTS["same-age"], subdir=_kind, assets="../assets/", link_same="./", link_cc="./",
        tc_note=_RB_NOTE.format(label=_label, kind=_kind),
        data_note=f"FIDE's monthly {_kind} rating lists, published since September 2012. Entries with "
                  "impossible birth years in FIDE's data (adults listed as small children) are removed.",
        rank_note=f"A junior's current {_kind} rating is compared with the best {_kind} rating every other "
                  "player had reached at or before the same age, since FIDE's first rapid and blitz lists in "
                  "2012. The open list shows ranks 1 to 100; the girls list compares only with past female "
                  "players and shows ranks 1 to 50. Several players can share a rank.",
    )
WORLD_NOTE = {
    True: "This makes different times easier to compare, because 2500 was a rarer rating in 1990 than it is today. "
          "It works best above about 2200, since many more club players have ratings now.",
    False: "World ranks start in July 2013 here. Before that, most strong players had no {kind} rating yet, so a "
           "place on the list meant much less.",
}
TC_LABEL = {"rapid": "FIDE rapid ratings", "blitz": "FIDE blitz ratings"}


def _repo() -> str:
    """owner/name of the GitHub repository (Actions sets GITHUB_REPOSITORY)."""
    r = os.environ.get("GITHUB_REPOSITORY", "")
    if not r:
        try:
            url = subprocess.run(["git", "config", "--get", "remote.origin.url"], capture_output=True,
                                 text=True, cwd=Path(__file__).parent).stdout.strip()
            r = url.split("github.com/")[-1].removesuffix(".git") if "github.com/" in url else ""
        except OSError:
            r = ""
    return r


def site_url() -> str:
    """Public address of the site; SITE_URL overrides (e.g. a custom domain)."""
    if os.environ.get("SITE_URL"):
        return os.environ["SITE_URL"].rstrip("/") + "/"
    r = _repo()
    if "/" not in r:
        return ""
    owner, name = r.split("/", 1)
    if name.lower() == f"{owner.lower()}.github.io":
        return f"https://{name.lower()}/"
    return f"https://{owner.lower()}.github.io/{name}/"


def report_url() -> str:
    r = _repo()
    return f"https://github.com/{r}/issues/new?template=data-error.yml" if r else "#"


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def live_url() -> str:
    """Live ratings are kept on the repository's `live` branch (updated hourly)."""
    repo = _repo() or "massivokoffino-design/Prodigy-watch"
    return f"https://raw.githubusercontent.com/{repo}/live/live.json"


def render(site_dir: Path, variant: str = "same-age") -> Path:
    v = VARIANTS[variant]
    page_dir = site_dir / v["subdir"] if v["subdir"] else site_dir
    data = page_dir / "data"
    index = json.loads((data / "index.json").read_text())
    latest = (data / f"{index[-1]}.json").read_text()
    html = TEMPLATE.read_text(encoding="utf-8")
    cur = 'aria-current="page"'
    up = "../" if v["subdir"] else ""
    month = json.loads(latest)
    when = f"{MONTHS[int(month['date'][5:7]) - 1]} {month['date'][:4]}"
    tc = {"rapid": " (rapid)", "blitz": " (blitz)"}.get(variant, "")
    tops = [r["name"] for r in month.get("open", []) if r["rank"] == 1]
    og_title = f"Prodigy Index{tc}: junior chess players against the all-time record at their age"
    og_desc = (f"The world's strongest juniors measured against every player in history at the same age. "
               f"{when}: " + (" and ".join(tops) + (" hold age records." if len(tops) > 1 else " holds an age record.")
                              if tops else "no new age records this month."))
    page_url = site_url() + (v["subdir"] + "/" if v["subdir"] else "")
    try:
        from . import og
        og.render(month, page_dir / "og.png", TC_LABEL.get(variant, "FIDE classical ratings"))
    except Exception as e:  # noqa: BLE001 - the share image is optional
        print("share image skipped:", e)
    kind = variant if variant in ("rapid", "blitz") else "classical"
    for k, val in {
        "__TC_LABEL__": TC_LABEL.get(variant, "FIDE classical ratings"),
        "__OG_TITLE__": og_title, "__OG_DESC__": og_desc, "__PAGE_URL__": page_url,
        "__OG_IMAGE__": page_url + "og.png", "__REPORT_URL__": report_url(), "__LIVE_URL__": live_url(), "__LIVE_KIND__": {"classical": "standard"}.get(kind, kind),
        "__TC_CLASSICAL__": up or "./", "__TC_RAPID__": up + "rapid/", "__TC_BLITZ__": up + "blitz/",
        "__CUR_CLASSICAL__": cur if kind == "classical" else "", "__CUR_RAPID__": cur if kind == "rapid" else "",
        "__CUR_BLITZ__": cur if kind == "blitz" else "",
        "__WORLD_HIDDEN__": "" if any((data / "world").glob("????-??.json")) else "hidden",
        "__KIND_LIST__": "list" if kind == "classical" else f"{kind} list", "__LINE__": "best" if variant == "chesscom" else "held", "__WORLD_NOTE__": WORLD_NOTE[kind == "classical"].format(kind=kind),
        "__TC_NOTE__": v.get("tc_note", ""),
        "__ASSETS__": v["assets"], 
        "__LEDE__": v["lede"], "__LEGEND__": v["legend"], "__ASIDE__": v["aside"],
        "__RANK_NOTE__": v["rank_note"], "__DATA_NOTE__": v["data_note"],
    }.items():
        html = html.replace(k, val)
    html = html.replace("__LATEST__", latest.replace("</", "<\\/"))
    shutil.copytree(TEMPLATE.parent / "assets", site_dir / "assets", dirs_exist_ok=True)
    out = page_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    return out


def render_placeholder(site_dir: Path, variant: str) -> Path:
    """Shown until the first rapid/blitz lists have been downloaded."""
    v = VARIANTS[variant]
    page = site_dir / v["subdir"]
    page.mkdir(parents=True, exist_ok=True)
    label = variant.capitalize()
    out = page / "index.html"
    out.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Prodigy Index: {label}</title>
<style>body{{font:16px/1.5 Arial,sans-serif;max-width:640px;margin:60px auto;padding:0 20px;color:#141a2e}}</style>
</head><body><h1>{label} lists are on their way</h1>
<p>FIDE has published {variant} ratings since September 2012. The site is still downloading those lists
from FIDE, which can take a few days. This page fills in automatically when they are in.</p>
<p><a href="../">Back to the classical lists</a></p></body></html>""", encoding="utf-8")
    return out
