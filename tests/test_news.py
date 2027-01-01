import datetime as dt

from pipeline import news


def row(k, rank, moved, rating=2400, age=11.0, title=""):
    return dict(fide_id=k, name=f"P{k}", fed="NOR", title=title, age=age, rating=rating, rank=rank, d_month=moved)


def test_month():
    table = dict(open=[row(1, 2, 17), row(2, 40, 30), row(3, 12, "new"), row(4, 5, 1)], girls=[])
    now = {str(r["fide_id"]): r for r in table["open"]}
    now["1"]["title"] = "IM"
    prev = {"1": row(1, 19, 0, 2300), "2": row(2, 70, 0, 2390), "4": row(4, 6, 0, 2400)}
    before = dict(open=[row(9, 8, 0, 2600, 17.99), row(8, 9, 0, 2300, 12.0)])
    ms = dict(open={"2400": [["P1", "NOR", 11.0, 2400, "2027-01", "1"], ["Old", "NOR", 11.5, 2400, "2001-01", "7"]]}, girls={})
    n = news.month_news(dt.date(2027, 1, 1), table, before, now, prev, ms)
    assert n["head"]["kind"] == "record" and n["records"][0][5:] == ["open", 2400, 1, 11.0, "rating"]
    assert [c[5] for c in n["climbs"]["open"]] == [[19, 2], [70, 40]]          # the climb near the top first
    assert n["fresh"][0][0] == "3"
    assert [p[0] for p in n["titles"]["named"]] == ["1"]
    assert [p[0] for p in n["left"]] == ["9"]                                  # not the one who only stopped playing
    assert n["gains"][0][5:] == [2300, 2400]


def test_world_rank():
    table = dict(open=[row(1, 2, 0), row(2, 40, 1)], girls=[])
    world = dict(open=[row(1, 3, 20), row(2, 41, 1)], girls=[])
    now = {str(r["fide_id"]): r for r in table["open"]}
    wm = dict(open={"100": [["P1", "NOR", 11.0, 90, "2027-01", "1"]], "5000": [["P2", "NOR", 11.0, 4000, "2027-01", "2"]]}, girls={})
    n = news.month_news(dt.date(2027, 1, 1), table, None, now, now, dict(open={}, girls={}), world=world, world_ms=wm,
                        first=[("2", 480, 500), ("1", 90, 100)])
    assert [c[5:] for c in n["climbs"]["open"]] == [[[2, 2], [23, 3]]]           # moved by world rank only
    assert [r[5:] for r in n["records"]] == [["open", 100, 1, 11.0, "world"]]    # top 5000 is no news
    assert n["head"]["kind"] == "record"
    assert [f[5:] for f in n["first"]] == [[480, 500]]               # the other is told as a record
