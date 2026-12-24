import datetime as dt

from pipeline import gmwatch, norms, titles


def games(scores, rating=2537, title="GM", feds=("SRB", "HUN", "IND")):
    return [dict(rating=rating, title=title, fed=feds[i % len(feds)], score=s, at=f"2026-10-{i + 4:02d}") for i, s in enumerate(scores)]


def test_points_needed_match_fides_register():
    # Rc and Req. from FIDE's register: (average, games) -> points
    assert norms.needed("GM", 2537) == 5.5 and norms.needed("GM", 2404) == 7
    assert norms.needed("GM", 2395) == 7 and norms.needed("GM", 2483, 10) == 7


def test_norm_level():
    six = games([1, 1, 1, .5, .5, .5, .5, .5, .5])
    assert norms.performance(six) == 2662 and norms.check("GM", six, "FID")[0]
    assert not norms.check("GM", six[:8], "FID")[0]                                    # nine games
    assert not norms.check("GM", games([.5] * 8 + [1]), "FID")[0]                      # 5/9 is not enough
    assert not norms.check("GM", games([1] * 9, 2370), "FID")[0]                       # opponents too weak
    assert not norms.check("GM", games([1, 1, 1] + [.5] * 6, title="IM"), "FID")[0]    # no grandmasters
    assert not norms.check("GM", games([1, 1, 1] + [.5] * 6, feds=("ARG",)), "ARG")[0]  # only own federation


def test_longer_events_can_stop_early():
    assert norms.best("GM", games([1, 1, 1] + [.5] * 6 + [0, 0]), "FID")[0]


def test_ages_like_the_record_lists():
    d = dt.date
    assert gmwatch.ymd(d(2009, 2, 5), d(2021, 6, 30)) == (12, 4, 25)
    assert gmwatch.ymd(d(2015, 2, 4), d(2025, 5, 25)) == (10, 3, 21)
    assert gmwatch.turns(d(2015, 2, 4), (12, 4, 25)) == d(2027, 6, 29)


def test_fides_norm_table():
    cell = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
    page = "<table>" + cell("&nbsp;", "2026-10-04<br>2026-10-14", "Vrnjacka Banja", "SRB", "<a href=#>Super liga Srbije</a>", "TM", 2537, 5.5, 6, 9, 6, 3) + "</table>"
    two = page.replace("<br>", "</td><td>")
    for p in (page, two):
        f = gmwatch.norm_facts(titles.parse_norms(p)[0])
        assert (f["end"], f["fed"], f["event"], f["system"], f["avg"], f["score"], f["games"]) == \
               ("2026-10-14", "SRB", "Super liga Srbije", "TM", 2537, 6, 9)


def test_title_chance():
    from pipeline import titlechance as tc
    f = tc.DEFAULT
    few, many = (tc.norms_chance(k, 0, tc.expected(2480, 2510, .5, "GM", f)) for k in (3, 1))
    assert 0 < few < many < 1                                      # fewer norms missing, better chance
    assert tc.norms_chance(0, 0, 0) == 1 and tc.norms_chance(3, 0, 0) == 0
    assert tc.chance(1, 2480, "GM", 1, f, 1, 0) > tc.chance(1, 2380, "GM", 1, f, 1, 0)
