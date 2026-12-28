"""Draw the two figures of the final report from the committed results.

    python reports/final/make_figures.py     # needs `dvc repro` output for season.pdf
Writes season.pdf and graphical_abstract.svg (print the SVG to graphical_abstract.pdf with a browser).
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BLUE, INK, MUTED, GRID = "#257de0", "#191919", "#666666", "#e7e7e7"


def season() -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import pandas as pd

    plt.rcParams.update({"font.family": "STIXGeneral", "font.size": 8, "pdf.fonttype": 42})
    d = pd.read_parquet(ROOT / "data" / "processed" / "season_forecasts.parquet")
    d["day"] = pd.to_datetime(d["origin"].str[:10])
    g = d.assign(model=(d["actual"] - d["triggered_p50"]).abs(), same=(d["actual"] - d["base"]).abs()) \
        .groupby("day")[["model", "same"]].mean().asfreq("D")
    versions = json.loads((ROOT / "reports" / "ml" / "season.json").read_text())["policies"]["triggered"]["versions"]
    events = json.loads((ROOT / "reports" / "ml" / "season.json").read_text())["policies"]["triggered"]["events"]

    fig, ax = plt.subplots(figsize=(5.5, 1.62))
    ax.plot(g.index, g["same"], color="#a8a69c", lw=1.3)
    ax.plot(g.index, g["model"], color=BLUE, lw=1.6)
    ax.set_yscale("log")
    ax.set_ylim(0.02, 9)
    ax.set_yticks([0.03, 0.1, 0.3, 1, 3], ["0.03", "0.1", "0.3", "1", "3"])
    ax.minorticks_off()
    for v in versions:
        if v["serving_from"]:
            t = pd.Timestamp(v["serving_from"])
            ax.axvline(t, ymax=0.86, color=INK, lw=0.7, ls=(0, (2, 2)))
            ax.text(t, 4.1, f" v{v['version']} live", fontsize=7, color=INK, va="bottom")
    rejected = [pd.Timestamp(e["field_time"]) for e in events if e["kind"] == "rejected"]
    ax.plot(rejected, [0.028] * len(rejected), ls="", marker="x", ms=4, mew=1.1, color=INK)
    ax.annotate("moisture stays the same", (pd.Timestamp("2025-04-05"), 0.5), fontsize=7.5, color=MUTED, ha="center")
    ax.annotate("model in service", (pd.Timestamp("2025-04-07"), 0.058), fontsize=7.5, color=BLUE, ha="center")
    ax.annotate("soil dries 5.6 points\nwithin a day", (pd.Timestamp("2025-04-19"), 1.55), fontsize=7, color=MUTED,
                ha="right", va="center", linespacing=0.95)
    ax.set_ylabel("mean abs. error (points)", fontsize=7.5)
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.SA, interval=1))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%-d %b"))
    ax.set_xlim(pd.Timestamp("2025-02-28"), pd.Timestamp("2025-04-26 12:00"))
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, colors=MUTED, labelsize=7)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#b9b7ae")
    fig.tight_layout(pad=0.2)
    fig.savefig(HERE / "season.pdf")
    fig.savefig("/tmp/season_preview.png", dpi=220)


# ------------------------------------------------------------------ graphical abstract (plain SVG)

def plant(x: float, y: float, s: float, healthy: bool, seed: int) -> str:
    rnd = random.Random(seed)
    leaf, stem = ("#4f8f3f", "#3c6e31") if healthy else ("#b3a25a", "#8d8046")
    droop = 0 if healthy else 10
    out = [f'<path d="M{x},{y} q{2*s},{-14*s} 0,{-30*s}" stroke="{stem}" stroke-width="{2.6*s}" fill="none" stroke-linecap="round"/>']
    for i, (dx, dy) in enumerate(((-11, -12), (11, -15), (-9, -23), (9, -26), (0, -33))):
        angle = (-28 if dx < 0 else 28 if dx > 0 else 0) + (droop * (3 if dx > 0 else -3) if not healthy else 0)
        out.append(f'<ellipse cx="{x+dx*s}" cy="{y+(dy+(droop*.55 if dx else 0))*s}" rx="{9.5*s}" ry="{5.2*s}" fill="{leaf}" '
                   f'transform="rotate({angle} {x+dx*s} {y+dy*s})"/>')
    if healthy:
        for dx, dy in ((-6, -10), (6, -19), (-4, -28)):
            c = rnd.choice(["#d8432f", "#d8432f", "#e8912d"])
            out.append(f'<circle cx="{x+dx*s}" cy="{y+dy*s}" r="{3.9*s}" fill="{c}"/>')
    return "".join(out)


def row(x0: float, x1: float, y: float, state: str, seed: int, n: int = 5, s: float = 1.0) -> str:
    soil = {"dry": "#d9b98a", "ok": "#8a6443", "wet": "#5f4632"}[state]
    out = [f'<rect x="{x0}" y="{y-5}" width="{x1-x0}" height="15" rx="7" fill="{soil}"/>']
    if state == "dry":
        for i in range(9):
            x = x0 + 14 + i * (x1 - x0 - 28) / 8
            out.append(f'<path d="M{x},{y-3} l4,5 l-3,4 l3,3" stroke="#a58354" stroke-width="1.3" fill="none"/>')
    for i in range(n):
        x = x0 + (i + 0.5) * (x1 - x0) / n
        out.append(plant(x, y - 3, s, state != "dry", seed * 10 + i))
    return "".join(out)


def text(x, y, t, size=15, color="#191919", anchor="middle", weight=400, extra="") -> str:
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
            f'font-weight="{weight}" {extra}>{t}</text>')


def farmer(x: float, y: float) -> str:
    return (f'<g transform="translate({x} {y})">'
            '<path d="M-17,0 L-14,-46 Q0,-58 14,-46 L17,0 Z" fill="#3f6ea8"/>'
            '<rect x="-12" y="-2" width="9" height="24" rx="3" fill="#39434d"/><rect x="3" y="-2" width="9" height="24" rx="3" fill="#39434d"/>'
            '<circle cx="0" cy="-66" r="12" fill="#e0ac84"/>'
            '<ellipse cx="0" cy="-74" rx="23" ry="5" fill="#d9b45b"/><path d="M-12,-75 Q0,-94 12,-75 Z" fill="#d9b45b"/>'
            '<path d="M13,-43 Q27,-36 20,-60" stroke="#e0ac84" stroke-width="6" fill="none" stroke-linecap="round"/></g>')


def graphical_abstract() -> None:
    W, H = 1200, 372
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Liberation Sans, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
    # scene 1: the question
    o.append('<rect x="8" y="8" width="372" height="262" rx="16" fill="#f8f1e4"/>')
    o.append('<circle cx="338" cy="50" r="19" fill="#f2b632"/>')
    o.append(text(28, 40, "08:00", 19, weight=700, anchor="start"))
    o.append(text(28, 62, "Which row needs water first?", 17, "#5a5850", anchor="start"))
    for i, st in enumerate(("ok", "dry", "ok")):
        o.append(row(104, 366, 126 + i * 57, st, i + 1))
    o.append(farmer(58, 222))
    o.append(text(58, 118, "?", 34, "#b5482f", weight=700))
    # scene 2: the warning
    o.append('<rect x="414" y="8" width="372" height="262" rx="16" fill="#eaf1fa"/>')
    o.append('<rect x="452" y="24" width="296" height="230" rx="20" fill="#26303a"/><rect x="462" y="34" width="276" height="210" rx="12" fill="#ffffff"/>')
    o.append(text(478, 62, "Row 7", 20, weight=700, anchor="start"))
    o.append(text(478, 84, "too dry at about 11:00 if not watered", 14, "#b5482f", anchor="start", weight=700))
    o.append('<line x1="478" y1="184" x2="722" y2="184" stroke="#b5482f" stroke-width="2" stroke-dasharray="7 5"/>')
    o.append(text(722, 178, "review level", 12.5, "#b5482f", anchor="end"))
    pts = [(478 + 244 * t, 118 + 66 * (1 - math.exp(-2.4 * t)) / (1 - math.exp(-2.4 * .56)) if t < .56 else 184 + (t - .56) * 56) for t in [i / 40 for i in range(41)]]
    up = " ".join(f"{x:.1f},{y - 3 - 20 * (x - 478) / 244:.1f}" for x, y in pts)
    dn = " ".join(f"{x:.1f},{y + 3 + 20 * (x - 478) / 244:.1f}" for x, y in reversed(pts))
    o.append(f'<polygon points="{up} {dn}" fill="#257de0" opacity=".18"/>')
    o.append('<polyline points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '" fill="none" stroke="#257de0" stroke-width="4" stroke-linecap="round"/>')
    cx = 478 + 244 * .56
    o.append(f'<circle cx="{cx}" cy="184" r="7" fill="#b5482f" stroke="#fff" stroke-width="2.5"/>')
    o.append(text(480, 232, "08:00", 12.5, "#666666", anchor="start") + text(cx, 232, "11:00", 12.5, "#191919", weight=700))
    # scene 3: the outcome
    o.append('<rect x="820" y="8" width="372" height="262" rx="16" fill="#eaf3e4"/>')
    o.append(text(840, 40, "10:00", 19, weight=700, anchor="start"))
    o.append(text(840, 62, "Row 7 is watered in time", 17, "#5a5850", anchor="start"))
    for i, st in enumerate(("ok", "wet", "ok")):
        o.append(row(838, 1174, 126 + i * 57, st, i + 5, n=6))
    for x in (894, 950, 1006, 1062, 1118):
        o.append(f'<path d="M{x},152 q6,9 0,13 q-6,-4 0,-13" fill="#257de0"/>')
    # arrows between scenes
    for x in (384, 790):
        o.append(f'<path d="M{x},139 h16 v-9 l14,16 l-14,16 v-9 h-16 z" fill="#8a887e"/>')
    # shield band: what never reaches the grower
    o.append('<rect x="8" y="286" width="1184" height="78" rx="16" fill="#26303a"/>')
    o.append('<path d="M600,294 l27,9 v20 q0,21 -27,33 q-27,-12 -27,-33 v-20 z" fill="#f2b632"/><path d="M588,324 l9,10 l17,-20" stroke="#26303a" stroke-width="5.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    def stop(x):
        return f'<circle cx="{x}" cy="325" r="15" fill="none" stroke="#f08a72" stroke-width="4"/><line x1="{x-10}" y1="335" x2="{x+10}" y2="315" stroke="#f08a72" stroke-width="4"/>'
    o.append(stop(44) + text(72, 320, "Broken sensor data", 18, "#ffffff", "start", 700) + text(72, 342, "stops the forecast instead of teaching the model", 14.5, "#d5d9dd", "start"))
    o.append(stop(672) + text(700, 320, "A new model that is not better", 18, "#ffffff", "start", 700) + text(700, 342, "stays in the shadow: 12 of 16 were turned away", 14.5, "#d5d9dd", "start"))
    o.append("</svg>")
    (HERE / "graphical_abstract.svg").write_text("\n".join(o), encoding="utf-8")


if __name__ == "__main__":
    graphical_abstract()
    season()
