"""A tournament broadcast in two parts that share one player list (World Rapid 2026)."""
import datetime as dt

from pipeline import live


def game(rd, name, score, diff_from=2550, day="2026-12-26"):
    return dict(name=name, title="GM", fid=None, rating=diff_from, color="w", score=score, round=f"Round {rd}", day=day, moves=True, url="")


def store(a, b, na=5, nb=5):
    ev = lambda name, n, gs: dict(name=name, url="", start="2026-12-26T11:00:00+00:00", end="2026-12-28T15:00:00+00:00",
                                  players={"rapid": {"7": [22.0, n]}}, detail={"7": dict(sig=[None, [22.0, n], None], games=gs)})
    return {"A": ev("Cup | Rapid | Open | Boards 1-30", na, a), "B": ev("Cup | Rapid | Open | Boards 31+", nb, b)}


KIDS = {"7": dict(rating=2386, prev=2386, age=11.8)}


def cur(s):
    return live.by_player(s, "rapid", dt.date(2026, 12, 1), None, KIDS)[7]["cur"]


def test_family():
    assert live.family("X | Rapid | Open | Boards 1-30") == live.family("X | Rapid | Open | Boards 31+") == "X | Rapid | Open"
    assert live.family("Board Games Cup 2026") == "Board Games Cup 2026"


def test_parts_become_one_and_nothing_is_counted_twice():
    e, = cur(store([game(5, "E", .5)], [game(1, "A", 1), game(2, "B", 0, day="2026-12-17"), game(3, "C", 1), game(4, "D", 1)]))
    assert e["n"] == 5 and [g["round"][-1] for g in e["games"]] == list("12345")
    assert e["games"][1]["at"] == "2026-12-26" and e["name"] == "Cup | Rapid | Open"
    e, = cur(store([], [game(1, "A", 1), game(2, "B", 0)]))      # only on the lower boards
    assert e["n"] == 2
    e, = cur(store([], []))                                      # no games yet: the total, once
    assert e["n"] == 5 and e["diff"] == 22


def test_missing_games_are_asked_for_again(monkeypatch):
    asked = []
    monkeypatch.setattr(live, "_pgn", lambda t: asked.append(t))
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    want = {("A", "7"): 1, ("B", "7"): 1}
    now = dt.datetime.now(dt.timezone.utc)
    full, part = store([game(5, "E", 1)], [game(i, str(i), 1) for i in range(1, 5)]), store([], [game(1, "A", 1)])
    for s in (full, part):
        for e in s.values():
            e["end"] = now.isoformat()
    live.details(full, want, lambda *a: None)
    assert asked == []
    live.details(part, want, lambda *a: None)
    assert sorted(asked) == ["A", "B"]


def test_rapid_and_blitz_with_one_total():
    s = store([game(i, str(i), 1) for i in range(1, 11)], [], 20, 20)
    del s["B"]
    s["A"].update(name="Memorial 2026 | Blitz", players={"rapid": {"7": [13.0, 20]}, "blitz": {"7": [16.0, 20]}})
    s["A"]["detail"]["7"]["sig"] = [None, [13.0, 20], [16.0, 20]]
    e, = live.by_player(s, "rapid", dt.date(2026, 12, 1), None, KIDS)[7]["cur"]
    assert (e["n"], e["diff"], e["games"]) == (10, 13.0, None)
    e, = live.by_player(s, "blitz", dt.date(2026, 12, 1), None, KIDS)[7]["cur"]
    assert e["n"] == 10 and len(e["games"]) == 10
