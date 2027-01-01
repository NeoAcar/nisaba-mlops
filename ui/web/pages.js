// Diary, photos, model and system pages.
import { h, fill, get, api, nf, pct, near, hm, wall, dateText, dayName, rowList, uuid, toast, fail, busy, rowPicker, field, num, segmented, dialog, niceTicks, MONTHS } from "./lib.js";

const head = (title, sub, ...actions) => h("header", { class: "head" }, h("div", {}, h("h1", {}, title), sub && h("p", { class: "sub" }, sub)), h("div", { class: "acts" }, actions));
const block = (title, note, ...kids) => h("section", { class: "block" }, h("h2", {}, title), note && h("p", { class: "sub" }, note), kids);

// ====================================================================== diary

const KIND = { irrigation: "Watering", harvest: "Harvest", sample_weight: "Weighing", observation: "Note" };
let filter = "all", adding = "irrigation";

function sentence(e) {
  const d = e.data;
  switch (e.kind) {
    case "irrigation": return [`${nf(d.litres)} litres of water`, [d.method === "drip" && "drip", d.duration_minutes && `${nf(d.duration_minutes)} min`, d.note].filter(Boolean).join(", ")];
    case "harvest": return [[d.fruit_count != null && `${nf(d.fruit_count)} tomatoes`, d.mass_kg != null && `${nf(d.mass_kg, d.mass_kg % 1 ? 1 : 0)} kg`, d.crates != null && `${nf(d.crates)} crates`].filter(Boolean).join(", ") + " picked", d.note];
    case "sample_weight": return [`${nf(d.mean_fruit_mass_g)} g on average`, d.note || `${nf(d.sampled_fruit_count)} tomatoes weighed`];
    default: return [d.note, ""];
  }
}

function eventInputs(kind, d = {}) {
  return { irrigation: () => [h("div", { class: "two" }, field("Litres", num("litres", d.litres, { required: true })), field("Duration (min)", num("duration_minutes", d.duration_minutes)))],
    harvest: () => [h("div", { class: "two" }, field("Count", num("fruit_count", d.fruit_count, { step: 1 })), field("Kilograms", num("mass_kg", d.mass_kg)))],
    sample_weight: () => [h("div", { class: "two" }, field("How many tomatoes", num("sampled_fruit_count", d.sampled_fruit_count, { step: 1, required: true })), field("Total grams", num("total_mass_g", d.total_mass_g, { required: true })))],
    observation: () => [field("What did you see?", h("textarea", { name: "note", rows: 3, required: true }, d.note ?? ""))] }[kind]();
}
const TEXT = ["note", "method", "occurred_at"];
const readForm = f => Object.fromEntries([...new FormData(f)].filter(([, v]) => v !== "").map(([k, v]) => [k, TEXT.includes(k) ? v : +v]));

export async function diary(el, ctx) {
  const [events, tasks, profile, clock] = await Promise.all([get("/events?limit=300"), get("/tasks"), get("/field/profile"), get("/clock")]);
  const n = profile.row_count || 12, now = clock.replay_now, again = () => diary(el, ctx).catch(fail), counts = k => events.filter(e => e.kind === k).length;
  const water = events.filter(e => e.kind === "irrigation" && wall(e.occurred_at).day > wall(now).day - 7), litres = water.reduce((s, e) => s + e.data.litres, 0);
  const shown = events.filter(e => (filter === "all" || e.kind === filter) && e.occurred_at <= now), days = new Map(); shown.forEach(e => { const k = e.occurred_at.slice(0, 10); days.set(k, [...(days.get(k) ?? []), e]); });

  const entry = e => {
    const [main, more] = sentence(e), rows = e.data.rows, mini = e.kind === "sample_weight" ? null : h("span", { class: `cells ${e.kind}`, title: rowList(rows, n) }, Array.from({ length: n }, (_, i) => h("i", { class: !rows?.length || rows.includes(i + 1) ? "on" : "" })));
    return h("li", {}, h("button", { class: "entry", onclick: () => edit(e) }, h("time", {}, hm(e.occurred_at)), h("span", { class: "what" }, h("b", {}, main), h("small", {}, [KIND[e.kind], e.kind !== "sample_weight" && rowList(rows, n), more].filter(Boolean).join(" · "))), mini));
  };
  const edit = e => {
    const err = h("p", { class: "err", role: "alert" }), picker = e.kind === "sample_weight" ? null : rowPicker(n, e.data.rows ?? Array.from({ length: n }, (_, i) => i + 1));
    const save = busy(async ev => { const c = readForm(ev.target); if (picker) { const r = picker.value(); c.rows = r.length === n ? null : r; if (!r.length) throw new Error("Choose at least one row."); if (c.rows === null && !e.data.rows) delete c.rows; } await api("POST", `/events/${e.id}/corrections`, { changes: c, reason: "Corrected in the app" }); d.close(); toast("Record corrected"); ctx.changed(); again(); }, err);
    const remove = busy(async () => { await api("POST", `/events/${e.id}/corrections`, { changes: { delete: true }, reason: "Deleted in the app" }); d.close(); toast("Record deleted"); ctx.changed(); again(); }, err);
    const d = dialog(`${KIND[e.kind]}, ${dateText(e.occurred_at)} ${hm(e.occurred_at)}`, h("form", { onsubmit: save }, eventInputs(e.kind, e.data), picker, e.kind !== "observation" && field("Note", h("input", { name: "note", value: e.data.note ?? "" })), err, h("div", { class: "acts" }, h("button", { class: "primary" }, "Save"), h("button", { type: "button", class: "danger", onclick: remove }, "Delete record"))));
  };

  const add = h("div", { class: "stack" });
  const drawAdd = () => {
    const err = h("p", { class: "err", role: "alert" }), key = uuid(), picker = adding === "sample_weight" ? null : rowPicker(n, []);
    fill(add, segmented(Object.entries(KIND), adding, v => { adding = v; drawAdd(); }, "Kind of record"), h("form", { onsubmit: busy(async ev => {
      const data = readForm(ev.target), at = data.occurred_at; delete data.occurred_at; const rows = picker?.value(); if (picker && rows.length && rows.length < n) data.rows = rows;
      await api("POST", "/events", { kind: adding, occurred_at: at || null, data }, key); toast(`${KIND[adding]} saved`); ctx.changed(); again();
    }, err) }, eventInputs(adding), picker, picker && h("small", { class: "hint" }, "Without a choice it counts for the whole field."), adding !== "observation" && field("Note", h("input", { name: "note" })), field("Time", h("input", { name: "occurred_at", type: "datetime-local", max: now.slice(0, 16), value: now.slice(0, 16) })), err, h("button", { class: "primary wide" }, "Save")));
  };
  drawAdd();

  fill(el, head("Diary", `${water.length} waterings in the last 7 days, ${nf(litres)} litres of water`),
    h("div", { class: "split" }, h("div", {},
      segmented([["all", `All ${events.length}`], ...Object.entries(KIND).map(([k, t]) => [k, `${t} ${counts(k)}`])], filter, v => { filter = v; again(); }, "Filter"),
      days.size ? [...days].map(([day, list]) => h("section", { class: "day" }, h("h2", {}, wall(day).day === wall(now).day ? "Today" : dateText(day), h("small", {}, dayName(day))), h("ul", {}, list.map(entry)))) : h("p", { class: "empty" }, "No records of this kind yet. Add the first one on the right.")),
      h("aside", {}, h("section", { class: "block" }, h("h2", {}, "New record"), add),
        tasks.length > 0 && h("section", { class: "block" }, h("h2", {}, "Tasks"), h("ul", { class: "tasks" }, tasks.map(t => h("li", {}, h("span", {}, h("b", {}, t.title), h("small", {}, [t.reason, t.due_date && `due ${dateText(t.due_date)}`].filter(Boolean).join(" · "))), h("button", { onclick: busy(async () => { await api("POST", `/tasks/${t.id}/complete`); toast("Done"); again(); }) }, "Done"))))),
        h("section", { class: "block" }, h("h2", {}, "Field"), h("dl", {}, h("dt", {}, "Variety"), h("dd", {}, profile.cultivar || "–"), h("dt", {}, "Planted"), h("dd", {}, profile.transplant_date ? dateText(profile.transplant_date) : "–"), h("dt", {}, "Rows"), h("dd", {}, `${n} × ${nf(profile.row_length_m)} m`), h("dt", {}, "Plants"), h("dd", {}, `${nf(profile.plants_per_row)} per row`)), h("button", { class: "wide", onclick: () => editProfile(profile, () => { ctx.changed(); again(); }) }, "Edit details")))));
}

function editProfile(p, done) {
  const err = h("p", { class: "err", role: "alert" }), opts = [...new Set([...(p.supported_harvest_cultivars ?? []), p.cultivar].filter(Boolean))];
  const d = dialog("Field details", h("form", { onsubmit: busy(async e => {
    const v = Object.fromEntries(new FormData(e.target)), c = {}; for (const [k, x] of Object.entries(v)) { const val = ["cultivar", "transplant_date", "name"].includes(k) ? x : x === "" ? null : +x; if (val != null && val !== "" && val !== p[k]) c[k] = val; }
    if (Object.keys(c).length) await api("PATCH", "/field/profile", { changes: c }); d.close(); toast("Field details saved"); done();
  }, err) }, field("Field name", h("input", { name: "name", value: p.name ?? "" })), h("div", { class: "two" }, field("Variety", h("select", { name: "cultivar" }, opts.map(o => h("option", { value: o, selected: o === p.cultivar }, o)))), field("Planting date", h("input", { type: "date", name: "transplant_date", value: p.transplant_date ?? "" })),
    field("Number of rows", num("row_count", p.row_count, { step: 1 })), field("Row length (m)", num("row_length_m", p.row_length_m)), field("Plants per row", num("plants_per_row", p.plants_per_row, { step: 1 })), field("Trusses per plant", num("trusses_per_plant", p.trusses_per_plant))), err, h("button", { class: "primary" }, "Save")));
}

// ====================================================================== season

export async function season(el) {
  const S = await get("/season"), rows = S.rows, maxW = Math.max(1, ...rows.map(r => r.water_l)), maxC = Math.max(1, ...rows.filter(r => r.own_evidence).map(r => r.crop_kg));
  const less = x => `${nf((1 - x) * 100)}%`, base = r => r.photos ? `The crop estimate uses ${r.photos} photo${r.photos > 1 ? "s" : ""}` : "The crop comes from harvest records";
  const found = rows.filter(r => r.finding).sort((a, b) => (b.finding === "less_water") - (a.finding === "less_water")).map(r => r.finding === "less_water"
    ? [r, `Row ${r.row} got ${less(r.water_vs_middle)} less water than the others`, "The drip line may be blocked, or a watering was not written down."]
    : [r, `Row ${r.row} gives ${less(r.crop_vs_middle)} less crop with the same water`, `${base(r)}. Take one more photo to be sure, then look at the plants.`]);
  const bar = (v, max, cls, off) => off ? h("span", { class: "none" }, off) : h("span", { class: `meter ${cls}` }, h("i", {}, h("em", { style: { width: `${v / max * 100}%` } })), h("b", {}, nf(v)));
  fill(el, head("Season", [S.since && `Since planting on ${dateText(S.since)}`, `${nf(S.water_l)} litres of water in ${S.waterings} waterings`, S.harvested_kg ? `${nf(S.harvested_kg)} kg harvested` : "no harvest yet"].filter(Boolean).join(", ")),
    found.length ? h("ul", { class: "found" }, found.map(([r, a, b]) => h("li", {}, h("a", { href: `#/field/${r.row}` }, h("b", {}, a), h("span", {}, b))))) : h("p", { class: "note calm" }, S.waterings ? "No row stands out." : "Rows are compared here once waterings are recorded."),
    h("table", { class: "season" }, h("thead", {}, h("tr", {}, ["Row", "Water received (litres)", "Crop (kg)", S.harvests && "Picked (kg)"].filter(Boolean).map(t => h("th", { scope: "col" }, t)))),
      h("tbody", {}, rows.map(r => h("tr", { class: r.finding ?? "" }, h("th", { scope: "row" }, r.row), h("td", {}, bar(r.water_l, maxW, "water")), h("td", {}, bar(r.crop_kg, maxC, "crop", !r.own_evidence && "no photo")), S.harvests > 0 && h("td", { class: "num" }, r.harvested_kg ? nf(r.harvested_kg, r.harvested_kg % 1 ? 1 : 0) : "–"))))),
    h("p", { class: "sub" }, "Water is the sum of the recorded waterings, without rain. Crop is what was picked plus the estimate of what still hangs.", S.harvests_without_weight ? ` ${S.harvests_without_weight} harvest records have no weight or count and are left out.` : ""));
}

// ====================================================================== photos

const DISEASE = { Bacterial_spot: "Bacterial spot", Early_blight: "Early blight", Late_blight: "Late blight", Leaf_Mold: "Leaf mold", Septoria_leaf_spot: "Septoria leaf spot", "Spider_mites Two-spotted_spider_mite": "Spider mites", Target_Spot: "Target spot", Tomato_Yellow_Leaf_Curl_Virus: "Yellow leaf curl virus", Tomato_mosaic_virus: "Mosaic virus", healthy: "Healthy" };
const disease = t => { const [plant, name] = (t.label ?? t).split("___"); return /tomato/i.test(plant) ? DISEASE[name] ?? name?.replaceAll("_", " ") : `${t.display ?? t} (not tomato)`; };
const FLAG = { too_dark: "dark", too_bright: "too bright", possibly_blurry: "blurred" };
const warning = w => /not a tomato/.test(w) ? "This may not be a tomato leaf." : /Low confidence/.test(w) ? "The model is not sure. Take a sharper photo, closer to the leaf." : /Tomato fruit/.test(w) ? "There is fruit in the photo. The leaf check needs a close-up of a leaf, so do not trust this result." : w;
const RIPE = { ripe: ["ripe", "#cf2413"], half_ripe: ["turning", "#e58a2b"], raw: ["green", "#6f9630"], rotten: ["rotten", "#4a3a2f"] };
const fruitLine = r => { const c = r.result.ripeness_counts ?? {}; return Object.entries(RIPE).filter(([k]) => c[k]).map(([k, [t]]) => `${c[k]} ${t}`).join(", "); };
const UNIT = { truss: "trusses", plant: "plants", meter: "metres", row: "rows" };

// boxes drawn here, over the untouched photo, in the ripeness colours
function boxed(m, run, big) {
  const box = h("div", { class: "shot", style: { "--ar": m.width / m.height } }, h("img", { src: `api/media/${m.id}/file`, alt: m.row_number ? `Photo of row ${m.row_number}` : "Photo", loading: big ? "eager" : "lazy" }));
  if (run?.task === "fruit" && run.result.detections) { const [w, ht] = run.result.image_size; box.append(h("svg", { viewBox: `0 0 ${w} ${ht}`, preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" }, run.result.detections.map(d => { const [a, b, c, e] = d.box; return h("rect", { x: a, y: b, width: c - a, height: e - b, rx: 10, fill: "none", stroke: RIPE[d.ripeness]?.[1] ?? "#fff", "stroke-width": Math.max(w, ht) / (big ? 160 : 90) }); }))); }
  return box;
}
const caption = (m, runs) => {
  const f = runs.find(r => r.task === "fruit"), l = runs.find(r => r.task === "leaf");
  if (f) return [`${f.effective_count} tomatoes`, fruitLine(f)]; if (l) return [l.correction?.corrected_label ? disease({ label: l.effective_label }) : disease(l.result.top3[0]), l.result.warnings.length ? "result not reliable" : `${nf(l.result.top_score * 100)}% sure`];
  return ["Not checked", ""];
};

export async function photos(el, ctx) {
  const [list, clock, profile] = await Promise.all([get("/media?limit=60"), get("/clock"), get("/field/profile")]), items = await Promise.all(list.map(m => get(`/media/${m.id}`))), n = profile.row_count || 12, again = () => photos(el, ctx).catch(fail);
  const fruit = items.flatMap(m => m.runs.filter(r => r.task === "fruit").slice(0, 1)), total = fruit.reduce((s, r) => s + r.effective_count, 0), up = file => uploadDialog({ rows: n, file, done: () => { ctx.changed(); again(); } });
  const drop = h("button", { class: "drop", onclick: () => up() }, h("b", {}, "Add a photo"), h("span", {}, "or drag it here"));
  for (const t of ["dragover", "dragenter"]) drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add("over"); }); drop.addEventListener("dragleave", () => drop.classList.remove("over")); drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) up(e.dataTransfer.files[0]); });
  fill(el, head("Photos", items.length ? `${nf(total)} tomatoes counted in ${fruit.length} fruit photos` : "No photos yet"),
    h("div", { class: "gallery" }, drop, items.map(m => { const [a, b] = caption(m, m.runs), run = m.runs.find(r => r.task === "fruit"); return h("button", { class: "tile", onclick: () => detail(m, n, () => { ctx.changed(); again(); }) }, boxed(m, run), h("span", {}, h("b", {}, a), h("small", {}, [m.row_number && `Row ${m.row_number}`, b].filter(Boolean).join(" · ")))); })));
  if (ctx.id) { const m = items.find(x => x.id === +ctx.id) ?? await get(`/media/${ctx.id}`).catch(() => null); ctx.id = null; if (m) detail(m, n, again); }
}

function detail(m, n, done) {
  const wrap = h("div", { class: "photo" }), d = dialog(m.row_number ? `Row ${m.row_number}` : "Photo", wrap); d.classList.add("wide");
  const analyse = task => busy(async e => { const b = e.currentTarget; b.textContent = "Checking…"; await finish(await api("POST", "/analyses", { media_id: m.id, task, force: true })); m = await get(`/media/${m.id}`); draw(); done(); });
  const draw = () => {
    const f = m.runs.find(r => r.task === "fruit"), l = m.runs.find(r => r.task === "leaf"), err = h("p", { class: "err", role: "alert" }), flags = m.quality.flags;
    fill(wrap, boxed(m, f ?? l, true), h("div", { class: "side" },
      f && [h("p", { class: "big" }, f.effective_count, h("small", {}, "tomatoes")), h("div", { class: "legend" }, Object.entries(RIPE).filter(([k]) => f.result.ripeness_counts?.[k]).map(([k, [t, c]]) => h("span", {}, h("i", { style: { background: c } }), `${f.result.ripeness_counts[k]} ${t}`))), h("p", { class: "sub" }, `The model is ${nf(f.result.mean_detection_confidence * 100)}% sure.${f.correction ? ` You corrected it to ${f.effective_count}; the model had counted ${f.result.count}.` : ""}`),
        h("form", { class: "mini", onsubmit: busy(async e => { const v = readForm(e.target); await api("POST", `/runs/${f.id}/corrections`, { corrected_count: v.count ?? f.effective_count, corrected_ripe_count: v.ripe ?? f.effective_ripe_count }); m = await get(`/media/${m.id}`); toast("Correction saved"); draw(); done(); }, err) }, h("div", { class: "two" }, field("Correct count", num("count", f.effective_count, { step: 1 })), field("Ripe", num("ripe", f.effective_ripe_count, { step: 1 }))), err, h("button", {}, "Correct"))],
      l && [h("h3", {}, l.correction ? disease({ label: l.effective_label }) : disease(l.result.top3[0])), l.result.warnings.map(w => h("p", { class: "note" }, warning(w))), h("div", { class: "bars leaf" }, l.result.top3.map(t => h("div", {}, h("span", {}, disease(t)), h("i", {}, h("em", { style: { width: `${t.score * 100}%` } })), h("b", {}, `${nf(t.score * 100)}%`)))), h("p", { class: "sub" }, "This is a first check, not a diagnosis.")],
      !f && !l && h("p", { class: "sub" }, "This photo has not been checked yet."), flags.length > 0 && h("p", { class: "note" }, `The photo is ${flags.map(x => FLAG[x] ?? x).join(" and ")}. The count may be too low.`),
      h("dl", {}, h("dt", {}, "Taken"), h("dd", {}, m.capture_time ? `${dateText(m.capture_time)} ${hm(m.capture_time)}` : "unknown"), h("dt", {}, "Shows"), h("dd", {}, m.sample_unit ? `${nf(m.sample_amount ?? 1, m.sample_amount % 1 ? 1 : 0)} ${UNIT[m.sample_unit]}` : "not given")),
      h("div", { class: "acts" }, h("button", { onclick: analyse("fruit") }, f ? "Count again" : "Count tomatoes"), h("button", { onclick: analyse("leaf") }, "Check the leaf"))));
  };
  draw();
}

async function finish(job) {
  for (let i = 0; i < 80 && ["queued", "running"].includes(job.status); i++) { await new Promise(r => setTimeout(r, 700)); job = await get(`/jobs/${job.id}`); }
  if (job.status === "failed") throw new Error("The photo could not be checked. Try again later."); if (job.status !== "succeeded") toast("Still checking. The result will appear here."); return job;
}

export function uploadDialog({ row = null, rows = 12, file = null, done }) {
  const err = h("p", { class: "err", role: "alert" }), input = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", capture: "environment", hidden: true }), pick = h("button", { type: "button", class: "drop", onclick: () => input.click() }), amount = num("sample_amount", 1);
  let kind = "fruit"; const cover = h("div", { class: "two" }, field("How many are visible?", amount), field("Unit", h("select", { name: "sample_unit" }, Object.entries(UNIT).map(([v, t]) => h("option", { value: v }, t)))));
  const show = f => { file = f; fill(pick, f ? h("img", { src: URL.createObjectURL(f), alt: "Chosen photo" }) : [h("b", {}, "Choose a photo"), h("span", {}, "JPG, PNG or WEBP")]); }; show(file); input.onchange = () => input.files[0] && show(input.files[0]);
  const d = dialog("Add a photo", h("form", { onsubmit: busy(async e => {
    if (!file) throw new Error("Choose a photo first."); const v = new FormData(e.target), f = new FormData(); f.append("file", file); f.append("kind_hint", kind); if (v.get("row_number")) f.append("row_number", v.get("row_number")); if (kind === "fruit") { f.append("sample_unit", v.get("sample_unit")); f.append("sample_amount", v.get("sample_amount") || "1"); }
    const clock = await get("/clock"); f.append("capture_time", clock.replay_now); const b = e.submitter; b.textContent = "Uploading…"; const m = await api("POST", "/media", f); b.textContent = "Checking…";
    try { await finish(await api("POST", "/analyses", { media_id: m.id, task: kind })); } finally { b.textContent = "Upload and check"; } d.close(); toast(m.duplicate ? "This photo was already uploaded" : "Photo checked"); done(m);
  }, err) }, pick, input, segmented([["fruit", "Tomatoes"], ["leaf", "Leaf"]], kind, v => { kind = v; cover.hidden = v !== "fruit"; }, "What is in the photo?"), field("Row", h("select", { name: "row_number" }, h("option", { value: "" }, "I don't know"), Array.from({ length: rows }, (_, i) => h("option", { value: i + 1, selected: row === i + 1 }, `Row ${i + 1}`)))), cover, err, h("button", { class: "primary wide" }, "Upload and check")));
}

// ====================================================================== model

const FEATURE = { dried_6h: "Drying, last 6 hours", dried_24h: "Drying, last 24 hours", dried_48h: "Drying, last 48 hours", hours_since_wet: "Hours since wetting", wet_72h: "Wetting, last 72 hours", moisture: "Moisture", air_temp_24h: "Air temperature", soil_temp_24h: "Soil temperature", pressure_change_24h: "Pressure change" };
const STAGE = { champion: "live", shadow: "in shadow", rejected: "rejected", retired: "retired" };
const why = r => /^first/.test(r ?? "") ? "first model" : /^drift/.test(r) ? `inputs drifted: ${r.slice(6).split(",").map(x => FEATURE[x.trim()]?.toLowerCase() ?? x.trim()).join(", ")}` : /^schedule/.test(r) ? "weekly training" : /^age/.test(r) ? "the model got old" : /error|mae/i.test(r) ? "the error grew" : r;
function eventText(e) {
  const d = e.details, m = d.challenger_mae != null ? `error ${nf(d.challenger_mae, 3)}, live model ${nf(d.champion_mae, 3)}` : "";
  return { deployed: `v${d.version} went live`, retrained: `v${d.version} trained and put in shadow`, promoted: `v${d.version} went live: ${m}`, rejected: `v${d.version} rejected, not clearly better: ${m || "too little data to compare"}`, rollback: `Rolled back to v${d.version}`, data_rejected: "Sensor data broken, forecasts and training stopped", data_ok: "Sensor data is good again, forecasts resumed", gate_failed: "The new model did not beat the simple rule and was not taken" }[e.kind] ?? e.message;
}
const dayMs = s => wall(s).day;

// the clock can be moved back: show the versions and events as they stood at field time `now`
function asOf(m, now) {
  if (!m.versions) return m; const day = now.slice(0, 10), past = t => t && t <= now;
  const versions = m.versions.filter(v => past(v.serving_from) || past(v.shadow_from)).map(v => {
    const from = past(v.serving_from) ? v.serving_from : null, until = past(v.serving_until) ? v.serving_until : null;
    const stage = from ? (until ? "retired" : "champion") : v.stage === "rejected" && dayMs(now) - dayMs(v.shadow_from) >= m.settings.shadow_days ? "rejected" : "shadow";
    return { ...v, serving_from: from, serving_until: until, stage };
  });
  return { ...m, versions, last_tick: past(m.last_tick) ? m.last_tick : now, events: m.events.filter(e => past(e.field_time)), daily: m.daily.filter(d => d.day <= day), shadow: m.shadow && past(m.shadow.since) ? m.shadow : null };
}

export async function model(el, ctx) {
  const [raw, clock] = await Promise.all([get("/ml/status"), get("/clock")]), m = asOf(raw, clock.replay_now.slice(0, 19).replace("T", " ")), H = m.health, again = () => model(el, ctx).catch(fail);
  const later = () => setTimeout(() => { if (el.classList.contains("model") && !el.hidden && !document.querySelector("dialog[open]")) again(); }, 1500);
  if (!H) { later(); return fill(el, head("The model is getting ready", "It appears here after the worker's first round. If it takes long, look at the System page.")); }
  const L = H.live, bad = m.sensor_check !== "ok", days = new Set(m.daily.map(d => d.day)).size, gain = L.persistence_mae && days >= 3 ? 1 - L.mae / L.persistence_mae : null, behind = Date.parse(clock.replay_now.slice(0, 19)) - Date.parse((raw.last_tick ?? "").replace(" ", "T")) > 7 * 36e5, served = m.versions.filter(v => v.serving_from), trial = m.versions.find(v => v.stage === "shadow"), s = m.shadow ?? (trial && { version: trial.version, since: trial.shadow_from, reason: trial.reason }), c = s?.so_far, tried = m.versions.length - 1, out = m.versions.filter(v => v.stage === "rejected").length;
  const title = bad ? "Forecasts stopped, sensor data is broken" : `v${H.version} is live`;
  const sub = behind ? `Catching up, now at ${dateText(raw.last_tick)}…` : bad ? "No forecasts and no training on broken data. It resumes by itself when the data is good again." : gain == null ? "Just started. Its accuracy shows after a few days of results." : gain >= 0.005 ? `${nf(gain * 100)}% more accurate than “no change” over the last 7 days.` : "Not more accurate than “no change” over the last 7 days.";
  if (behind) later();
  fill(el, head(title, sub, h("button", { onclick: busy(() => ctx.advance(168)) }, "Advance 7 days"), served.length > 1 && h("button", { onclick: () => { const d = dialog("Roll back", h("p", {}, `v${H.version} is taken out of service and the version before it comes back.`), h("div", { class: "acts" }, h("button", { class: "primary", onclick: busy(async () => { const r = await api("POST", "/ml/rollback"); d.close(); toast(`v${r.serving} is live again`); again(); }) }, "Roll back"), h("button", { onclick: () => d.close() }, "Cancel"))); } }, "Roll back")),
    h("div", { class: "figures" }, [["Error, last 7 days", nf(L.mae, 2), "points", H.expected_mae != null && `${nf(H.expected_mae, 2)} expected from training`], ["Error of “no change”", nf(L.persistence_mae, 2), "points", "at the same forecast times"], ["Results inside the range", L.coverage == null ? "–" : `${nf(L.coverage * 100)}%`, "", "target 80%"], ["New models rejected", nf(out), tried ? `/ ${tried}` : "", "never went live"]].map(([a, b, u, n]) => h("div", {}, h("span", {}, a), h("strong", {}, b, u && b !== "–" && h("small", {}, u)), h("span", {}, n)))),
    days >= 3 && block("Daily error and versions", null, life(m)),
    h("div", { class: "cols" },
      s ? block(`v${s.version} in shadow`, `Forecasts the same hours since ${dateText(s.since)}; the grower does not see it. Reason: ${why(s.reason)}.`, c?.n ? [h("div", { class: "bars leaf" }, [["Live", c.champion_mae], [`v${s.version}`, c.challenger_mae]].map(([t, v]) => h("div", {}, h("span", {}, t), h("i", {}, h("em", { style: { width: `${v / Math.max(c.champion_mae, c.challenger_mae) * 100}%` } })), h("b", {}, nf(v, 3))))), h("p", { class: "sub" }, `${nf(c.probability_better * 100)}% likely to be better. To go live it needs ${nf(m.settings.promote_probability * 100)}% and at least ${m.settings.shadow_days} days.`)] : h("p", { class: "sub" }, "No results to compare yet."))
        : block("No model in shadow", "If the error grows or the inputs drift, a new model is trained and tested here first."),
      drift(H, m.settings)),
    block("What happened", null, h("ol", { class: "log" }, m.events.slice(0, 14).map(e => h("li", {}, h("time", {}, `${dateText(e.field_time)}`), h("span", {}, eventText(e), e.kind === "retrained" && h("small", {}, why(e.details.reason ?? m.versions.find(v => v.version === e.details.version)?.reason))))))));
}

// error per day on top, one lane per version below, on the same dates
function life(m) {
  const by = new Map(); m.daily.forEach(d => { const o = by.get(d.day) ?? { n: 0, a: 0, b: 0 }; o.n += d.forecasts; o.a += d.mae * d.forecasts; o.b += d.persistence_mae * d.forecasts; by.set(d.day, o); });
  const days = [...by].map(([k, o]) => ({ t: dayMs(k), k, a: o.a / o.n, b: o.b / o.n })).sort((x, y) => x.t - y.t), end = dayMs(m.last_tick), start = Math.min(dayMs(m.versions[0].serving_from ?? m.last_tick), days[0]?.t ?? end), span = Math.max(7, end - start), last = start + span;
  const host = h("div", { class: "life" });
  const draw = () => {
    const W = host.clientWidth || 900, l = 44, r = 14, top = 22, ch = 190, lane = 24, H = top + ch + 26 + m.versions.length * lane + 6, x = t => l + (t - start) / (span + 1) * (W - l - r), hi = Math.max(0.3, ...days.flatMap(d => [d.a, d.b])) * 1.1, y = v => top + ch - v / hi * ch, step = [1, 2, 7, 14, 28].find(s => span / s * 62 < W - l - r) ?? 28;
    const pts = k => days.map(d => `${x(d.t + 0.5)},${y(d[k])}`).join(" "), marks = []; for (let t = start; t <= last; t += step) marks.push(t); const at = t => { const d = new Date(t * 864e5); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()].slice(0, 3)}`; };
    fill(host, h("div", { class: "legend" }, h("span", {}, h("i", { class: "water" }), "live model"), h("span", {}, h("i", { class: "grey" }), "“no change”")),
      h("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": "Error per day and the time each version was live" }, h("text", { x: 0, y: 12, class: "tick" }, "points"), niceTicks(0, hi, 4).map(v => [h("line", { x1: l, x2: W - r, y1: y(v), y2: y(v), class: v ? "grid" : "base" }), h("text", { x: l - 8, y: y(v) + 4, class: "tick", "text-anchor": "end" }, nf(v, v % 1 ? 1 : 0))]),
        m.versions.filter(v => v.serving_from && dayMs(v.serving_from) > start).map(v => h("line", { x1: x(dayMs(v.serving_from)), x2: x(dayMs(v.serving_from)), y1: top - 8, y2: H - 6, class: "cut" })),
        marks.map(t => h("text", { x: x(t), y: top + ch + 18, class: "tick", "text-anchor": t === start ? "start" : "middle" }, at(t))),
        days.length > 1 ? [h("polyline", { points: pts("b"), class: "same" }), h("polyline", { points: pts("a"), class: "line" })] : days.map(d => [h("circle", { cx: x(d.t + 0.5), cy: y(d.b), r: 4, class: "same-dot" }), h("circle", { cx: x(d.t + 0.5), cy: y(d.a), r: 4, class: "dot" })]),
        m.versions.map((v, i) => { const cy = top + ch + 26 + i * lane + lane / 2, a = v.shadow_from ? dayMs(v.shadow_from) : null, s0 = v.serving_from ? dayMs(v.serving_from) : null, s1 = v.serving_until ? dayMs(v.serving_until) : end + 1, stop = s0 ?? (v.stage === "shadow" ? Math.max(end, a + 0.5) : Math.min(last, a + m.settings.shadow_days)), tail = s0 != null ? x(s1) : x(stop);
          const tag = STAGE[v.stage], room = W - r - tail > 90;
          return h("g", {}, h("text", { x: 0, y: cy + 4, class: v.stage === "champion" ? "ver on" : "ver" }, `v${v.version}`), a != null && h("line", { x1: x(a) + 1, x2: x(stop) - 1, y1: cy, y2: cy, class: "trial" }), s0 != null && h("rect", { x: x(s0), y: cy - 6, width: Math.max(4, x(s1) - x(s0)), height: 12, rx: 3, class: v.stage === "champion" ? "serve on" : "serve" }), h("text", { x: room ? tail + 8 : x(a ?? s0) - 8, y: cy + 4, class: "tick", "text-anchor": room ? "start" : "end" }, v.stage === "champion" && !room ? "" : tag)); })));
  };
  new ResizeObserver(draw).observe(host); return host;
}

function drift(H, set) {
  const f = Object.entries(H.drift.features).sort((a, b) => b[1].used_by_model - a[1].used_by_model || b[1].ks - a[1].ks), used = f.filter(([, v]) => v.used_by_model), n = H.drift.drifted.length;
  return block("Do the inputs still look like the training data?", f.length ? (n >= set.drift_features ? `${n} inputs drifted. A new model is trained at ${set.drift_features}.` : n ? "1 input drifted, which is no alarm on its own." : "Yes, no input has drifted.") : "Shown here once there is enough data.",
    used.length > 0 && h("div", { class: "bars leaf limitline", style: { "--limit": set.drift_ks } }, used.map(([k, v]) => h("div", { title: `Median in training ${nf(v.training_median, 2)}, now ${nf(v.live_median, 2)}` }, h("span", {}, FEATURE[k] ?? k), h("i", {}, h("em", { class: v.ks >= set.drift_ks ? "warn" : "", style: { width: `${v.ks * 100}%` } })), h("b", {}, nf(v.ks, 2)))), h("p", { class: "axis" }, `0 is the same, 1 completely different. The line is the alarm limit, ${nf(set.drift_ks, 2)}`)));
}

// ====================================================================== system

const alertText = (a, o) => ({ worker_down: "The worker is not responding. Photo checks and model monitoring have stopped.", jobs_waiting: `${o.jobs.by_status.queued} checks are waiting.`, jobs_failed: `${o.jobs.by_status.failed} photo checks failed.`, sensor: "The sensor has no data for this hour.", assistant: `The assistant failed to answer ${o.llm.errors} times in the last 24 hours.${/402|balance/i.test(o.llm.last_error ?? "") ? " The DeepSeek balance is used up." : ""}`, api_errors: `The server failed on ${o.requests.errors_5xx} requests in the last 24 hours.`, photo_confidence: "The model is less sure about recent photos. They may differ from earlier ones.", photo_quality: "More than half of the recent photos are dark or blurred.", sensor_rejected: "The sensor data is broken. Moisture forecasts and training have stopped.", model_error: "The moisture forecast error is above the expected level. A new model is trained automatically.", model_drift: "The inputs of the moisture model have drifted from the training data.", model_file: "A model file is missing or damaged." })[a.kind] ?? a.message;
const MODEL = { fruit_detector: "Tomato detector", ripeness_classifier: "Ripeness", leaf_disease: "Leaf check", moisture_forecaster: "Backup moisture forecast" };
const LEVEL = { critical: "critical", warning: "warning", info: "info" };
const table = (heads, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((t, i) => h("th", { class: i ? "r" : "" }, t)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map((c, i) => h("td", { class: i ? "r" : "" }, c)))))));
const ms = v => v == null ? "–" : `${nf(v)} ms`;

export async function system(el, ctx) {
  const o = await get("/monitoring"), again = () => system(el, ctx).catch(fail), J = o.jobs, A = o.alerts, routes = [...o.requests.routes].sort((a, b) => b.count - a.count).slice(0, 8), worst = A.some(a => a.level === "critical"), arm = h("select", { "aria-label": "Task" }, h("option", { value: "fruit" }, "Fruit count"), h("option", { value: "leaf" }, "Leaf check")), armed = Object.entries(J.armed_faults ?? {}).filter(([, v]) => v);
  fill(el, head(worst ? "Needs attention" : A.some(a => a.level === "warning") ? "Running, with things to look at" : "Everything is running", null, h("button", { onclick: again }, "Refresh")),
    A.length > 0 && h("ul", { class: "alarms" }, A.map(a => h("li", { class: a.level }, h("b", {}, LEVEL[a.level]), alertText(a, o)))),
    h("div", { class: "figures" }, [["Worker", o.worker.alive ? "Running" : "Down", "", o.worker.workers[0] ? `${nf(o.worker.workers[0].seen_seconds_ago)} s since last seen` : "never seen"], ["Checks waiting", nf(J.by_status.queued + J.by_status.running), "", `${nf(J.by_status.succeeded)} done, ${nf(J.by_status.failed)} failed`], ["Response time", ms(o.requests.p95_ms), "", `95% of ${nf(o.requests.count)} requests`], ["Assistant", nf(o.llm.calls - o.llm.errors), `/ ${nf(o.llm.calls)}`, "successful calls in 24 hours"]].map(([a, b, u, n]) => h("div", {}, h("span", {}, a), h("strong", {}, b, u && b !== "–" && h("small", {}, u)), h("span", {}, n)))),
    J.recent_failures.length > 0 && block("Failed checks", null, h("ul", { class: "tasks" }, J.recent_failures.map(f => h("li", {}, h("span", {}, h("b", {}, `Photo ${f.media_id}, ${f.task === "fruit" ? "fruit count" : "leaf check"}`), h("small", {}, `${f.attempts} attempts. ${f.last_error}`)), h("button", { onclick: busy(async () => { await api("POST", `/jobs/${f.id}/retry`); toast("Back in the queue"); again(); }) }, "Try again"))))),
    h("div", { class: "cols" }, block("Most used requests", null, table(["Request", "Count", "Median", "95%"], routes.map(r => [h("code", {}, r.route), nf(r.count), ms(r.p50_ms), ms(r.p95_ms)]))),
      block("Models", null, table(["Model", "Time (95%)", "State"], [...o.models.map(x => [h("span", {}, MODEL[x.name] ?? x.name, h("small", {}, x.version?.split("@").pop()?.slice(0, 10))), /detector/.test(x.name) ? ms(J.latency.fruit?.p95_ms) : /leaf/.test(x.name) ? ms(J.latency.leaf?.p95_ms) : "–", x.ok ? "ready" : x.optional ? "not installed" : "missing"])]))),
    block("Failure drill", "Breaks the next photo check on purpose; the system should retry and recover.", h("div", { class: "acts" }, arm, h("button", { onclick: busy(async () => { await api("POST", "/admin/faults", { task: arm.value, failures: 1 }); toast("The next check will fail once"); again(); }) }, "Add a failure"), armed.length > 0 && h("span", { class: "sub" }, `Failures waiting: ${armed.map(([k, v]) => `${k === "fruit" ? "fruit" : "leaf"} ${v}`).join(", ")}`))));
}
