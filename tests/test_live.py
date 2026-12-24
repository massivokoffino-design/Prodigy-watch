import datetime as dt
import json

import numpy as np

from pipeline import live


class FakeLists:
    """November and December ratings of the players used below."""
    R = {("2026-11", 1): (2236, 40), ("2026-12", 1): (2262, 40), ("2026-11", 7): (2383, 20),
         ("2026-11", 8): (2562, 10), ("2026-11", 9): (2454, 20), ("2026-12", 7): (2383, 20)}

    def find(self, kind, month, fid):
        return self.R.get((month, fid))

    def young(self, kind, month):
        return {}


def ms(d):
    return int(dt.datetime.fromisoformat(d + "T10:00+00:00").timestamp() * 1000)


def event(start, end, days):
    games = [dict(round=f"r{i}", id=f"g{i}", name="X", title="", fed="IND", fid=f, rating=2400, color="b",
                  score=s, kind="standard", diff=1) for i, (f, s) in enumerate([(7, .5), (8, .5), (9, 0.0)])]
    return dict(name="T", url="https://lichess.org/broadcast/t/abc", start=start + "T10:00:00+00:00", end=end + "T10:00:00+00:00",
                players={"standard": {"1": [10.0, 3]}}, detail={"1": dict(sig=None, games=games)},
                rounds=[dict(id=f"r{i}", name=f"Round {i}", at=ms(d)) for i, d in enumerate(days)])


def test_change_like_fide():
    assert [live.change(2236, o, s, 40) for o, s in ((2383, .5), (2562, .5), (2454, 0))] == [8.0, 14.8, -8.8]
    assert live.change(2700, 2200, 1, 10) == 0.4 and live.change(2600, 2100, 1, 10) == 0.8


def test_rating_at_the_start_of_the_tournament():
    ev = {"abc": event("2026-11-29", "2026-12-09", ["2026-12-07", "2026-12-08", "2026-12-09"])}
    got = live.by_player(ev, "standard", dt.date(2026, 12, 1), FakeLists())[1]
    assert got["cur"][0]["diff"] == 14.0 and got["cur"][0]["games"][0]["own"] == 2236


def test_league_counts_only_new_games():
    ev = {"abc": event("2026-10-01", "2027-03-01", ["2026-10-10", "2026-11-10", "2026-12-08"])}
    got = live.by_player(ev, "standard", dt.date(2026, 12, 1), FakeLists())[1]
    assert [e["n"] for e in got["cur"]] == [1] and [e["n"] for e in got["late"]] == [1]


def test_chess960_left_out():
    assert live.not_chess("I Torneo Ajedrez Freestyle Toledo")
    assert not live.not_chess("European Rapid & Blitz Chess & Fischer Random Championships 2026 | Rapid")


def test_newcomers_and_ranks(tmp_path):
    f = tmp_path / "live"; f.mkdir()
    kid = lambda rating, rank: dict(name="K", title="", fed="IND", f=0, age=11.0, bk=1, rating=rating, prev=None,
                                    rank={"open": rank}, year={"open": None})
    peaks = {"a": [10.0] * 120 + [11.0], "r": list(range(2200, 2320)) + [2150], "k": list(range(121)), "id": [0] * 120 + [1]}
    base = {"kinds": {"standard": {"v": 2, "month": "2026-12", "kids": {"1": kid(2210, 110)},
                                   "peaks": {"open": peaks, "girls": {"a": [], "r": [], "k": [], "id": []}}}}}
    (f / "live_base.json").write_text(json.dumps(base))
    e = event("2026-12-02", "2026-12-20", ["2026-12-05"] * 3); e.pop("detail"); e["players"]["standard"]["1"] = [50.0, 5]
    (f / "events.json").write_text(json.dumps({"abc": e}))
    assert live.update(f, dt.date(2026, 12, 24), fetch_now=False, lists=FakeLists())
    row = json.loads((f / "live.json").read_text())["kinds"]["standard"]["lists"]["open"][0]
    assert row["live"] == 2260 and row["rank"] == 60 and row["row"]["rank"] == 110
