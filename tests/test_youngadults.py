from pathlib import Path

from pipeline import youngadults as ya
from pipeline.rank import Birthdays


def row(name, rating, byear, fid, **k):
    return dict(fide_id=fid, name=name, fed="NOR", sex="M", rating=rating, byear=byear, bdate="", flag="", title="", **k)


def test_places_and_new_bests_only():
    rows = [row("A, A", 2700, 1990, 1), row("B, B", 2650, 2000, 2), row("C, C", 2650, 1980, 3), dict(row("D, D", 2800, 2000, 4), flag="i")]
    top = ya.ranked(rows)
    assert [(r["name"], r["rank"]) for r in top] == [("A, A", 1), ("B, B", 2), ("C, C", 2)]      # ties share, inactive out
    best, b = {}, Birthdays(Path("no-such-file.csv"))
    assert [r["name"] for r in ya.pick("2020-01", top, best, b)] == ["B, B"]                     # 18 to 24 only
    assert ya.pick("2020-02", top, best, b) == []                                                # not a better place


def test_stored_file_is_sound():
    rows = ya.load(Path("data"))
    assert len(rows) > 10000 and all(1 <= r["rank"] <= ya.PLACE for r in rows)
    assert any(r["name"].startswith("Sindarov, Javokhir") and r["month"] == "2026-02" and r["rank"] == 20 for r in rows)
