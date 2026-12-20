"""Run: python -m pytest -q   (or python tests/test_all.py)"""
import datetime as dt
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import build, fide, site  # noqa: E402
from pipeline.rank import Point, prodigy_ranks  # noqa: E402


def test_gukesh_example():
    # Aug 2024: Gukesh 2766 at 18.18; Carlsen 2786 and Firouzja 2759 by that age
    pts = [Point("carlsen", 17.9, 2786), Point("carlsen", 16.0, 2690),
           Point("firouzja", 18.1, 2759), Point("gukesh", 17.0, 2720)]
    assert prodigy_ranks(pts, [("gukesh", 18.18, 2766)]) == {"gukesh": 2}


def test_later_ratings_do_not_count_and_ties_share():
    pts = [Point("a", 13.5, 2600), Point("b", 12.0, 2500)]
    r = prodigy_ranks(pts, [("x", 13.0, 2500), ("y", 14.0, 2650)])
    assert r == {"x": 1, "y": 1}      # a's 2600 came after 13.0; tie with b shares 1


def test_own_earlier_peak_not_counted():
    # rank 1 = nobody else has been rated higher at that age, even if the
    # player was higher themselves earlier
    pts = [Point("me", 10.0, 2300), Point("o", 10.5, 2250)]
    assert prodigy_ranks(pts, [("me", 11.0, 2200)]) == {"me": 2}
    assert prodigy_ranks(pts, [("me", 11.0, 2260)]) == {"me": 1}


def _xml_zip(players):
    body = "".join(
        f"<player><fideid>{i}</fideid><name>{n}</name><country>{c}</country><sex>{s}</sex>"
        f"<title>{t}</title><rating>{r}</rating><birthday>{b}</birthday><flag>{fl}</flag></player>"
        for i, n, c, s, t, r, b, fl in players)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("standard.xml", f"<playerslist>{body}</playerslist>")
    return buf.getvalue()


def _txt_zip(players, tag="JAN05"):
    head = f"{'ID_No':<10}{'Name':<33}{'Titl':<5}{'Fed':<5}{tag:<6}{'Games':<6}{'Born':<6}Flag"
    lines = [head] + [f"{i:<10}{n:<33}{t:<5}{c:<5}{r:<6}{'9':<6}{b:<6}{fl}"
                      for i, n, c, s, t, r, b, fl in players]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("jan05frl.txt", "\n".join(lines))
    return buf.getvalue()


def test_txt_parser_old_format():
    rows = fide.parse_zip(_txt_zip([(123, "Polgar, Sofia", "HUN", "F", "WGM", 2450, 1990, "w")]))
    assert rows[0]["fide_id"] == 123 and rows[0]["rating"] == 2450
    assert rows[0]["byear"] == 1990 and rows[0]["sex"] == "F" and rows[0]["fed"] == "HUN"


def test_end_to_end():
    tmp = Path(tempfile.mkdtemp())
    data, out = tmp / "data", tmp / "site"
    (data).mkdir()
    (data / "birthdays.csv").write_text("fide_id,name,birthdate,source\n,Kid Wonder,2015-11-20,test\n")
    months = {
        dt.date(2025, 10, 1): [(1, "Wonder, Kid", "NOR", "M", "", 2300, 2015, ""),
                               (2, "Girl, Strong", "IND", "F", "WIM", 2350, 2013, ""),
                               (3, "Old, Record", "USA", "M", "GM", 2500, 2012, "")],
        dt.date(2026, 9, 1): [(1, "Wonder, Kid", "NOR", "M", "", 2420, 2015, ""),
                              (2, "Girl, Strong", "IND", "F", "WIM", 2380, 2013, ""),
                              (4, "Face, New", "ESP", "M", "", 1900, 2017, "")],
        dt.date(2026, 10, 1): [(1, "Wonder, Kid", "NOR", "M", "IM", 2450, 2015, ""),
                               (2, "Girl, Strong", "IND", "F", "WIM", 2390, 2013, ""),
                               (4, "Face, New", "ESP", "M", "", 1950, 2017, ""),
                               (5, "Inactive, Gone", "FRA", "M", "", 2200, 2014, "i"),
                               (6, "Weak, Too", "GER", "M", "", 1700, 2016, "")],
    }
    for d, players in months.items():
        rows = fide.junior_rows(fide.parse_zip(_xml_zip(players)), d.year)
        fide.save_list(fide.list_path(data, d.year, d.month), rows)
    build.build_all(data, out, log=lambda *_: None)
    res = json.loads((out / "data" / "2026-10.json").read_text())
    names = [r["name"] for r in res["open"]]
    assert "Gone Inactive" not in names and "Too Weak" not in names
    kid = next(r for r in res["open"] if r["name"] == "Kid Wonder")
    assert kid["bday_known"] and kid["age"] == 10.86 and kid["rank"] == 1
    face = next(r for r in res["open"] if r["name"] == "New Face")
    assert face["d_year"] == "new" and face["d_month"] == 0
    assert [r["name"] for r in res["girls"]] == ["Strong Girl"]
    html = site.render(out).read_text()
    assert "Kid Wonder" in html and "__LATEST__" not in html


def test_olimpbase_parser_and_linking():
    from pipeline import olimpbase
    hdr = " pos Player_ID  Name                                  Title Fed  Rtng   +/-  gms   Birthday   Sex  Flag"
    def line(pos, pid, name, t, fed, r, b, sx):
        return f"{pos:>4} {pid:<10} {name:<37} {t:<5} {fed:<4} {r:<6} {'':<5} {'':<5} {b:<10} {sx:<4}"
    old = "<pre>" + "\n".join([hdr, line(55, "", "<a href='x'>Polgar, Judit</a>".replace("<a href='x'>","").replace("</a>",""), "wg", "HUN", 2555, "", "w")]) + "</pre>"
    new = "<pre>" + "\n".join([hdr, line(1, "700070", "Polgar, Judit", "g", "HUN", 2630, "1976-07-23", "w")]) + "</pre>"
    rows = olimpbase.parse_page(old)
    assert rows[0]["rating"] == 2555 and rows[0]["female"] and rows[0]["id"] is None
    rows2 = olimpbase.parse_page(new)
    assert rows2[0]["id"] == 700070 and rows2[0]["birth"] == (dt.date(1976, 7, 23), True)
    tmp = Path(tempfile.mkdtemp()); data = tmp / "data"; cache = tmp / "cache"; cache.mkdir(parents=True); data.mkdir()
    olimpbase.LIST_DATES[:] = [(1989, 1), (1992, 1)]
    (cache / "1989-01.html").write_text(old); (cache / "1992-01.html").write_text(new)
    olimpbase.import_history(data, cache, log=lambda *_: None)
    r = fide.load_list(fide.list_path(data, 1989, 1))[0]
    assert r["fide_id"] == 700070 and r["bdate"] == "1976-07-23" and r["sex"] == "F"
    assert fide.load_list(fide.list_path(data, 1992, 1))[0]["rating"] == 2630  # age 15.4


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)
