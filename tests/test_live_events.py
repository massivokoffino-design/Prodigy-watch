"""Finding every broadcast of an event, not only the one Lichess lists."""
import datetime as dt

from pipeline import live

NOW = dt.datetime(2026, 12, 29, 16, 0, tzinfo=dt.timezone.utc)
MS = lambda d: int(d.timestamp() * 1000)


def lichess(monkeypatch, listed):
    tour = lambda i, name, days=1: dict(id=i, name=name, url="u/" + i, info=dict(fideTC="blitz"), dates=[MS(NOW - dt.timedelta(hours=5)), MS(NOW + dt.timedelta(days=days))])
    tours = {"open": tour("open", "Cup | Blitz | Open"), "women": tour("women", "Cup | Blitz | Women"), "b960": tour("b960", "Cup | Freestyle")}
    asked = []

    def get(path, tries=3, wait=True):
        asked.append(path)
        if path.startswith("/api/broadcast/top"):
            return dict(active=[dict(tour=tours[i], group="Cup") for i in listed], past={})
        i = path.split("/")[-1] if path.startswith("/api") else path.split("/")[2]
        if path.startswith("/api"):
            return dict(tour=tours[i], rounds=[dict(startsAt=MS(NOW - dt.timedelta(hours=5))), dict(startsAt=MS(NOW - dt.timedelta(hours=1)))],
                        group=dict(tours=[dict(id=x, name=t["name"]) for x, t in tours.items()]))
        return [dict(fideId=7, played=10, ratingDiffs=dict(blitz=57))]
    monkeypatch.setattr(live, "_get", get)
    monkeypatch.setattr(live, "_utcnow", lambda: NOW)
    monkeypatch.setattr(live, "extra_ids", lambda: [])
    monkeypatch.setattr(live, "spent", lambda: 0)
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    return asked


SINCE = NOW - dt.timedelta(days=30)
QUIET = lambda *a: None


def test_the_womens_section_is_found_and_followed(monkeypatch):
    lichess(monkeypatch, ["open"])
    got = live.fetch(SINCE, QUIET, {})
    assert set(got) == {"open", "women"} and got["women"]["players"]["blitz"]["7"] == [57.0, 10]
    # no longer listed at all, but still being played
    lichess(monkeypatch, [])
    got["women"]["players"]["blitz"]["7"] = [5.0, 1]
    assert live.fetch(SINCE, QUIET, got)["women"]["players"]["blitz"]["7"] == [57.0, 10]


def test_quick_round(monkeypatch):
    lichess(monkeypatch, ["open"])
    got = live.fetch(SINCE, QUIET, {})
    assert set(live.on_now(got, NOW)) == {"open", "women"}
    assert live.on_now(got, NOW + dt.timedelta(hours=2)) == []
    assert len(live.on_now(got, NOW - dt.timedelta(hours=5.5))) == 2      # ready before the first round
    asked = lichess(monkeypatch, ["open"])
    again = live.fetch(SINCE, QUIET, got, only=["women"])
    assert asked == ["/broadcast/women/players"] and again["women"]["times"] == got["women"]["times"]


def test_parts_with_different_bars_are_one():
    ev = lambda n: dict(name=n, start="2026-12-29T11:02:00+00:00", players={})
    fam = live.families({"a": ev("Champs 2026 Blitz | Stage 1 | Open | Boards 1-30"), "b": ev("Champs 2026 | Blitz | Stage 1 | Open | Boards 31+")})
    assert fam["a"] == ["a", "b"]


def test_games_never_wait_for_the_slow_question(monkeypatch):
    lichess(monkeypatch, ["open"])
    got = live.fetch(SINCE, QUIET, {})
    for e in got.values():
        e.pop("kin_at"); e["players"] = {}
    monkeypatch.setattr(live, "LOOKS", 0)
    again = live.fetch(SINCE, QUIET, got)
    assert all(again[t]["players"]["blitz"]["7"] == [57.0, 10] for t in ("open", "women"))
