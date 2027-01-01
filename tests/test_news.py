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
    assert n["head"]["kind"] == "record" and n["records"][0][5:] == ["open", 2400, 1, 11.0]
    assert [c[5:] for c in n["climbs"]["open"]] == [[19, 2], [70, 40]]          # the climb near the top first
    assert n["fresh"]["open"][0][0] == "3"
    assert [p[0] for p in n["titles"]["named"]] == ["1"]
    assert [p[0] for p in n["left"]] == ["9"]                                  # not the one who only stopped playing
    assert n["gains"][0][5:] == [2300, 2400]
