// The field page: today's finding, the 3D twin, a row's details and the 48-hour line you can drag.
import { h, $, fill, get, api, nf, pct, near, hm, wall, dateText, dayName, rowList, uuid, toast, fail, busy, rowPicker, field as label, num, segmented } from "./lib.js";
import { Field3D, sunAngles } from "./field3d.js";

const S = { twin: null, rain: [], mode: "natural", row: null, hour: 0, form: null, rows: null };
let scene = null, broken = false, playing = null, modeSeg;
const LAT = 22.6, LON = 88.32;

const css = c => `#${c.getHexString()}`;
const limit = () => S.twin.moisture.review_threshold_pct;
const points = () => S.twin.moisture_forecast?.field ?? [];
const maxHour = () => Math.max(0, points().length - 1);
const cap = s => s[0].toUpperCase() + s.slice(1);
const isNow = () => S.hour < 0.02;
const timeAt = hour => Date.parse(S.twin.as_of) + hour * 36e5;
const isoAt = hour => { const p = points(); return isNow() || !p.length ? S.twin.as_of : p[Math.min(p.length - 1, Math.round(hour))].time; };

// a row keeps today's difference to the field sensor and dries at the forecast rate (same rule as the API)
function moisture(row, hour = S.hour) {
  if (row.moisture_pct == null) return null; const p = points(); if (hour < 0.02 || !p.length) return row.moisture_pct;
  const i = Math.min(p.length - 1, Math.floor(hour)), j = Math.min(p.length - 1, i + 1), m = p[i].p50 + (p[j].p50 - p[i].p50) * (hour - i); return m + row.moisture_pct - S.twin.moisture.field_pct;
}
const rainAt = ms => S.rain.find(r => Math.abs(Date.parse(r.time) - ms) <= 18e5)?.precipitation_mm ?? 0;

// ------------------------------------------------------------------ load

export async function load({ animate = 0 } = {}) {
  const [twin, wx] = await Promise.all([get("/twin"), get("/weather/forecast?horizon_hours=48").catch(() => null)]);
  S.twin = twin; S.rain = wx?.hourly ?? []; S.hour = Math.min(S.hour, maxHour()); if (S.row > twin.rows.length) S.row = null;
  if (!scene && !broken) {
    try {
      await Promise.race([document.fonts.load("700 74px Bricolage"), new Promise(r => setTimeout(r, 1500))]);
      scene = new Field3D($("canvas"), { onSelect: k => select(k === S.row ? null : k), onHover: hoverTip, onFrame: placePins }); window.nisaba = scene;
      $("canvas").addEventListener("pointermove", e => { const b = $("canvas").getBoundingClientRect(); $("tip").style.transform = `translate(${Math.min(e.clientX - b.left + 16, b.width - 230)}px, ${e.clientY - b.top + 16}px)`; });
    } catch (e) { console.error(e); broken = true; $("field").classList.add("flat"); }
  }
  if (scene) { pad(); scene.setTwin(twin); }
  modes(); render(); paint(animate);
}
export const setActive = on => { if (scene) scene.active = on; if (!on) stop(); };
export const reset = () => { S.hour = 0; S.form = S.rows = null; };

function pad() {
  const wide = innerWidth > 900, r = S.row && wide ? 346 : 0; scene?.setPadding(wide ? { l: S.row ? 0 : S.mode === "natural" ? 328 : 500, r, t: 46, b: 190 } : { l: 0, r: 0, t: 40, b: 0 });
}

function paint(animate = 0) {
  if (scene) { scene.setMoisture(S.twin.rows.map(r => moisture(r)), animate); const ms = timeAt(S.hour); scene.setTime(ms, rainAt(ms)); }
  strip(); chart(); pins();
}

function modes() {
  if (modeSeg) return;
  modeSeg = segmented([["natural", "Field"], ["moisture", "Watering"], ["harvest", "Harvest"]], S.mode, m => { S.mode = m; scene?.setMode(m); pad(); renderToday(); paint(); }, "View");
  $("modes").replaceWith(Object.assign(modeSeg, { id: "modes" }));
}

// `rows`: what a form starts with, when it is about more than the selected row
export function select(k, form = null, rows = null) {
  S.row = k; S.form = form; S.rows = rows; pad(); scene?.select(k); renderToday(); renderRow(); paint();
}
function render() { renderToday(); renderRow(); dock(); }

// ------------------------------------------------------------------ today

function finding() {
  const T = S.twin, dry = T.rows.filter(r => r.moisture_state === "dry").sort((a, b) => a.moisture_pct - b.moisture_pct), soon = T.alerts.filter(a => a.kind === "dry_soon").sort((a, b) => a.at.localeCompare(b.at));
  if (!isNow()) {
    const then = T.rows.filter(r => moisture(r) < limit()), when = cap(near(isoAt(S.hour), T.as_of));
    return { row: then[0]?.row, title: then.length ? `${when}: ${then.length > 1 ? `${then.length} rows` : `row ${then[0].row}`} dry` : `${when}: no row is dry`, sub: "If nobody waters and it does not rain." };
  }
  if (T.moisture.sensor_status !== "ok") return { title: "No data from the moisture sensor", sub: "The moisture on the map may be old. Check the probe." };
  if (dry.length) { const r = dry[0]; return { row: r.row, title: dry.length > 1 ? `${dry.length} rows are dry` : `Row ${r.row} is dry`, sub: `The driest is at ${pct(r.moisture_pct)}. The limit is ${pct(limit())}.` }; }
  const likely = soon.find(a => a.likely) ?? soon[0];
  if (likely) { const r = T.rows[likely.row - 1], gap = r.moisture_pct - limit(); return { row: r.row, title: `Row ${r.row} ${likely.likely ? "will" : "may"} be too dry at about ${near(likely.at, T.as_of)}`, sub: `If nobody waters. It is ${nf(gap, gap < 0.1 ? 2 : 1)} points above the dry limit.` }; }
  return { title: "All rows are moist enough", sub: T.moisture_forecast ? "No row dries out within 48 hours, even without watering." : "The forecast model is not running right now." };
}

const ICONS = { sun: ["circle", { cx: 12, cy: 12, r: 5 }], rain: 1 };
function weatherIcon(kind) {
  const cloud = () => h("path", { d: "M7 17a4 4 0 0 1-.4-8A5.500 5.500 0 0 1 17 8.500 4.300 4.300 0 0 1 17.500 17z", fill: "#b3bfc6" });
  if (kind === "rain" || kind === "showers") return h("svg", { viewBox: "0 0 24 24", width: 26, height: 26, role: "img", "aria-label": "rain" }, cloud(), [8, 12, 16].map(x => h("line", { x1: x, y1: 19, x2: x - 1.5, y2: 22.500, stroke: "#1c66b0", "stroke-width": 1.8, "stroke-linecap": "round" })));
  return h("svg", { viewBox: "0 0 24 24", width: 26, height: 26, role: "img", "aria-label": "sunny" }, h(...ICONS.sun.slice(0, 1), { ...ICONS.sun[1], fill: "#e9a21b" }), Array.from({ length: 8 }, (_, i) => { const a = i * Math.PI / 4; return h("line", { x1: 12 + Math.cos(a) * 7.5, y1: 12 + Math.sin(a) * 7.5, x2: 12 + Math.cos(a) * 10, y2: 12 + Math.sin(a) * 10, stroke: "#e9a21b", "stroke-width": 1.8, "stroke-linecap": "round" }); }));
}

const alertLine = a => {
  const now = S.twin.as_of;
  switch (a.kind) {
    case "note": return [`Row ${a.row}`, a.note];
    case "dry": return [`Row ${a.row}`, `is dry, ${pct(a.moisture_pct)}`];
    case "dry_soon": return [`Row ${a.row}`, `${a.likely ? "will" : "may"} be dry at about ${near(a.at, now)}`];
    case "heat": return ["Heat", `${nf(a.tmax_c)} °C within 3 days`];
    case "rain": return ["Rain", `about ${nf(a.rain_mm)} mm in 3 days`];
    case "harvest": return ["Harvest", a.days <= 0 ? "first ripe tomatoes are ready" : `starts in ${a.days} days`];
    case "sensor": return ["Sensor", "the data may have stopped"];
    default: return ["", a.text];
  }
};

function renderToday() {
  const T = S.twin, el = $("today"); el.hidden = innerWidth > 900 && !!S.row; if (el.hidden) return;
  if (S.mode === "harvest") return harvestPanel(el);
  const f = finding(), sentRow = f.row;
  const rest = T.alerts.filter(a => !(a.row === sentRow && ["dry", "dry_soon"].includes(a.kind))).slice(0, S.mode === "moisture" ? 0 : 4);
  fill(el, h("h1", {}, f.title), h("p", { class: "sub" }, f.sub),
    f.row && !(S.mode === "moisture" && T.watering_plan && isNow()) && h("button", { class: "primary wide", onclick: () => select(f.row, "water") }, `Water row ${f.row}`),
    S.mode === "moisture" ? isNow() && T.watering_plan ? planList(T.watering_plan) : moistureList() : rest.length ? h("ul", { class: "alerts" }, rest.map(a => { const [who, what] = alertLine(a); return h("li", { class: a.level }, a.row ? h("button", { onclick: () => select(a.row) }, h("b", {}, who), " ", what) : h("p", {}, h("b", {}, who), " ", what)); })) : null,
    S.mode === "natural" && T.weather && h("div", { class: "wx" }, T.weather.days.map((d, i) => h("div", {}, h("span", {}, i ? dayName(d.date).slice(0, 3) : "Today"), weatherIcon(d.icon), h("b", {}, `${nf(d.tmax_c)}°`), h("span", {}, d.rain_mm >= 0.3 ? `${nf(d.rain_mm)} mm` : `${nf(d.tmin_c)}°`)))));
}

// who needs water and by when; rain is shown but never moves a deadline (nisaba/plan.py says why)
function planList(plan) {
  const now = S.twin.as_of, day = iso => ({ 0: "This", 1: "Tomorrow" }[wall(iso).day - wall(now).day] ?? dayName(iso)), all = S.twin.rows.length;
  const names = g => ({ now: "Now", window: g.window && `${day(g.window.start)} ${g.window.part === "morning" ? "morning" : "evening"}`, watch: "May dry out", fine: "No hurry" })[g.when];
  const why = g => g.when === "fine" ? `not dry within ${plan.horizon_hours} hours` : g.when === "watch" ? `at ${near(g.by, now)} at the earliest, keep an eye on it` : !g.by ? "below the limit" : `${g.window ? `cool from ${hm(g.window.start)} to ${hm(g.window.end)}, ` : ""}${near(g.by, now)} at the latest`;
  return h("div", { class: "plan" }, plan.groups.map(g => { const due = g.when === "now" || g.when === "window"; return h("section", { class: due ? "due" : g.when }, h("div", {}, h("h2", {}, names(g)), h("small", {}, why(g))), due && h("button", { class: "primary", onclick: () => select(g.rows[0], "water", g.rows) }, "Water"),
    g.rows.length === all ? h("p", {}, "all rows") : h("p", {}, g.rows.map(r => h("button", { "aria-label": `Row ${r}`, onclick: () => select(r) }, r)))); }),
    plan.rain && h("p", { class: "rain" }, h("b", {}, `Rain is expected at about ${near(plan.rain.starts, now)}, ${nf(plan.rain.mm)} mm.`), " It may not come, so do not delay watering because of it."));
}

function moistureList() {
  const rows = [...S.twin.rows].sort((a, b) => moisture(a) - moisture(b)), lo = limit() - 1, hi = Math.max(limit() + 5, ...rows.map(r => r.moisture_pct ?? 0));
  const x = v => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
  return h("div", { class: "bars", style: { "--limit": `${x(limit())}%` } }, rows.map(r => { const m = moisture(r); return h("button", { onclick: () => select(r.row) }, h("span", {}, r.row), h("i", {}, h("em", { style: { width: `${x(m)}%`, background: css(Field3D.moistureColour(m, limit())) } })), h("b", {}, pct(m))); }), h("p", { class: "axis" }, `The line is the dry limit, ${pct(limit())}`));
}

function harvestPanel(el) {
  const T = S.twin.totals, H = S.twin.harvest, rows = [...S.twin.rows].sort((a, b) => b.fruit.ripe - a.fruit.ripe), max = Math.max(1, rows[0]?.fruit.ripe ?? 1), seg = [["Ripe", T.ripe, "ripe"], ["Turning", T.half_ripe, "half"], ["Green", T.green, "green"]];
  const round = n => n >= 1000 ? Math.round(n / 50) * 50 : n >= 100 ? Math.round(n / 10) * 10 : n;
  fill(el, h("h1", {}, T.ripe >= 1 ? `About ${nf(round(T.ripe))} tomatoes are ripe` : H.first_ripe_date ? `The first tomatoes ripen around ${dateText(H.first_ripe_date)}` : "No ripe tomatoes yet"),
    h("p", { class: "sub" }, `The field carries ${nf(T.mass_range_kg[0] / 1000, 1)}–${nf(T.mass_range_kg[1] / 1000, 1)} tonnes in total. Estimated from ${T.photo_samples} photos.`),
    h("div", { class: "share" }, seg.map(([, n, c]) => n > 0 && h("i", { class: c, style: { flex: n } }))),
    h("div", { class: "legend" }, seg.map(([t, n, c]) => h("span", {}, h("i", { class: c }), `${t} ${nf(n / (T.total || 1) * 100)}%`))),
    h("button", { class: "primary wide", onclick: () => select(rows[0].row, "harvest") }, "Record a harvest"),
    h("div", { class: "bars ripe" }, rows.slice(0, 6).map(r => h("button", { onclick: () => select(r.row) }, h("span", {}, r.row), h("i", {}, h("em", { style: { width: `${r.fruit.ripe / max * 100}%` } })), h("b", {}, nf(r.fruit.ripe)))), h("p", { class: "axis" }, "Ripe tomatoes per row")));
}

// ------------------------------------------------------------------ one row

function renderRow() {
  const el = $("row"), k = S.row; el.hidden = !k; if (!k) return;
  const T = S.twin, r = T.rows[k - 1], f = r.forecast, now = T.as_of, total = r.fruit.total || 1;
  const state = r.moisture_state === "dry" ? "Below the dry limit" : f?.below_threshold_at ? `Too dry at about ${near(f.below_threshold_at, now)} if not watered` : f?.below_threshold_at_earliest ? `May be dry at ${near(f.below_threshold_at_earliest, now)} at the earliest` : f ? "Not dry within 48 hours" : "No forecast";
  const warn = r.moisture_state === "dry" || f?.below_threshold_at, li = r.last_irrigation;
  fill(el, h("header", {}, h("h1", {}, `Row ${k}`), h("div", { class: "step" }, h("button", { "aria-label": "Previous row", disabled: k === 1, onclick: () => select(k - 1) }, "‹"), h("button", { "aria-label": "Next row", disabled: k === T.rows.length, onclick: () => select(k + 1) }, "›"), h("button", { "aria-label": "Close", onclick: () => select(null) }, "×"))),
    h("p", { class: "big" }, pct(r.moisture_pct), h("small", {}, "moisture")), h("p", { class: warn ? "state warn" : "state" }, state),
    r.notes.map(n => h("p", { class: "note" }, n.note, h("small", {}, near(n.occurred_at, now)))),
    S.form ? rowForm(r) : h("div", { class: "acts" }, h("button", { class: "primary", onclick: () => { S.form = "water"; renderRow(); } }, "Water"), h("button", { onclick: () => { S.form = "harvest"; renderRow(); } }, "Harvest"), h("button", { onclick: () => { S.form = "note"; renderRow(); } }, "Note"), h("button", { onclick: () => import("./pages.js").then(p => p.uploadDialog({ row: k, rows: T.rows.length, done: () => load().catch(fail) })) }, "Photo")),
    h("dl", {}, h("dt", {}, "Last watering"), h("dd", {}, li ? [near(li.occurred_at, now), h("small", {}, `${nf(li.litres)} L, ${rowList(li.rows, T.rows.length)}`)] : "no record"),
      h("dt", {}, "Tomatoes"), h("dd", {}, `≈ ${nf(r.fruit.total)}`, h("small", {}, `about ${nf(r.mass_kg)} kg`)),
      h("dt", {}, "First ripe"), h("dd", {}, r.first_ripe ? dateText(r.first_ripe.date) : "–")),
    h("div", { class: "share" }, [["ripe", r.fruit.ripe], ["half", r.fruit.half_ripe], ["green", r.fruit.green]].map(([c, n]) => n > 0 && h("i", { class: c, style: { flex: n } }))),
    h("div", { class: "legend" }, [["Ripe", r.fruit.ripe, "ripe"], ["Turning", r.fruit.half_ripe, "half"], ["Green", r.fruit.green, "green"]].map(([t, n, c]) => h("span", {}, h("i", { class: c }), `${t} ${nf(n / total * 100)}%`))),
    r.photo_samples.length ? h("div", { class: "thumbs" }, r.photo_samples.slice(0, 4).map(p => h("a", { href: `#/photos/${p.media_id}` }, h("img", { src: `api/media/${p.media_id}/file`, alt: `Photo of row ${k}, ${p.count} tomatoes`, loading: "lazy" })))) : null,
    h("details", {}, h("summary", {}, "Where do these numbers come from?"), h("p", {}, "Moisture: the one probe in the field, adjusted by this row's watering records. "), h("p", {}, source(r)), h("p", {}, r.stage_source === "temperature model" ? "Ripeness: the warmth collected since planting." : `Ripeness: collected warmth, moved ${Math.abs(r.photo_offset_days ?? 0)} days ${(r.photo_offset_days ?? 0) >= 0 ? "ahead" : "back"} to match the photos of ${r.stage_source.startsWith("photo of this row") ? "this row" : "other rows"}.`)));
}

function source(r) {
  const F = S.twin.field, p = r.photo_samples[0], tail = `${nf(r.fruit_per_truss, 1)} tomatoes per truss × ${r.trusses_set} trusses × ${F.plants_per_row} plants.`;
  if (!p) return `Tomatoes: ${tail} This row has no photo, so ${r.fruit_per_truss_source === "average of photographed rows" ? "the average of the other rows" : "a default value"} is used.`;
  return `Tomatoes: ${p.count} counted on ${nf(p.amount, p.amount % 1 ? 1 : 0)} ${{ truss: "truss(es)", plant: "plant(s)", meter: "metre(s)", row: "row(s)" }[p.unit]} in the photo, balanced with the field average. ${tail}`;
}

function rowForm(r) {
  const n = S.twin.rows.length, err = h("p", { class: "err", role: "alert" }), picker = rowPicker(n, S.rows ?? [r.row]), key = uuid(), li = r.last_irrigation, kind = S.form;
  const per = (li ? Math.round(li.litres / (li.rows?.length || n) / 10) * 10 : 100) * (S.rows?.length ?? 1);
  const inputs = { water: () => label("Litres, total for the chosen rows", num("litres", per, { required: true })), harvest: () => h("div", { class: "two" }, label("Count", num("fruit_count", null, { step: 1 })), label("Kilograms", num("mass_kg"))), note: () => label("What did you see?", h("textarea", { name: "note", rows: 3, required: true })) }[kind]();
  const save = busy(async e => {
    const d = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v !== "").map(([k, v]) => [k, k === "note" ? v : +v])), rows = picker.value();
    if (!rows.length) throw new Error("Choose at least one row."); if (kind === "water") d.method = "drip";
    const ev = await api("POST", "/events", { kind: { water: "irrigation", harvest: "harvest", note: "observation" }[kind], data: { ...d, rows } }, key);
    S.form = null; if (kind === "water") rows.forEach(k => scene?.water(k)); await load({ animate: kind === "water" ? 2600 : 600 });
    toast({ water: `Watering of ${nf(d.litres)} L saved`, harvest: "Harvest saved", note: "Note saved" }[kind], { label: "Undo", run: () => api("POST", `/events/${ev.id}/corrections`, { changes: { delete: true }, reason: "Undone in the app" }).then(() => load({ animate: 900 })).catch(fail) });
  }, err);
  const form = h("form", { class: "mini", onsubmit: save }, inputs, picker, err, h("div", { class: "acts" }, h("button", { class: "primary", type: "submit" }, "Save"), h("button", { type: "button", onclick: () => { S.form = null; renderRow(); } }, "Cancel")));
  setTimeout(() => form.querySelector("input,textarea")?.focus({ preventScroll: true }), 50); return form;
}

// ------------------------------------------------------------------ the 48-hour line

let D = null;
function dock() {
  const el = $("dock"), has = points().length > 1;
  D = { play: h("button", { class: "play", onclick: () => playing ? stop() : play(), "aria-label": "Play the 48 hours" }), when: h("b", {}), sub: h("span", {}), value: h("strong", {}), back: h("button", { class: "link", onclick: () => { stop(); scrub(0); } }, "Back to now"), strip: h("div", { class: "strip", role: "group", "aria-label": "Choose a row" }), svg: h("svg", { role: "slider", tabindex: 0, "aria-label": "Forecast hour", "aria-valuemin": 0, "aria-valuemax": maxHour() }) };
  fill(el, h("div", { class: "dock-head" }, has && D.play, h("div", { class: "when" }, D.when, D.sub), D.back, D.strip, D.value), has ? D.svg : h("p", { class: "sub" }, "The forecast model is not running; the map shows the current moisture."));
  const move = e => { const b = D.svg.getBoundingClientRect(); scrub((e.clientX - b.left - PAD.l) / (b.width - PAD.l - PAD.r) * maxHour()); };
  D.svg.addEventListener("pointerdown", e => { stop(); D.svg.setPointerCapture(e.pointerId); move(e); });
  D.svg.addEventListener("pointermove", e => { if (D.svg.hasPointerCapture(e.pointerId)) move(e); });
  D.svg.addEventListener("keydown", e => { const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 6, PageDown: -6 }[e.key]; if (d) { e.preventDefault(); stop(); scrub(Math.round(S.hour) + d); } if (e.key === "Home") scrub(0); if (e.key === "End") scrub(maxHour()); });
  playIcon();
}
const PAD = { l: 8, r: 8, t: 14, b: 20 };
const playIcon = () => D && fill(D.play, h("svg", { viewBox: "0 0 24 24", width: 18, height: 18, "aria-hidden": "true" }, playing ? [h("rect", { x: 6, y: 5, width: 4, height: 14, fill: "currentColor" }), h("rect", { x: 14, y: 5, width: 4, height: 14, fill: "currentColor" })] : h("path", { d: "M7 4.500v15l12-7.500z", fill: "currentColor" })));

function scrub(hour) { const before = Math.round(S.hour); S.hour = Math.max(0, Math.min(maxHour(), hour)); paint(); if (Math.round(S.hour) !== before || isNow()) renderToday(); }
function play() {
  let last = performance.now(); if (S.hour >= maxHour() - 0.05) S.hour = 0;
  const step = t => { const dt = (t - last) / 1000; last = t; scrub(S.hour + dt * maxHour() / 16); playing = S.hour >= maxHour() ? null : requestAnimationFrame(step); if (!playing) playIcon(); };
  playing = requestAnimationFrame(step); playIcon();
}
function stop() { if (playing) cancelAnimationFrame(playing); playing = null; playIcon(); }

function strip() {
  if (!D) return; const max = Math.max(1, ...S.twin.rows.map(r => r.fruit.ripe));
  if (D.strip.childElementCount !== S.twin.rows.length) fill(D.strip, S.twin.rows.map(r => h("button", { onclick: () => select(S.row === r.row ? null : r.row) }, r.row)));
  S.twin.rows.forEach((r, i) => {
    const b = D.strip.children[i], m = moisture(r), ripe = S.mode === "harvest", c = ripe ? null : Field3D.moistureColour(m, limit()), bg = ripe ? `color-mix(in srgb, #cf2413 ${Math.round(r.fruit.ripe / max * 100)}%, #f1ded8)` : css(c), dark = ripe ? r.fruit.ripe / max > 0.45 : c.r * 0.2126 + c.g * 0.7152 + c.b * 0.0722 < 0.3;
    b.style.background = bg; b.style.color = dark ? "#fff" : "#17201a"; b.setAttribute("aria-pressed", S.row === r.row); b.setAttribute("aria-label", `Row ${r.row}, ${ripe ? `${nf(r.fruit.ripe)} ripe tomatoes` : `moisture ${pct(m)}`}`);
  });
}

function chart() {
  if (!D) return; const T = S.twin, p = points(), row = S.row ? T.rows[S.row - 1] : null, shift = row && row.moisture_pct != null ? row.moisture_pct - T.moisture.field_pct : 0, now = row ? row.moisture_pct : T.moisture.field_pct, cur = row ? moisture(row) : isNow() ? now : moisture({ moisture_pct: T.moisture.field_pct });
  const iso = isoAt(S.hour), below = cur != null && cur < limit();
  D.when.textContent = isNow() ? "Now" : cap(near(iso, T.as_of)); D.sub.textContent = isNow() ? (p.length > 1 ? "Drag the line and watch the field dry" : "") : `in ${Math.round(S.hour)} hours, if nobody waters`;
  D.back.hidden = isNow(); fill(D.value, h("small", {}, row ? `Moisture of row ${row.row}` : "Average moisture"), pct(cur)); D.value.className = below ? "warn" : "";
  if (p.length < 2) return;
  const W = Math.max(280, D.svg.clientWidth || 800), H = D.svg.clientHeight || 92, thr = limit(), vals = p.flatMap(q => [q.p10 + shift, q.p90 + shift]).concat(thr, now), lo = Math.min(...vals) - 0.25, hi = Math.max(...vals) + 0.25;
  const x = i => PAD.l + i / (p.length - 1) * (W - PAD.l - PAD.r), y = v => PAD.t + (hi - v) / (hi - lo) * (H - PAD.t - PAD.b);
  const nights = []; let from = null; p.forEach((q, i) => { const dark = sunAngles(Date.parse(q.time), LAT, LON).el < 0; if (dark && from == null) from = i; if ((!dark || i === p.length - 1) && from != null) { nights.push([from, i]); from = null; } });
  D.svg.setAttribute("viewBox", `0 0 ${W} ${H}`); D.svg.setAttribute("aria-valuenow", Math.round(S.hour)); D.svg.setAttribute("aria-valuetext", `${D.when.textContent}, moisture ${pct(cur)}`);
  const step = W < 520 ? 12 : 6, cx = x(S.hour), line = p.map((q, i) => `${x(i).toFixed(1)},${y(i ? q.p50 + shift : now).toFixed(1)}`);
  fill(D.svg, nights.map(([a, b]) => h("rect", { x: x(a), y: 2, width: x(b) - x(a), height: H - PAD.b + 2, class: "night" })),
    p.map((q, i) => { const t = wall(q.time); return +t.h % step === 0 && i > 1 && i < p.length - 1 ? h("text", { x: x(i), y: H - 5, class: "tick", "text-anchor": "middle" }, t.h === "00" ? dayName(q.time) : hm(q.time)) : null; }),
    h("polygon", { points: p.map((q, i) => `${x(i)},${y(q.p90 + shift)}`).concat([...p].reverse().map((q, i) => `${x(p.length - 1 - i)},${y(q.p10 + shift)}`)).join(" "), class: "band" }),
    h("line", { x1: x(0), x2: x(p.length - 1), y1: y(thr), y2: y(thr), class: "limit" }), h("text", { x: x(p.length - 1), y: y(thr) + (y(thr) > H - PAD.b - 14 ? -5 : 13), class: "limit-t", "text-anchor": "end" }, `dry limit ${pct(thr)}`),
    h("polyline", { points: line.join(" "), class: "line" }), h("line", { x1: cx, x2: cx, y1: 2, y2: H - PAD.b + 4, class: "cursor" }), h("circle", { cx, cy: y(cur), r: 6.5, class: below ? "dot warn" : "dot" }));
}
new ResizeObserver(() => { if (S.twin) { pad(); chart(); } }).observe($("dock"));

// ------------------------------------------------------------------ labels floating over the scene

let tags = [];
function pins() {
  const T = S.twin, el = $("pins"), make = (row, x, y, cls, ...kids) => ({ row, x, y, el: h("div", { class: `pin ${cls}` }, ...kids) });
  tags = [];
  if (S.mode === "moisture") tags = T.rows.map(r => { const m = moisture(r); return make(r.row, -1.08, 1.45, `mini ${m < limit() ? "warn" : ""}`, pct(m)); });
  else if (S.mode === "harvest") tags = T.rows.map(r => make(r.row, -1.08, 1.45, "mini", nf(r.fruit.ripe)));
  else for (const r of T.rows) {
    const m = moisture(r), dry = m != null && m < limit(), at = r.forecast?.below_threshold_at, text = dry ? "dry" : isNow() && at ? `dry at ${near(at, T.as_of)}` : isNow() && r.notes.length ? "has a note" : null;
    if (text && !(S.row && S.row !== r.row)) tags.push(make(r.row, -0.62, 2.1, dry || at ? "warn" : "", h("b", {}, `Row ${r.row}`), text));
  }
  fill(el, tags.map(t => t.el)); placePins();
}
function placePins() {
  if (!scene) return; for (const t of tags) { const p = scene.project(t.row, t.x, t.y); if (!p) continue; t.el.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -100%)`; t.el.style.visibility = p.ok ? "visible" : "hidden"; }
}
function hoverTip(k) { const t = $("tip"), r = k && S.twin.rows[k - 1]; t.classList.toggle("on", !!r && k !== S.row); if (r) fill(t, h("b", {}, `Row ${k}`), `moisture ${pct(moisture(r))}`, h("br"), `${nf(r.fruit.ripe)} ripe tomatoes`); }
addEventListener("keydown", e => { if (e.key === "Escape" && S.row && !document.querySelector("dialog[open]") && !$("field").hidden) select(null); });
