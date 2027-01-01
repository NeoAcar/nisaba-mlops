"""Build the final presentation.   python reports/presentation/build_slides.py   (needs python-pptx)

10 minutes of talk (12 slides), 5 minutes of demo, backup slides for the questions.
Speaker notes carry the script and the time each slide may take.
"""
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

HERE = Path(__file__).resolve().parent
IMG, FINAL = HERE / "img", HERE.parent / "final"
HEAD, BODY = "Bahnschrift SemiBold", "Segoe UI"
C = {k: RGBColor.from_string(v) for k, v in dict(ink="17201A", muted="566057", frame="E4EBE0", tone="F1F5EE", white="FFFFFF",
     water="1C66B0", soft="D5E5F3", grey="B4BFB0", ripe="CF2413", warn="C2500F", peach="FDEBDD", line="C3CDBD").items()}
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
L, W = .75, 11.83   # one left edge and one text width for every slide
clock = 0


def slide(bg="white", notes="", seconds=0):
    global clock
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = C[bg]
    clock += seconds
    head = f"[{seconds} s, ends at {clock // 60}:{clock % 60:02d}]\n\n" if seconds else ""
    s.notes_slide.notes_text_frame.text = head + notes.strip()
    return s


def text(s, x, y, w, h, runs, size=20, color="ink", font=BODY, bold=False, align=None, anchor=None, gap=0, line=None):
    """runs: a string, or a list of paragraphs; a paragraph is a string or a list of (text, colour, bold) parts."""
    box = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = {None: MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}[anchor]
    for i, para in enumerate([runs] if isinstance(runs, str) else runs):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = {None: PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[align]
        p.space_after = Pt(gap)
        if line:
            p.line_spacing = line
        for part in [(para, color, bold)] if isinstance(para, str) else para:
            r = p.add_run()
            r.text = part[0]
            r.font.size, r.font.name, r.font.bold = Pt(size), font, part[2] if len(part) > 2 else False
            r.font.color.rgb = C[part[1]]
    return box


def title(s, words, color="ink", w=W, size=36):
    b = text(s, L, .58, w, 1.2, words, size=size, color=color, font=HEAD, line=.95)
    b.name = "Title"
    return b


def rect(s, x, y, w, h, fill, shape=MSO_SHAPE.RECTANGLE, line=None, words=None, size=18, color="ink", font=BODY, radius=None):
    r = s.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if fill is None:
        r.fill.background()
    else:
        r.fill.solid()
        r.fill.fore_color.rgb = C[fill]
    if line:
        r.line.color.rgb, r.line.width = C[line], Pt(1.5)
    else:
        r.line.fill.background()
    if radius is not None:
        r.adjustments[0] = radius
    r.shadow.inherit = False
    if words:
        tf = r.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(.08)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        for i, t in enumerate(words.split("\n")):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = PP_ALIGN.CENTER
            u = p.add_run()
            u.text, u.font.size, u.font.name = t, Pt(size), font
            u.font.color.rgb = C[color]
    return r


def arrow(s, x1, y1, x2, y2, color="muted", width=2.25):
    c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb, c.line.width = C[color], Pt(width)
    c.line._get_or_add_ln().append(c.line._ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))
    return c


def picture(s, path, x, y, w=None, h=None, alt=""):
    p = s.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w) if w else None, Inches(h) if h else None)
    p._element.nvPicPr.cNvPr.set("descr", alt)
    return p


def number(s, x, y, w, big, small, color="ink", size=54):
    text(s, x, y, w, 1, big, size=size, color=color, font=HEAD)
    text(s, x, y + size / 72 * 1.28, w, 1.4, small, size=19, color="muted")


# ------------------------------------------------------------------ 1 title
s = slide(seconds=25, notes="""
Good morning. We are Vefa, Emin and Kerem, and this is Nisaba: smart monitoring for a tomato field.
It brings everything about the field together in one place, and it checks its own model after release.
This picture is not a drawing. It is our live field page.
""")
picture(s, IMG / "hero.jpg", 0, 0, w=13.333, alt="The 3D field of Nisaba at sunrise")
text(s, L, .55, 8, 1.2, "Nisaba", size=72, font=HEAD).name = "Title"
text(s, L, 1.78, 8.6, 1, "Smart monitoring for a tomato field,\nwith a model that is checked after release".split("\n"), size=24)
text(s, 8.2, .78, 4.4, 1.2, ["Abdullah Vefa Yankın", "Emin Acar", "Mustafa Kerem Bulut", [("YZV 448E MLOps", "muted")]], size=17, align="r")

# ------------------------------------------------------------------ 2 problem
s = slide(seconds=45, notes="""
A grower's information is scattered: a soil sensor, a weather app, a few photos, and a lot of memory.
Nisaba puts it on one map of the field, row by row.
It forecasts soil moisture and plans the watering. It counts fruit and checks leaves from photos. It estimates the harvest, and an assistant answers questions from the records.
The photo and language models are ready-made. The moisture model is ours, so we built the full MLOps cycle around it. That is our main topic today.
""")
title(s, "Everything about the field, on one map")
ROWS = [("Soil moisture", "Forecast for the next 48 hours", "our own model"), ("Watering", "The latest time to water each row", "from the forecast"),
        ("Fruit", "Counted and graded for ripeness from photos", "pretrained model"), ("Leaves", "First check for disease from photos", "pretrained model"),
        ("Harvest and season", "Estimated harvest, water and crop per row", "from the records"), ("Assistant", "Answers questions from the records", "pretrained model")]
rect(s, L - .25, 1.68, W + .5, .8, "soft")
for i, (what, does, source) in enumerate(ROWS):
    y, c = 1.68 + i * .8, "water" if i == 0 else "ink"
    text(s, L, y, 3.2, .8, what, size=24, color=c, font=HEAD, anchor="middle")
    text(s, L + 3.3, y, 6, .8, does, size=20, anchor="middle")
    text(s, L + 9.2, y, 2.63, .8, source, size=18, color="water" if i == 0 else "muted", align="r", anchor="middle")

# ------------------------------------------------------------------ 3 product
s = slide("frame", seconds=35, notes="""
[Click the video, it runs 16 seconds.]
This is the grower's screen. We play the forecast, the sun moves, and the soil dries as our model expects.
Nisaba says: row 7 will be too dry at eleven, if nobody waters. The grower still has time to act.
So the model has one job: soil moisture for the next 48 hours, if nobody waters.
But how do we keep this warning reliable after release?
""")
title(s, "The field dries on screen before it dries outside")
if (IMG / "play.mp4").is_file():
    m = s.shapes.add_movie(str(IMG / "play.mp4"), Inches(1.7), Inches(1.45), Inches(9.93), Inches(5.586), poster_frame_image=str(IMG / "play.jpg"), mime_type="video/mp4")
    m._element.nvPicPr.cNvPr.set("descr", "Video: the 48 hour forecast played on the 3D field")

# ------------------------------------------------------------------ 4 labels
s = slide(seconds=50, notes="""
Most models in production have a label problem. We are lucky: the sensor gives us the answer.
The line is one real forecast from the 5th of March. The dots are what the sensor measured later.
So every forecast gets a score within 48 hours, for free.
But free labels have a bias. If somebody waters, or it rains, our question has no answer, so we give no label. That is 11 percent of the forecasts.
The data is EcoIrrigate: two farms in Kolkata, 21 thousand readings. We replay it as if it were live.
""")
title(s, "The sensor grades every forecast for free")
picture(s, IMG / "scored.png", .55, 1.65, w=7.75, alt="A real 48 hour forecast with its range, and the probe readings that followed")
number(s, 9.0, 1.55, 3.7, "48 h", "until the truth is in, no labelling by hand", size=46)
number(s, 9.0, 3.35, 3.7, "11 %", "of forecasts get no label: somebody watered or it rained", size=46)
number(s, 9.0, 5.15, 3.7, "21,312", "readings from two farms, every 15 minutes, replayed as live", size=46)

# ------------------------------------------------------------------ 5 leak
s = slide("tone", seconds=45, notes="""
Then we found a data leak, in our own product.
The limit for "too dry" was calculated from the whole sensor file. But the whole file includes the future.
With it, the map said: row 7 is dry. With only past data, row 7 is not dry yet. It gets there at eleven.
The honest version is also more useful, because the grower can still act.
We fixed it, and wrote a test so it cannot come back.
Now Emin will show the model, and what happens after release.
""")
title(s, "Our own product was reading the future")
for x, fill, lab, big, val, why, col in ((L, "peach", "Before", "“Row 7 is dry”", "Limit 9.82 %", "from the whole sensor file, including readings that had not happened yet", "warn"),
                                         (L + 6.05, "soft", "After", "“Row 7 dries out at 11:00”", "Limit 9.57 %", "from the past only. A test now fails if the future gets in", "water")):
    rect(s, x, 1.75, 5.78, 4.1, fill)
    text(s, x + .4, 2.05, 5, .5, lab, size=20, color=col)
    text(s, x + .4, 2.55, 5.1, 1.2, big, size=32, font=HEAD, line=.95)
    text(s, x + .4, 3.95, 5, .5, val, size=24, font=HEAD, color=col)
    text(s, x + .4, 4.5, 4.9, 1.2, why, size=20)
text(s, L, 6.2, W, .6, "The honest number gave the more useful message: a warning that comes in time.", size=22)

# ------------------------------------------------------------------ 6 result
s = slide(seconds=45, notes="""
Thank you. We started with the simplest ideas: moisture stays the same, or it keeps drying like yesterday.
Then Chronos-2, a large pretrained model of 478 megabytes. And we trained our own small model: boosted trees, 55 kilobytes.
We tested on eight weeks after the model was chosen. Our error is 25 percent lower than "no change".
Against Chronos-2 we look 19 percent better, but the uncertainty is large, so we do not claim to beat it.
We claim that a model about 8,700 times smaller is enough.
""")
title(s, "A 55 KB model is enough")
cd = CategoryChartData()
cd.categories = ["Yesterday’s drying rate", "Moisture stays the same", "Chronos-2, pretrained, 478 MB", "Ours, 55 KB"][::-1]
cd.add_series("Mean absolute error, points of soil moisture", (.463, .429, .398, .322)[::-1])
gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(.6), Inches(1.95), Inches(7.6), Inches(4.3), cd)
ch = gf.chart
ch.has_legend = ch.has_title = False
ch.font.size, ch.font.name = Pt(18), BODY
ch.font.color.rgb = C["ink"]
ch.value_axis.visible = ch.value_axis.has_major_gridlines = False
ch.value_axis.minimum_scale, ch.value_axis.maximum_scale = 0, .58
ch.category_axis.format.line.fill.background()
ch.category_axis.major_tick_mark = XL_TICK_MARK.NONE
pl = ch.plots[0]
pl.gap_width, pl.has_data_labels = 55, True
pl.data_labels.number_format, pl.data_labels.number_format_is_linked = "0.000", False
pl.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
pl.data_labels.font.size = Pt(20)
for i in range(4):
    f = pl.series[0].points[i].format.fill
    f.solid()
    f.fore_color.rgb = C["water" if i == 0 else "grey"]
text(s, L, 1.62, 7.4, .4, "Mean error of the 1 to 48 h forecast, in points of soil moisture", size=17, color="muted")
text(s, L, 6.4, 7.6, .5, "3,521 forecasts from 1 March to 25 April, after the model was chosen", size=17, color="muted")
number(s, 9.0, 1.72, 3.7, "−25 %", "error against “stays the same” (95 % interval 5 to 46 %)", "water")
number(s, 9.0, 3.62, 3.7, "8,700×", "smaller than Chronos-2")
text(s, 9.0, 5.42, 3.6, 1.3, ["Better than Chronos-2?", "Not proven: 19 % less error,", "interval −1 to 40 %"], size=19, color="warn")

# ------------------------------------------------------------------ 7 loop
s = slide("frame", seconds=80, notes="""
Now the main part: what happens around the model.
Before release we have one DVC pipeline. MLflow records every run. CI rebuilds the model from raw data, and fails if the result is different.
A tested version is published, and one command installs it at the farm. If it does not start, the old version comes back.
After release, this loop runs every six hours. First, check the data. If it is broken, stop. Then make a forecast, wait for the sensor, and score it.
If the error grows or the inputs drift, train a new model. But the new model does not go live. It runs in shadow for at least four days, next to the old one.
Only if it is clearly better, it replaces the old one. And one click brings the old one back.
Why not an A/B test? We have one field, so one stream of forecasts. Splitting it would give us half the evidence.
""")
title(s, "After release, the work starts")
names = ["Check\ndata", "Log\nforecast", "Score it with\nthe probe", "Error up or\ninputs drift?", "Train a\nnew model", "Shadow\ntest", "In service"]
bw, gapx, y = 1.42, .315, 3.05
for i, n in enumerate(names):
    x = L + i * (bw + gapx)
    rect(s, x, y, bw, 1.15, "water" if i == 6 else "white", MSO_SHAPE.ROUNDED_RECTANGLE, words=n, size=17, color="white" if i == 6 else "ink", radius=.12)
    if i:
        arrow(s, x - gapx + .03, y + .575, x - .03, y + .575)
for i, t in ((0, "broken: stop,\nraise an alert"), (5, "not clearly better:\nreject")):
    cx = L + i * (bw + gapx) + bw / 2
    arrow(s, cx, y + 1.2, cx, y + 1.75, "warn")
    text(s, cx - 1.1, y + 1.82, 2.2, .8, t.split("\n"), size=17, color="warn", align="c")
xs, xe, yb = L + (bw + gapx) + bw / 2, L + 6 * (bw + gapx) + bw / 2, y + 2.95
for a in ((xe, y + 1.15, xe, yb), (xe, yb, xs, yb)):
    c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *(Inches(v) for v in a))
    c.line.color.rgb, c.line.width = C["muted"], Pt(2.25)
arrow(s, xs, yb, xs, y + 1.2)
text(s, xs + .3, yb + .1, 6, .4, "every 6 hours of field time; one click rolls back", size=17, color="muted")
text(s, L, 1.75, W, .8, [[("Before release  ", "muted"), ("one DVC pipeline, runs in MLflow, and CI rebuilds the model and compares", "ink")]], size=20)

# ------------------------------------------------------------------ 8 season
s = slide(seconds=45, notes="""
Here are eight weeks of this loop. On top is the error per day: blue is our model, grey is "no change".
Below is every model version. Dotted means shadow test, solid means in service.
The system trained nine new models by itself. Three went live. Six were rejected.
Look at the 21st of April: the soil lost 5.6 points in one day. No method saw it coming. Three days make 58 percent of April's error.
Now Kerem will show what happens when things go wrong.
""")
title(s, "Eight weeks in service: 9 new models, 3 went live")
picture(s, IMG / "season.png", .55, 1.5, w=12.2, alt="Daily error for eight weeks above; below, when each model version was in shadow test, in service or rejected")

# ------------------------------------------------------------------ 9 sabotage
s = slide("tone", seconds=55, notes="""
Is the shadow test worth it? With healthy models it made no difference. That surprised us.
So we thought of it as insurance, and we caused two accidents on purpose.
In the first, somebody types 2.5 instead of 0.25 in a filter. In the second, only the last 20 days of data are loaded. There is no error message in either case.
Without the shadow test, forecasts would be 8 and 4 percent worse for a week. With it, both models were stopped.
To be fair, it also rejected the healthy model of that day. It does not find mistakes. It stops everything that is not clearly better.
""")
title(s, "Is the shadow test worth it?")
text(s, L, 1.42, W, .5, "We planted two mistakes in the training of 15 March to find out", size=22, color="muted")
for x, big, what in ((L, "+8 %", "Watering filter: 2.5 typed for 0.25"), (L + 6.05, "+4 %", "Only the last 20 days were loaded")):
    rect(s, x, 2.2, 5.78, 2.3, "white")
    text(s, x + .4, 2.42, 5.2, .5, what, size=20)
    text(s, x + .4, 2.95, 2.6, 1.1, big, size=60, font=HEAD, color="warn")
    text(s, x + 2.95, 3.16, 2.6, 1.1, "forecast error for a week, if live", size=19, color="muted")
text(s, L, 4.95, W, 2, [[("No error message in either case. ", "ink", True), ("The shadow test stopped both.", "ink")],
                        [("It also rejected that day’s healthy model: only clearly better models pass.", "ink")],
                        [("With healthy models the error is the same without it. It is insurance.", "muted")]], size=22, gap=9)

# ------------------------------------------------------------------ 10 broken data
s = slide(seconds=30, notes="""
One more accident: after an update, the sensor sends Fahrenheit instead of Celsius.
This looks like drift, and the usual answer to drift is to retrain. Then the model would learn nonsense.
So the data check comes first. Three hours later it stopped forecasts and training, and raised one alert.
After one clean day, it started again by itself.
""")
title(s, "Broken data is not drift")
text(s, L, 1.55, W, .5, "Drill: the sensor gateway sends Fahrenheit for two days", size=22, color="muted")
x0, x1, yy = 1.3, 12.0, 3.72
px = lambda h: x0 + (x1 - x0) * h / 96    # hours since 10 March 00:00
rect(s, x0, yy - .09, x1 - x0, .18, "grey")
rect(s, px(9), yy - .22, px(57) - px(9), .44, "warn", words="Fahrenheit", size=17, color="white")
rect(s, px(12), yy + .62, px(84) - px(12), .44, "ink", words="forecasting and training paused", size=17, color="white")
for h, t, up in ((9, ["10 March, 09:00", "units change"], True), (57, ["12 March, 09:00", "units fixed"], True), (12, ["12:00", "stopped, one alert"], False), (84, ["13 March, 12:00", "clean day, resumes"], False)):
    ty = yy - 1.12 if up else yy + 1.2
    text(s, px(h) - (0 if h != 84 else 1.35), ty, 3.4 if h != 84 else 2.7, .8, [[(t[0], "ink", True)], t[1]], size=18, align=None)
text(s, L, 6.25, W, .6, [[("0", "water", True), (" trainings on broken readings, because the data check runs before the drift check", "ink")]], size=22)

# ------------------------------------------------------------------ 11 what did not work
s = slide("tone", seconds=35, notes="""
Some things we expected to help did not.
Weather data made the model worse. Temperature rises with the season, so the model meets values it has never seen.
Automatic retraining gained about one percent, which is within noise.
And a compressed leaf model gave a different diagnosis on 2 of 15 photos, so we kept the big one.
We know this only because we measured it.
""")
title(s, "What we expected to help, and did not")
for i, (a, b, c) in enumerate((("0.194 → 0.214", "Weather as input", "raised the error: every week brings unseen temperatures"),
                               ("≈ 1 %", "Automatic retraining", "gained almost nothing; a weekly schedule is as good as triggers"),
                               ("2 of 15", "A compressed leaf model", "changed diagnoses at a quarter of the size; we kept the original"),
                               ("58 %", "“April is hard”", "was three days: 21 to 23 April cause most of that month’s error"))):
    yy = 1.72 + i * 1.28
    text(s, L, yy, 3.7, .8, a, size=32, font=HEAD, color="water", anchor="middle")
    text(s, 4.75, yy, 7.9, .9, [[(b, "ink", True)], [(c, "muted")]], size=20, anchor="middle")

# ------------------------------------------------------------------ 12 responsible use
s = slide(seconds=45, notes="""
So where can you trust it?
Photos stay on the farm's own machine, and their location is removed. Nisaba never gives a dose of water or pesticide. The grower decides.
But there are limits. The model knows two farms, one city and one season. On other soils it will be worse, but the live error will show it.
And in our test season no row dried out without water. So we counted false warnings, 5 in 220, but we have not yet caught a real one.
Now let us show you the system live.
""")
title(s, "Where to trust it, and where not yet")
for x, head, col, items in ((L, "Built in", "water", (("Privacy", "photos stay on the farm, without GPS"), ("People", "no doses; the grower decides"),
                                                      ("Security", "a changed model file is never opened"), ("Honesty", "live error is on screen, with a range"))),
                            (L + 6.15, "Not proven", "warn", (("One season", "two farms, one city; expect worse elsewhere"), ("The warning itself", "5 false in 220, but no real dry-out to catch"),
                                                             ("One field", "photos and probe are not from one farm"), ("One probe", "stands for all 12 rows; the rest is a rule")))):
    text(s, x, 1.62, 5.6, .5, head, size=24, font=HEAD, color=col)
    text(s, x, 2.25, 5.55, 4.6, [q for a, b in items for q in ([(a, "ink", True)], [(b, "muted")])], size=20, gap=5)

# ------------------------------------------------------------------ 13 demo
s = slide("ink", notes="""
[DEMO, 5 minutes. App at localhost:8511, dashboard at localhost:3000/d/nisaba, clock at 1 March 08:00, clean database. Backup: demo_backup.mp4.]
0:00  It is eight in the morning, the 1st of March. Nisaba says: row 7 will be dry at eleven. This is the 48-hour forecast of our model. The sun moves, the soil gets drier, and row 7 crosses the limit.
0:35  The plan says the same thing in one line: water row 7 before eleven. The other rows are fine. We water it, and the warning is gone.
1:05  This model went live today. But will it still be good in three weeks? We jump one week ahead. The system is now doing a week of work: it makes forecasts, compares them with the sensor, and checks for drift.  It has trained version 2 by itself. But the grower does not see it. It is in shadow.
1:50  One more week. Version 2 was better on four days: 0.136 against 0.140. So it went live by itself. And version 3 is now in shadow.
2:20  Now we break something. Kerem stops the background worker. This is Grafana, our monitoring. Here are the error, the drift and the model versions.  And here it is: worker down, critical alert.
2:50  But the grower's page still works. One broken part does not stop the product.
3:05  While the worker is down, another week passes. Now we start it again. It catches up step by step, and nothing is lost. Meanwhile, a question for you. Version 3 has an error of 0.145. The current model has 0.145. Would you put version 3 live?
3:55  The system said no. Version 3 is not clearly better: the probability is 63 percent, and we ask for 80.
4:10  And if we are still wrong, one click brings the old version back. Version 1 is in service again.
""")
picture(s, IMG / "night.jpg", 0, 0, w=13.333, alt="The field at night")
text(s, L, .5, 8, 1.1, "Live demo", size=60, color="white", font=HEAD).name = "Title"
text(s, L, 1.58, 11.5, .6, "Three weeks in the life of the product, in five minutes", size=24, color="white")

# ------------------------------------------------------------------ 14 close
s = slide(notes="""
Training the model was the small part. The product is everything that notices when the model is wrong, stops bad data and keeps weak models out.
The code, the data and the report are on GitHub. Thank you. We are happy to take your questions.
[Leave this slide on during the questions. Backup slides follow.]
""")
picture(s, IMG / "sunset.jpg", 0, 0, w=13.333, alt="The field at sunset")
rect(s, 0, 4.72, 13.333, 2.78, "white")
text(s, L, .55, 11.6, 1.6, "Training the model was the small part", size=44, font=HEAD).name = "Title"
for i, (n, w_) in enumerate((("Abdullah Vefa Yankın", "field data, sensor and weather replay, quantity and harvest estimates"),
                             ("Mustafa Kerem Bulut", "computer vision, model registry, worker, evaluation"),
                             ("Emin Acar", "assistant, API, interface, deployment, monitoring, end-to-end tests"))):
    text(s, L + i * 3.25, 5.02, 3.0, 2.2, [[(n, "ink", True)], [(w_, "muted")]], size=17, gap=3)
picture(s, IMG / "qr.png", 10.95, 4.98, w=1.62, alt="QR code of the repository")
text(s, 8.6, 6.72, 3.97, .4, "github.com/NeoAcar/nisaba-mlops", size=15, align="r", color="muted")


# ------------------------------------------------------------------ backup
def table(s, rows, widths, y, size=17, mark=None):
    t = s.shapes.add_table(len(rows), len(rows[0]), Inches(L), Inches(y), Inches(sum(widths)), Inches(.46 * len(rows))).table
    t._tbl.tblPr.set("bandRow", "0")
    t._tbl.tblPr.set("firstRow", "0")
    for j, w_ in enumerate(widths):
        t.columns[j].width = Inches(w_)
    for i, r in enumerate(rows):
        t.rows[i].height = Inches(.46)
        for j, v in enumerate(r):
            c = t.cell(i, j)
            c.fill.solid()
            c.fill.fore_color.rgb = C["soft" if i == mark else "white"]
            c.margin_left = c.margin_right = Inches(.1)
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = c.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if j else PP_ALIGN.LEFT
            u = p.add_run()
            u.text, u.font.size, u.font.name = v, Pt(size), BODY
            u.font.color.rgb = C["muted" if i == 0 else "ink"]


s = slide(notes="Backup. All errors are mean absolute errors in points of soil moisture. 95 % intervals resample whole weeks.")
title(s, "Backup: all methods and policies", size=30)
table(s, [["", "1 to 48 h", "24 h", "48 h", "New models", "Went live"], ["Moisture stays the same", "0.429", "0.455", "0.722", "", ""], ["Yesterday’s drying rate", "0.463", "0.473", "0.866", "", ""],
          ["Chronos-2, pretrained", "0.398", "0.431", "0.780", "", ""], ["Ours, never retrained", "0.322", "0.363", "0.544", "0", ""], ["Ours, trained weekly", "0.318", "0.354", "0.539", "7", "1"],
          ["Ours, trained on a trigger", "0.319", "0.352", "0.544", "9", "3"], ["Ours, weekly, no shadow test", "0.318", "0.355", "0.542", "7", "7"]], [4.3, 1.5, 1.4, 1.4, 1.65, 1.5], 1.5, mark=6)
text(s, L, 5.55, W, 1.4, ["The range that should hold 80 % of outcomes holds 74 % (never retrained) and 68 % (triggered).",
                          "The drift rule was changed once after a first run over these weeks, so the triggered row is not fully blind."], size=18, color="muted", gap=6)

s = slide(notes="Backup for questions about scale, tools and alternatives.")
title(s, "Backup: engineering choices", size=30)
for i, (a, b) in enumerate((("Why SQLite and one worker?", "One field, a handful of jobs. For many fields, the database is the first thing to change."),
                            ("Does it scale?", "32 users at once: 31 field maps per second with one API process, 108 with four, no errors."),
                            ("Train and serve skew?", "One feature function for both. A test cuts the history at three points and requires identical features."),
                            ("Why KS distance and no p-value?", "Readings hours apart are not independent, so a p-value would raise an alarm almost every day."),
                            ("How is it tested and shipped?", "92 tests; CI rebuilds the model, starts every container and tries a broken update. Tagged versions are published."),
                            ("How do you watch the photo models?", "No labels there: photo quality, model confidence and the growers’ corrections."))):
    text(s, L, 1.45 + i * .95, 3.95, .85, a, size=19, bold=True)
    text(s, 4.95, 1.45 + i * .95, 7.65, .9, b, size=18, color="muted")

for i, s in enumerate(prs.slides, 1):
    if i not in (1, 13, 14):
        text(s, 12.1, 7.02, .5, .3, str(i), size=12, color="muted", align="r")
prs.core_properties.title, prs.core_properties.author = "Nisaba: final presentation", "Abdullah Vefa Yankın, Emin Acar, Mustafa Kerem Bulut"
prs.save(HERE / "nisaba_presentation.pptx")
words = sum(len(s.notes_slide.notes_text_frame.text.split()) for s in list(prs.slides)[:12])
print(f"{len(prs.slides)} slides, talk {clock // 60}:{clock % 60:02d}, about {words} words of script = {words / 120:.1f} min at 120 words/min")
