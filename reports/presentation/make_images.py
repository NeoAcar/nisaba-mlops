"""Charts and the QR code for the slides, drawn from the committed results.   python reports/presentation/make_images.py"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT, IMG = HERE.parent.parent, HERE / "img"
WATER, INK, MUTED, GREY, WARN = "#1c66b0", "#17201a", "#566057", "#a5aca3", "#c2500f"
font = Path("/mnt/c/Windows/Fonts/segoeui.ttf")
if font.is_file():
    fm.fontManager.addfont(str(font))
    plt.rcParams["font.family"] = "Segoe UI"
plt.rcParams.update({"font.size": 15, "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
                     "axes.edgecolor": "#b9c2b4", "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK})


def style(ax):
    ax.tick_params(length=0)
    ax.grid(axis="y", color="#dfe6da", lw=1)
    ax.set_axisbelow(True)


def scored_forecast(d):
    """One real forecast and what the probe measured afterwards. A typical one: error 0.16, the median of all is 0.17."""
    g = d[d["origin"] == "2025-03-05 05:00:00"].sort_values("horizon")
    t = pd.to_datetime(g["target_time"])
    fig, ax = plt.subplots(figsize=(8.6, 4.5))
    ax.fill_between(t, g["frozen_p10"], g["frozen_p90"], color=WATER, alpha=.16, lw=0)
    ax.plot(t, g["frozen_p50"], color=WATER, lw=3)
    ax.plot(t, g["actual"], "o", color=INK, ms=7)
    ax.annotate("forecast, made two days ahead", (t.iloc[9], g["frozen_p50"].iloc[9]), xytext=(10, 14), textcoords="offset points",
                color=WATER, fontsize=17, ha="center")
    ax.annotate("what the probe measured", (t.iloc[13], g["actual"].iloc[13]), xytext=(-62, -4), textcoords="offset points",
                fontsize=17, ha="right")
    ax.set_ylim(10.6, 12.5)
    ax.set_yticks([11, 11.5, 12, 12.5])
    style(ax)
    ax.set_ylabel("soil moisture (%)", color=MUTED)
    ax.xaxis.set_major_locator(mdates.HourLocator(byhour=(0, 12)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%-d Mar\n%H:%M"))
    fig.tight_layout(pad=.4)
    fig.savefig(IMG / "scored.png", dpi=220, transparent=True)
    print("shown forecast:", len(g), "points, mean abs. error", round((g["actual"] - g["frozen_p50"]).abs().mean(), 3))


def season(d):
    p = json.loads((ROOT / "reports" / "ml" / "season.json").read_text())["policies"]["triggered"]
    d = d.assign(day=pd.to_datetime(d["origin"].str[:10]), model=(d["actual"] - d["triggered_p50"]).abs(), same=(d["actual"] - d["base"]).abs())
    g = d.groupby("day")[["model", "same"]].mean().asfreq("D")
    fig, (ax, low) = plt.subplots(2, 1, figsize=(12.2, 5), sharex=True, gridspec_kw={"height_ratios": [1.15, 1], "hspace": .12})
    ax.plot(g.index, g["same"], color=GREY, lw=2)
    ax.plot(g.index, g["model"], color=WATER, lw=3)
    ax.set_ylim(0, 3.3)
    ax.set_yticks([0, 1, 2, 3])
    ax.set_ylabel("daily error (points)", color=MUTED)
    ax.annotate("if moisture never changed", (pd.Timestamp("2025-03-26"), 1.32), xytext=(0, 9), textcoords="offset points", color=MUTED, ha="center")
    ax.annotate("model in service", (pd.Timestamp("2025-04-05"), .16), xytext=(0, 24), textcoords="offset points", color=WATER, ha="center")
    ax.annotate("soil dries 5.6 points in a day", (pd.Timestamp("2025-04-20 12:00"), 2.75), ha="right", color=MUTED)
    style(ax)
    ax.spines["bottom"].set_visible(False)
    end = pd.Timestamp("2025-04-26")
    for v in p["versions"]:
        y = -v["version"]
        decided = next((pd.Timestamp(e["field_time"]) for e in p["events"] if e["kind"] in ("promoted", "rejected") and e["message"].startswith(f"v{v['version']} ")), None)
        if v["version"] > 1:
            low.plot([pd.Timestamp(v["trained_through"]), decided], [y, y], color=GREY, lw=3, ls=(0, (1.2, 1)))
        if v["serving_from"]:
            a, b = pd.Timestamp(v["serving_from"]), pd.Timestamp(v["serving_until"]) if v["serving_until"] else end
            low.plot([a, b], [y, y], color=WATER, lw=11, solid_capstyle="butt")
        else:
            low.annotate("rejected", (decided, y), xytext=(8, 0) if v["version"] < 10 else (-62, 0), textcoords="offset points", va="center", fontsize=12.5, color=WARN, ha="left" if v["version"] < 10 else "right")
        low.annotate(f"v{v['version']}", (pd.Timestamp("2025-02-28"), y), xytext=(-8, 0), textcoords="offset points", va="center", ha="right", fontsize=12.5, color=INK, annotation_clip=False)
    low.set_yticks([])
    low.set_ylim(-10.7, -.3)
    low.set_xlim(pd.Timestamp("2025-02-28"), end)
    low.tick_params(length=0)
    low.xaxis.set_major_locator(mdates.DayLocator(bymonthday=(1, 8, 15, 22)))
    low.xaxis.set_major_formatter(mdates.DateFormatter("%-d %B"))
    fig.subplots_adjust(left=.075, right=.985, top=.985, bottom=.075)
    fig.savefig(IMG / "season.png", dpi=200, transparent=True)


if __name__ == "__main__":
    IMG.mkdir(exist_ok=True)
    data = pd.read_parquet(ROOT / "data" / "processed" / "season_forecasts.parquet")
    scored_forecast(data)
    season(data)
    try:
        import qrcode
        q = qrcode.QRCode(border=1, box_size=20)
        q.add_data("https://github.com/NeoAcar/nisaba-mlops")
        q.make_image(fill_color=INK, back_color="white").save(IMG / "qr.png")
    except ImportError:
        print("qrcode is not installed, keeping the old code", file=sys.stderr)
