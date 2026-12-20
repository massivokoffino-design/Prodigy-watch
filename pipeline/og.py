"""Share image (1200x630) shown when the site's link is posted on Reddit,
Discord, X and so on: the record line, this month's juniors and the top three."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).with_name("fonts") / "LibreFranklin.ttf"
W, H = 1200, 630
PAPER, INK, BLUE, RED, MUTED, RULE = "#ffffff", "#141a2e", "#1d3fa8", "#d2142d", "#5d6478", "#d9dce4"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def font(size: int, weight: int):
    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_axes([weight])
    except Exception:  # noqa: BLE001 - static font fallback
        pass
    return f


def render(month: dict, out: Path, subtitle: str = "FIDE classical ratings") -> Path:
    S = 2                                           # draw at 2x, then downscale (antialiasing)
    img = Image.new("RGB", (W * S, H * S), PAPER)
    d = ImageDraw.Draw(img)
    y, m = month["date"][:4], int(month["date"][5:7])
    pad = 64 * S
    d.text((pad, 52 * S), "Prodigy Index", font=font(84 * S, 900), fill=INK)
    d.line((pad, 160 * S, W * S - pad, 160 * S), fill=INK, width=5 * S)
    d.text((W * S - pad, 70 * S), f"{MONTHS[m - 1]} {y}", font=font(34 * S, 700), fill=INK, anchor="ra")
    d.text((W * S - pad, 116 * S), subtitle, font=font(24 * S, 400), fill=MUTED, anchor="ra")

    # chart area (left)
    x0, x1, y0, y1 = pad, 760 * S, 205 * S, 560 * S
    rec = [r for r in month.get("open_record", []) if r[0] >= 8]
    dots = [(r["age"], r["rating"], r["rank"]) for r in month.get("open", [])]
    if rec:
        lo_a, hi_a = 8.0, 18.0
        vals = [r[1] for r in rec] + [d_[1] for d_ in dots]
        lo_r, hi_r = (min(vals) // 100) * 100, (max(vals) // 100 + 1) * 100
        X = lambda a: x0 + (a - lo_a) / (hi_a - lo_a) * (x1 - x0)
        Y = lambda r: y1 - (r - lo_r) / (hi_r - lo_r) * (y1 - y0)
        for g in range(int(lo_r), int(hi_r) + 1, 200):
            d.line((x0, Y(g), x1, Y(g)), fill=RULE, width=S)
            d.text((x0 - 10 * S, Y(g)), str(g), font=font(17 * S, 400), fill=MUTED, anchor="rm")
        for a in range(8, 19, 2):
            d.text((X(a), y1 + 12 * S), str(a), font=font(17 * S, 400), fill=MUTED, anchor="ma")
        pts = []
        for i, (a, r, _) in enumerate(rec):
            if pts:
                pts.append((X(a), pts[-1][1]))
            pts.append((X(a), Y(r)))
        pts.append((X(hi_a), pts[-1][1]))
        d.line(pts, fill=RED, width=5 * S, joint="curve")
        for a, r, rk in dots:
            if lo_a <= a <= hi_a:
                rad = (9 if rk == 1 else 6) * S
                d.ellipse((X(a) - rad, Y(r) - rad, X(a) + rad, Y(r) + rad), fill=RED if rk == 1 else BLUE)
        d.text((x0, y1 + 38 * S), "Red: highest rating at each age. Dots: this month's juniors.",
               font=font(18 * S, 400), fill=MUTED)

    # top three (right)
    tx = 820 * S
    d.text((tx, 205 * S), "This month's top", font=font(26 * S, 700), fill=INK)
    yy = 255 * S
    for r in month.get("open", [])[:3]:
        d.text((tx, yy), str(r["rank"]), font=font(46 * S, 800), fill=RED if r["rank"] == 1 else INK)
        name = r["name"] if len(r["name"]) <= 22 else r["name"][:21] + "."
        d.text((tx + 62 * S, yy + 2 * S), name, font=font(25 * S, 700), fill=INK)
        d.text((tx + 62 * S, yy + 34 * S), f"{r['rating']} at age {r['age']:.2f}", font=font(21 * S, 400), fill=MUTED)
        yy += 92 * S
    d.text((tx, 545 * S), "Junior chess players measured", font=font(20 * S, 400), fill=MUTED)
    d.text((tx, 572 * S), "against every player in history", font=font(20 * S, 400), fill=MUTED)

    img = img.resize((W, H), Image.LANCZOS)
    img.save(out)
    return out
