"""Is a tournament result good enough for a title norm?

Checks the parts of FIDE's Title Regulations (B.01, 1.4) that can be seen from
the games: number of games, performance, average rating of the opponents, titles
and federations of the opponents. What cannot be seen (time control, arbiter,
number of rounds a day, whether the event was registered) is left to FIDE, so a
result here is "norm level", never a norm.
"""
from __future__ import annotations

DP = {100: 800, 99: 677, 98: 589, 97: 538, 96: 501, 95: 470, 94: 444, 93: 422, 92: 401, 91: 383, 90: 366, 89: 351, 88: 336,
      87: 322, 86: 309, 85: 296, 84: 284, 83: 273, 82: 262, 81: 251, 80: 240, 79: 230, 78: 220, 77: 211, 76: 202, 75: 193,
      74: 184, 73: 175, 72: 166, 71: 158, 70: 149, 69: 141, 68: 133, 67: 125, 66: 117, 65: 110, 64: 102, 63: 95, 62: 87,
      61: 80, 60: 72, 59: 65, 58: 57, 57: 50, 56: 43, 55: 36, 54: 29, 53: 21, 52: 14, 51: 7, 50: 0}
GAMES = 9
# performance, lowest average of the opponents, floor for one opponent, titles that count, how many of them
RULES = {"GM": (2600, 2380, 2200, {"GM"}, 3), "IM": (2450, 2230, 2050, {"GM", "IM"}, 3),
         "WGM": (2400, 2180, 2000, {"GM", "IM", "WGM"}, 3), "WIM": (2250, 2030, 1850, {"GM", "IM", "WGM", "WIM"}, 3)}
HOLDERS = {"GM", "IM", "FM", "WGM", "WIM", "WFM"}         # CM and WCM do not count
# titles a player no longer needs a norm for
HAS = {"GM": {"GM", "IM", "WGM", "WIM"}, "IM": {"IM", "WGM", "WIM"}, "WGM": {"WGM", "WIM"}, "WIM": {"WIM"}}
RUSSIA = {"RUS", "FID"}


def dp(share: float) -> int:
    p = int(share * 100 + 0.5)
    return DP[p] if p >= 50 else -DP[100 - p]


def average(ratings: list[int], floor: int = 0) -> int:
    """The opponents' average; the lowest one is lifted to the floor if below it."""
    r = sorted(ratings)
    if r and r[0] < floor:
        r[0] = floor
    return int(sum(r) / len(r) + 0.5)


def performance(games: list[dict], floor: int = 0) -> int:
    return average([g["rating"] for g in games], floor) + dp(sum(g["score"] for g in games) / len(games))


def check(title: str, games: list[dict], fed: str = "") -> tuple[bool, list[str]]:
    """games: dicts with rating, title, fed, score. (level reached, what is missing)"""
    need, low, floor, kinds, k = RULES[title]
    n, why = len(games), []
    if n < GAMES:
        return False, [f"{n} of {GAMES} games"]
    s = sum(g["score"] for g in games)
    avg = average([g["rating"] for g in games], floor)
    if avg + dp(s / n) < need or s / n < 0.345:
        why.append(f"performance {avg + dp(s / n)}, {need} needed")
    if avg < low:
        why.append(f"opponents average {avg}, {low} needed")
    want = max(k, -(-n // 3))
    got = sum(g["title"] in kinds for g in games)
    if got < want:
        why.append(f"{got} opponents with a high enough title, {want} needed")
    if 2 * sum(g["title"] in HOLDERS for g in games) < n:
        why.append("fewer than half the opponents hold a title")
    if len({g["fed"] for g in games if g["fed"]} - ({fed} | (RUSSIA if fed in RUSSIA else set()))) < 2:
        why.append("opponents from too few federations")
    return not why, why


def best(title: str, games: list[dict], fed: str = "") -> tuple[bool, list[str], list[dict]]:
    """Also tries what the rules allow in longer events: stopping after any round
    from the ninth, and leaving out wins (1.4.1)."""
    first = None
    for n in range(len(games), GAMES - 1, -1):
        part = games[:n]
        while True:
            ok, why = check(title, part, fed)
            first = first or (ok, why, part)
            if ok:
                return ok, why, part
            wins = [g for g in part if g["score"] == 1]
            if len(part) <= GAMES or not wins:
                break
            out = min(wins, key=lambda g: g["rating"])
            part = [g for g in part if g is not out]
    return first or (False, [f"{len(games)} of {GAMES} games"], games)


def needed(title: str, avg: int, n: int = GAMES) -> float | None:
    """Points needed from n games against opponents averaging avg."""
    for half in range(int(0.7 * n), 2 * n + 1):
        if avg + dp(half / 2 / n) >= RULES[title][0] and half / 2 / n >= 0.345:
            return half / 2
    return None


def seek(title: str, girl: bool) -> list[str]:
    """The titles a player can still win, highest first."""
    have = HAS.get(title, set())
    return [t for t in ("GM", "IM", "WGM", "WIM") if t not in have and (girl or not t.startswith("W"))]


def look(player: dict, event: dict, today: str) -> dict | None:
    """One tournament of one player: level reached, or on the way to it.
    player: title, fed, f; event: name, url, games as in games.json."""
    rows = [g for g in event.get("games") or [] if g[3] and g[4] is not None]
    games = [dict(title=g[1] or "", fed=g[2] or "", rating=g[3], score=g[4], at=(g[8] or "")[:10]) for g in rows]
    if len(games) < 4:
        return None
    games.sort(key=lambda g: g["at"])
    s, n = sum(g["score"] for g in games), len(games)
    base = dict(event=event["name"], url=event["url"], start=games[0]["at"], end=games[-1]["at"], score=s, games=n,
                avg=average([g["rating"] for g in games]), perf=performance(games))
    for t in seek(player["title"], bool(player.get("f"))):
        if n >= GAMES:
            ok, why, part = best(t, games, player["fed"])
            if ok:
                return {**base, "title": t, "level": "reached", "of": len(part)}
        elif games[-1]["at"] >= today:                    # still being played (today = a few days ago)
            need, low, floor, *_ = RULES[t]
            avg = average([g["rating"] for g in games], floor)
            goal = needed(t, avg)
            if goal and avg >= low and avg + dp(s / n) >= need and goal - s <= GAMES - n:
                return {**base, "title": t, "level": "pace", "goal": goal}
    return None


def scan(played: dict, kids: dict, today, old: list | None = None, keep_days=400) -> list[dict]:
    """Every classical tournament of the juniors we follow. Results already found
    are kept after the tournament has left the live ratings."""
    import datetime as dt
    recent = (today - dt.timedelta(days=4)).isoformat()
    out = {}
    for x in old or []:
        if x["level"] == "reached" and x["end"] >= (today - dt.timedelta(days=keep_days)).isoformat():
            out[(x["id"], x["url"])] = x
    for fid, events in played.items():
        k = kids.get(fid)
        if not k:
            continue
        for e in events:
            hit = look(k, e, recent)
            key = (int(fid), e["url"])
            if hit:
                out[key] = {"id": int(fid), "name": k["name"], "fed": k["fed"], "has": k["title"], "f": k.get("f", 0), **hit}
            else:
                out.pop(key, None)                        # a corrected result no longer qualifies
    return sorted(out.values(), key=lambda x: (x["end"], x["perf"]), reverse=True)
