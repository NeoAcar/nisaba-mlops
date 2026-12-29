// Diary, photos, model and system pages.
import { h, fill, get, api, nf, pct, near, hm, wall, dateTr, dayName, rowList, uuid, toast, fail, busy, rowPicker, field, num, segmented, dialog, niceTicks, AY } from "./lib.js";

const head = (title, sub, ...actions) => h("header", { class: "head" }, h("div", {}, h("h1", {}, title), sub && h("p", { class: "sub" }, sub)), h("div", { class: "acts" }, actions));
const block = (title, note, ...kids) => h("section", { class: "block" }, h("h2", {}, title), note && h("p", { class: "sub" }, note), kids);

// ====================================================================== diary

const KIND = { irrigation: "Sulama", harvest: "Hasat", sample_weight: "Tartım", observation: "Gözlem" };
let filter = "all", adding = "irrigation";

function sentence(e) {
  const d = e.data;
  switch (e.kind) {
    case "irrigation": return [`${nf(d.litres)} litre su`, [d.method === "drip" && "damla sulama", d.duration_minutes && `${nf(d.duration_minutes)} dk`, d.note].filter(Boolean).join(", ")];
    case "harvest": return [[d.fruit_count != null && `${nf(d.fruit_count)} domates`, d.mass_kg != null && `${nf(d.mass_kg, d.mass_kg % 1 ? 1 : 0)} kg`, d.crates != null && `${nf(d.crates)} kasa`].filter(Boolean).join(", ") + " toplandı", d.note];
    case "sample_weight": return [`Ortalama ${nf(d.mean_fruit_mass_g)} g`, d.note || `${nf(d.sampled_fruit_count)} domates tartıldı`];
    default: return [d.note, ""];
  }
}

function eventInputs(kind, d = {}) {
  return { irrigation: () => [h("div", { class: "two" }, field("Litre", num("litres", d.litres, { required: true })), field("Süre (dk)", num("duration_minutes", d.duration_minutes)))],
    harvest: () => [h("div", { class: "two" }, field("Adet", num("fruit_count", d.fruit_count, { step: 1 })), field("Kilo", num("mass_kg", d.mass_kg)))],
    sample_weight: () => [h("div", { class: "two" }, field("Kaç domates", num("sampled_fruit_count", d.sampled_fruit_count, { step: 1, required: true })), field("Toplam gram", num("total_mass_g", d.total_mass_g, { required: true })))],
    observation: () => [field("Ne gördün?", h("textarea", { name: "note", rows: 3, required: true }, d.note ?? ""))] }[kind]();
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
    const save = busy(async ev => { const c = readForm(ev.target); if (picker) { const r = picker.value(); c.rows = r.length === n ? null : r; if (!r.length) throw new Error("En az bir karık seç."); if (c.rows === null && !e.data.rows) delete c.rows; } await api("POST", `/events/${e.id}/corrections`, { changes: c, reason: "Arayüzden düzeltildi" }); d.close(); toast("Kayıt düzeltildi"); ctx.changed(); again(); }, err);
    const remove = busy(async () => { await api("POST", `/events/${e.id}/corrections`, { changes: { delete: true }, reason: "Arayüzden silindi" }); d.close(); toast("Kayıt silindi"); ctx.changed(); again(); }, err);
    const d = dialog(`${KIND[e.kind]}, ${dateTr(e.occurred_at)} ${hm(e.occurred_at)}`, h("form", { onsubmit: save }, eventInputs(e.kind, e.data), picker, e.kind !== "observation" && field("Not", h("input", { name: "note", value: e.data.note ?? "" })), err, h("div", { class: "acts" }, h("button", { class: "primary" }, "Kaydet"), h("button", { type: "button", class: "danger", onclick: remove }, "Kaydı sil"))));
  };

  const add = h("div", { class: "stack" });
  const drawAdd = () => {
    const err = h("p", { class: "err", role: "alert" }), key = uuid(), picker = adding === "sample_weight" ? null : rowPicker(n, []);
    fill(add, segmented(Object.entries(KIND), adding, v => { adding = v; drawAdd(); }, "Kayıt türü"), h("form", { onsubmit: busy(async ev => {
      const data = readForm(ev.target), at = data.occurred_at; delete data.occurred_at; const rows = picker?.value(); if (picker && rows.length && rows.length < n) data.rows = rows;
      await api("POST", "/events", { kind: adding, occurred_at: at || null, data }, key); toast(`${KIND[adding]} kaydedildi`); ctx.changed(); again();
    }, err) }, eventInputs(adding), picker, picker && h("small", { class: "hint" }, "Karık seçmezsen bütün tarla sayılır."), adding !== "observation" && field("Not", h("input", { name: "note" })), field("Zaman", h("input", { name: "occurred_at", type: "datetime-local", max: now.slice(0, 16), value: now.slice(0, 16) })), err, h("button", { class: "primary wide" }, "Kaydet")));
  };
  drawAdd();

  fill(el, head("Günlük", `Son 7 günde ${water.length} sulama, ${nf(litres)} litre su`),
    h("div", { class: "split" }, h("div", {},
      segmented([["all", `Hepsi ${events.length}`], ...Object.entries(KIND).map(([k, t]) => [k, `${t} ${counts(k)}`])], filter, v => { filter = v; again(); }, "Süz"),
      days.size ? [...days].map(([day, list]) => h("section", { class: "day" }, h("h2", {}, wall(day).day === wall(now).day ? "Bugün" : dateTr(day), h("small", {}, dayName(day))), h("ul", {}, list.map(entry)))) : h("p", { class: "empty" }, "Bu türde kayıt yok. Sağdan ilk kaydı ekleyebilirsin.")),
      h("aside", {}, h("section", { class: "block" }, h("h2", {}, "Yeni kayıt"), add),
        tasks.length > 0 && h("section", { class: "block" }, h("h2", {}, "Yapılacaklar"), h("ul", { class: "tasks" }, tasks.map(t => h("li", {}, h("span", {}, h("b", {}, t.title), h("small", {}, [t.reason, t.due_date && `son gün ${dateTr(t.due_date)}`].filter(Boolean).join(" · "))), h("button", { onclick: busy(async () => { await api("POST", `/tasks/${t.id}/complete`); toast("Tamamlandı"); again(); }) }, "Bitti"))))),
        h("section", { class: "block" }, h("h2", {}, "Tarla"), h("dl", {}, h("dt", {}, "Çeşit"), h("dd", {}, profile.cultivar || "–"), h("dt", {}, "Dikim"), h("dd", {}, profile.transplant_date ? dateTr(profile.transplant_date) : "–"), h("dt", {}, "Karık"), h("dd", {}, `${n} × ${nf(profile.row_length_m)} m`), h("dt", {}, "Bitki"), h("dd", {}, `${nf(profile.plants_per_row)} / karık`)), h("button", { class: "wide", onclick: () => editProfile(profile, () => { ctx.changed(); again(); }) }, "Bilgileri düzenle")))));
}

function editProfile(p, done) {
  const err = h("p", { class: "err", role: "alert" }), opts = [...new Set([...(p.supported_harvest_cultivars ?? []), p.cultivar].filter(Boolean))];
  const d = dialog("Tarla bilgileri", h("form", { onsubmit: busy(async e => {
    const v = Object.fromEntries(new FormData(e.target)), c = {}; for (const [k, x] of Object.entries(v)) { const val = ["cultivar", "transplant_date", "name"].includes(k) ? x : x === "" ? null : +x; if (val != null && val !== "" && val !== p[k]) c[k] = val; }
    if (Object.keys(c).length) await api("PATCH", "/field/profile", { changes: c }); d.close(); toast("Tarla bilgileri kaydedildi"); done();
  }, err) }, field("Tarla adı", h("input", { name: "name", value: p.name ?? "" })), h("div", { class: "two" }, field("Çeşit", h("select", { name: "cultivar" }, opts.map(o => h("option", { value: o, selected: o === p.cultivar }, o)))), field("Dikim tarihi", h("input", { type: "date", name: "transplant_date", value: p.transplant_date ?? "" })),
    field("Karık sayısı", num("row_count", p.row_count, { step: 1 })), field("Karık uzunluğu (m)", num("row_length_m", p.row_length_m)), field("Karıkta bitki", num("plants_per_row", p.plants_per_row, { step: 1 })), field("Bitkide salkım", num("trusses_per_plant", p.trusses_per_plant))), err, h("button", { class: "primary" }, "Kaydet")));
}

// ====================================================================== season

export async function season(el) {
  const S = await get("/season"), rows = S.rows, maxW = Math.max(1, ...rows.map(r => r.water_l)), maxC = Math.max(1, ...rows.filter(r => r.own_evidence).map(r => r.crop_kg));
  const less = x => `%${nf((1 - x) * 100)}`, base = r => r.photos ? `Ürün tahmini ${r.photos} fotoğrafa dayanıyor` : "Ürün, hasat kayıtlarından";
  const found = rows.filter(r => r.finding).sort((a, b) => (b.finding === "less_water") - (a.finding === "less_water")).map(r => r.finding === "less_water"
    ? [r, `Karık ${r.row}, diğer karıklardan ${less(r.water_vs_middle)} az su aldı`, "Damla hattı tıkalı olabilir ya da bir sulama deftere yazılmamıştır."]
    : [r, `Karık ${r.row}, az su almadığı halde ${less(r.crop_vs_middle)} az ürün veriyor`, `${base(r)}. Emin olmak için bir fotoğraf daha çek, sonra bitkilere bak.`]);
  const bar = (v, max, cls, off) => off ? h("span", { class: "none" }, off) : h("span", { class: `meter ${cls}` }, h("i", {}, h("em", { style: { width: `${v / max * 100}%` } })), h("b", {}, nf(v)));
  fill(el, head("Sezon", [S.since && `${dateTr(S.since)} dikiminden beri`, `${S.waterings} sulamada ${nf(S.water_l)} litre su`, S.harvested_kg ? `${nf(S.harvested_kg)} kg hasat` : "henüz hasat yok"].filter(Boolean).join(", ")),
    found.length ? h("ul", { class: "found" }, found.map(([r, a, b]) => h("li", {}, h("a", { href: `#/tarla/${r.row}` }, h("b", {}, a), h("span", {}, b))))) : h("p", { class: "note calm" }, S.waterings ? "Karıklar arasında göze çarpan bir fark yok." : "Sulama kaydı girdikçe karıklar burada karşılaştırılacak."),
    h("table", { class: "season" }, h("thead", {}, h("tr", {}, ["Karık", "Aldığı su (litre)", "Verdiği ürün (kg)", S.harvests && "Toplanan (kg)"].filter(Boolean).map(t => h("th", { scope: "col" }, t)))),
      h("tbody", {}, rows.map(r => h("tr", { class: r.finding ?? "" }, h("th", { scope: "row" }, r.row), h("td", {}, bar(r.water_l, maxW, "water")), h("td", {}, bar(r.crop_kg, maxC, "crop", !r.own_evidence && "fotoğrafı yok")), S.harvests > 0 && h("td", { class: "num" }, r.harvested_kg ? nf(r.harvested_kg, r.harvested_kg % 1 ? 1 : 0) : "–"))))),
    h("p", { class: "sub" }, "Su, sulama kayıtlarının toplamı; yağmur dahil değil. Verdiği ürün, toplanan ile dalda kalanın tahmini toplamı.", S.harvests_without_weight ? ` ${S.harvests_without_weight} hasat kaydında kilo ya da adet yok, sayılmadı.` : ""));
}

// ====================================================================== photos

const DISEASE = { Bacterial_spot: "Bakteriyel leke", Early_blight: "Erken yanıklık", Late_blight: "Geç yanıklık", Leaf_Mold: "Yaprak küfü", Septoria_leaf_spot: "Septorya yaprak lekesi", "Spider_mites Two-spotted_spider_mite": "Kırmızı örümcek", Target_Spot: "Hedef leke", Tomato_Yellow_Leaf_Curl_Virus: "Sarı yaprak kıvırcıklık virüsü", Tomato_mosaic_virus: "Mozaik virüsü", healthy: "Sağlıklı" };
const disease = t => { const [plant, name] = (t.label ?? t).split("___"); return /tomato/i.test(plant) ? DISEASE[name] ?? name?.replaceAll("_", " ") : `${t.display ?? t} (domates değil)`; };
const FLAG = { too_dark: "karanlık", too_bright: "çok parlak", possibly_blurry: "bulanık" };
const warning = w => /not a tomato/.test(w) ? "Bu bir domates yaprağı olmayabilir." : /Low confidence/.test(w) ? "Model emin değil. Yaprağı daha yakından, net çek." : /Tomato fruit/.test(w) ? "Fotoğrafta meyve var. Yaprak taraması yakın yaprak ister, bu sonuca güvenme." : w;
const RIPE = { ripe: ["olgun", "#cf2413"], half_ripe: ["dönüyor", "#e58a2b"], raw: ["ham", "#6f9630"], rotten: ["çürük", "#4a3a2f"] };
const fruitLine = r => { const c = r.result.ripeness_counts ?? {}; return Object.entries(RIPE).filter(([k]) => c[k]).map(([k, [t]]) => `${c[k]} ${t}`).join(", "); };
const UNIT = { truss: "salkım", plant: "bitki", meter: "metre", row: "karık" };

// boxes drawn here, over the untouched photo, in the ripeness colours
function boxed(m, run, big) {
  const box = h("div", { class: "shot", style: { "--ar": m.width / m.height } }, h("img", { src: `api/media/${m.id}/file`, alt: m.row_number ? `Karık ${m.row_number} fotoğrafı` : "Fotoğraf", loading: big ? "eager" : "lazy" }));
  if (run?.task === "fruit" && run.result.detections) { const [w, ht] = run.result.image_size; box.append(h("svg", { viewBox: `0 0 ${w} ${ht}`, preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" }, run.result.detections.map(d => { const [a, b, c, e] = d.box; return h("rect", { x: a, y: b, width: c - a, height: e - b, rx: 10, fill: "none", stroke: RIPE[d.ripeness]?.[1] ?? "#fff", "stroke-width": Math.max(w, ht) / (big ? 160 : 90) }); }))); }
  return box;
}
const caption = (m, runs) => {
  const f = runs.find(r => r.task === "fruit"), l = runs.find(r => r.task === "leaf");
  if (f) return [`${f.effective_count} domates`, fruitLine(f)]; if (l) return [l.correction?.corrected_label ? disease({ label: l.effective_label }) : disease(l.result.top3[0]), l.result.warnings.length ? "sonuç güvenilir değil" : `%${nf(l.result.top_score * 100)} emin`];
  return ["İncelenmedi", ""];
};

export async function photos(el, ctx) {
  const [list, clock, profile] = await Promise.all([get("/media?limit=60"), get("/clock"), get("/field/profile")]), items = await Promise.all(list.map(m => get(`/media/${m.id}`))), n = profile.row_count || 12, again = () => photos(el, ctx).catch(fail);
  const fruit = items.flatMap(m => m.runs.filter(r => r.task === "fruit").slice(0, 1)), total = fruit.reduce((s, r) => s + r.effective_count, 0), up = file => uploadDialog({ rows: n, file, done: () => { ctx.changed(); again(); } });
  const drop = h("button", { class: "drop", onclick: () => up() }, h("b", {}, "Fotoğraf ekle"), h("span", {}, "ya da buraya sürükle"));
  for (const t of ["dragover", "dragenter"]) drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add("over"); }); drop.addEventListener("dragleave", () => drop.classList.remove("over")); drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) up(e.dataTransfer.files[0]); });
  fill(el, head("Fotoğraflar", items.length ? `${fruit.length} meyve fotoğrafında ${nf(total)} domates sayıldı` : "Henüz fotoğraf yok"),
    h("div", { class: "gallery" }, drop, items.map(m => { const [a, b] = caption(m, m.runs), run = m.runs.find(r => r.task === "fruit"); return h("button", { class: "tile", onclick: () => detail(m, n, () => { ctx.changed(); again(); }) }, boxed(m, run), h("span", {}, h("b", {}, a), h("small", {}, [m.row_number && `Karık ${m.row_number}`, b].filter(Boolean).join(" · ")))); })));
  if (ctx.id) { const m = items.find(x => x.id === +ctx.id) ?? await get(`/media/${ctx.id}`).catch(() => null); ctx.id = null; if (m) detail(m, n, again); }
}

function detail(m, n, done) {
  const wrap = h("div", { class: "photo" }), d = dialog(m.row_number ? `Karık ${m.row_number}` : "Fotoğraf", wrap); d.classList.add("wide");
  const analyse = task => busy(async e => { const b = e.currentTarget; b.textContent = "İnceleniyor…"; await finish(await api("POST", "/analyses", { media_id: m.id, task, force: true })); m = await get(`/media/${m.id}`); draw(); done(); });
  const draw = () => {
    const f = m.runs.find(r => r.task === "fruit"), l = m.runs.find(r => r.task === "leaf"), err = h("p", { class: "err", role: "alert" }), flags = m.quality.flags;
    fill(wrap, boxed(m, f ?? l, true), h("div", { class: "side" },
      f && [h("p", { class: "big" }, f.effective_count, h("small", {}, "domates")), h("div", { class: "legend" }, Object.entries(RIPE).filter(([k]) => f.result.ripeness_counts?.[k]).map(([k, [t, c]]) => h("span", {}, h("i", { style: { background: c } }), `${f.result.ripeness_counts[k]} ${t}`))), h("p", { class: "sub" }, `Model %${nf(f.result.mean_detection_confidence * 100)} emin.${f.correction ? ` Sen ${f.effective_count} olarak düzelttin, model ${f.result.count} saymıştı.` : ""}`),
        h("form", { class: "mini", onsubmit: busy(async e => { const v = readForm(e.target); await api("POST", `/runs/${f.id}/corrections`, { corrected_count: v.count ?? f.effective_count, corrected_ripe_count: v.ripe ?? f.effective_ripe_count }); m = await get(`/media/${m.id}`); toast("Düzeltme kaydedildi"); draw(); done(); }, err) }, h("div", { class: "two" }, field("Doğru sayı", num("count", f.effective_count, { step: 1 })), field("Olgun", num("ripe", f.effective_ripe_count, { step: 1 }))), err, h("button", {}, "Düzelt"))],
      l && [h("h3", {}, l.correction ? disease({ label: l.effective_label }) : disease(l.result.top3[0])), l.result.warnings.map(w => h("p", { class: "note" }, warning(w))), h("div", { class: "bars leaf" }, l.result.top3.map(t => h("div", {}, h("span", {}, disease(t)), h("i", {}, h("em", { style: { width: `${t.score * 100}%` } })), h("b", {}, `%${nf(t.score * 100)}`)))), h("p", { class: "sub" }, "Bu bir ön tarama, teşhis değil.")],
      !f && !l && h("p", { class: "sub" }, "Bu fotoğraf henüz incelenmedi."), flags.length > 0 && h("p", { class: "note" }, `Fotoğraf ${flags.map(x => FLAG[x] ?? x).join(" ve ")}. Sayı eksik olabilir.`),
      h("dl", {}, h("dt", {}, "Çekildi"), h("dd", {}, m.capture_time ? `${dateTr(m.capture_time)} ${hm(m.capture_time)}` : "bilinmiyor"), h("dt", {}, "Kapsam"), h("dd", {}, m.sample_unit ? `${nf(m.sample_amount ?? 1, m.sample_amount % 1 ? 1 : 0)} ${UNIT[m.sample_unit]}` : "belirtilmedi")),
      h("div", { class: "acts" }, h("button", { onclick: analyse("fruit") }, f ? "Yeniden say" : "Domatesleri say"), h("button", { onclick: analyse("leaf") }, "Yaprağı tara"))));
  };
  draw();
}

async function finish(job) {
  for (let i = 0; i < 80 && ["queued", "running"].includes(job.status); i++) { await new Promise(r => setTimeout(r, 700)); job = await get(`/jobs/${job.id}`); }
  if (job.status === "failed") throw new Error("İnceleme tamamlanamadı. Sistem sayfasından yeniden deneyebilirsin."); if (job.status !== "succeeded") toast("İnceleme sürüyor, sonuç gelince burada görünecek."); return job;
}

export function uploadDialog({ row = null, rows = 12, file = null, done }) {
  const err = h("p", { class: "err", role: "alert" }), input = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", capture: "environment", hidden: true }), pick = h("button", { type: "button", class: "drop", onclick: () => input.click() }), amount = num("sample_amount", 1);
  let kind = "fruit"; const cover = h("div", { class: "two" }, field("Kaç tane görünüyor?", amount), field("Birim", h("select", { name: "sample_unit" }, Object.entries(UNIT).map(([v, t]) => h("option", { value: v }, t)))));
  const show = f => { file = f; fill(pick, f ? h("img", { src: URL.createObjectURL(f), alt: "Seçilen fotoğraf" }) : [h("b", {}, "Fotoğraf seç"), h("span", {}, "JPG, PNG ya da WEBP")]); }; show(file); input.onchange = () => input.files[0] && show(input.files[0]);
  const d = dialog("Fotoğraf ekle", h("form", { onsubmit: busy(async e => {
    if (!file) throw new Error("Önce bir fotoğraf seç."); const v = new FormData(e.target), f = new FormData(); f.append("file", file); f.append("kind_hint", kind); if (v.get("row_number")) f.append("row_number", v.get("row_number")); if (kind === "fruit") { f.append("sample_unit", v.get("sample_unit")); f.append("sample_amount", v.get("sample_amount") || "1"); }
    const clock = await get("/clock"); f.append("capture_time", clock.replay_now); const b = e.submitter; b.textContent = "Yükleniyor…"; const m = await api("POST", "/media", f); b.textContent = "İnceleniyor…";
    try { await finish(await api("POST", "/analyses", { media_id: m.id, task: kind })); } finally { b.textContent = "Yükle ve incele"; } d.close(); toast(m.duplicate ? "Bu fotoğraf zaten yüklüydü" : "Fotoğraf incelendi"); done(m);
  }, err) }, pick, input, segmented([["fruit", "Domates"], ["leaf", "Yaprak"]], kind, v => { kind = v; cover.hidden = v !== "fruit"; }, "Ne çektin?"), field("Karık", h("select", { name: "row_number" }, h("option", { value: "" }, "Bilmiyorum"), Array.from({ length: rows }, (_, i) => h("option", { value: i + 1, selected: row === i + 1 }, `Karık ${i + 1}`)))), cover, err, h("button", { class: "primary wide" }, "Yükle ve incele")));
}

// ====================================================================== model

const FEATURE = { dried_6h: "Son 6 saatte kuruma", dried_24h: "Son 24 saatte kuruma", dried_48h: "Son 48 saatte kuruma", hours_since_wet: "Son ıslanmadan beri saat", wet_72h: "72 saatte ıslanma", moisture: "Nem", air_temp_24h: "Hava sıcaklığı", soil_temp_24h: "Toprak sıcaklığı", pressure_change_24h: "Basınç değişimi" };
const STAGE = { champion: "yayında", shadow: "denemede", rejected: "reddedildi", retired: "emekli" };
const why = r => /^first/.test(r ?? "") ? "ilk model" : /^drift/.test(r) ? `girdiler kaydı: ${r.slice(6).split(",").map(x => FEATURE[x.trim()]?.toLocaleLowerCase("tr") ?? x.trim()).join(", ")}` : /^schedule/.test(r) ? "haftalık eğitim" : /^age/.test(r) ? "model eskidi" : /error|mae/i.test(r) ? "hata arttı" : r;
function eventText(e) {
  const d = e.details, m = d.challenger_mae != null ? `hatası ${nf(d.challenger_mae, 3)}, yayındakinin ${nf(d.champion_mae, 3)}` : "";
  return { deployed: `v${d.version} yayına alındı`, retrained: `v${d.version} eğitildi ve denemeye alındı`, promoted: `v${d.version} yayına geçti: ${m}`, rejected: `v${d.version} reddedildi, açıkça daha iyi değildi: ${m || "karşılaştıracak veri azdı"}`, rollback: `v${d.version} sürümüne geri dönüldü`, data_rejected: "Sensör verisi bozuk, tahmin ve eğitim durduruldu", data_ok: "Sensör verisi düzeldi, tahmin yeniden başladı", gate_failed: "Yeni model basit kuraldan iyi değildi, alınmadı" }[e.kind] ?? e.message;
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
  if (!H) { later(); return fill(el, head("Model yayına hazırlanıyor", "Arka plan işçisi ilk turunu tamamlayınca burada görünecek. Uzun sürerse Sistem sayfasına bak.")); }
  const L = H.live, bad = m.sensor_check !== "ok", days = new Set(m.daily.map(d => d.day)).size, gain = L.persistence_mae && days >= 3 ? 1 - L.mae / L.persistence_mae : null, behind = Date.parse(clock.replay_now.slice(0, 19)) - Date.parse((raw.last_tick ?? "").replace(" ", "T")) > 7 * 36e5, served = m.versions.filter(v => v.serving_from), trial = m.versions.find(v => v.stage === "shadow"), s = m.shadow ?? (trial && { version: trial.version, since: trial.shadow_from, reason: trial.reason }), c = s?.so_far, tried = m.versions.length - 1, out = m.versions.filter(v => v.stage === "rejected").length;
  const title = bad ? "Tahmin durduruldu, sensör verisi bozuk" : `v${H.version} yayında`;
  const sub = behind ? `Döngü yetişiyor, şu an ${dateTr(raw.last_tick)} gününde…` : bad ? "Bozuk veriyle ne tahmin yapılıyor ne de eğitim. Veri düzelince kendiliğinden başlar." : gain == null ? "Yeni başladı. İsabeti birkaç günlük sonuç gelince belli olur." : gain >= 0.005 ? `Son 7 günde “nem değişmez” demekten %${nf(gain * 100)} daha isabetli.` : "Son 7 günde “nem değişmez” demekten daha isabetli değil.";
  if (behind) later();
  fill(el, head(title, sub, h("button", { onclick: busy(() => ctx.advance(168)) }, "7 gün ilerlet"), served.length > 1 && h("button", { onclick: () => { const d = dialog("Önceki sürüme dön", h("p", {}, `v${H.version} yayından kalkar, ondan önce çalışan sürüm geri gelir.`), h("div", { class: "acts" }, h("button", { class: "primary", onclick: busy(async () => { const r = await api("POST", "/ml/rollback"); d.close(); toast(`v${r.serving} yeniden yayında`); again(); }) }, "Geri dön"), h("button", { onclick: () => d.close() }, "Vazgeç"))); } }, "Önceki sürüme dön")),
    h("div", { class: "figures" }, [["Son 7 günün hatası", nf(L.mae, 2), "puan", H.expected_mae != null && `eğitimde beklenen ${nf(H.expected_mae, 2)}`], ["Nem değişmez deseydik", nf(L.persistence_mae, 2), "puan", "aynı tahmin anlarında"], ["Aralığa düşen sonuç", L.coverage == null ? "–" : `%${nf(L.coverage * 100)}`, "", "hedef %80"], ["Reddedilen yeni model", nf(out), tried ? `/ ${tried}` : "", "yayına hiç çıkmadı"]].map(([a, b, u, n]) => h("div", {}, h("span", {}, a), h("strong", {}, b, u && b !== "–" && h("small", {}, u)), h("span", {}, n)))),
    days >= 3 && block("Günlük hata ve sürümler", null, life(m)),
    h("div", { class: "cols" },
      s ? block(`v${s.version} denemede`, `${dateTr(s.since)} gününden beri aynı saatlerde tahmin yapıyor, çiftçi görmüyor. Neden: ${why(s.reason)}.`, c?.n ? [h("div", { class: "bars leaf" }, [["Yayındaki", c.champion_mae], [`v${s.version}`, c.challenger_mae]].map(([t, v]) => h("div", {}, h("span", {}, t), h("i", {}, h("em", { style: { width: `${v / Math.max(c.champion_mae, c.challenger_mae) * 100}%` } })), h("b", {}, nf(v, 3))))), h("p", { class: "sub" }, `Daha iyi olma olasılığı %${nf(c.probability_better * 100)}. Yayına geçmek için %${nf(m.settings.promote_probability * 100)} ve en az ${m.settings.shadow_days} gün gerekiyor.`)] : h("p", { class: "sub" }, "Karşılaştıracak sonuç henüz yok."))
        : block("Denemede model yok", "Hata artarsa ya da girdiler kayarsa yeni model eğitilir ve önce burada denenir."),
      drift(H, m.settings)),
    block("Olanlar", null, h("ol", { class: "log" }, m.events.slice(0, 14).map(e => h("li", {}, h("time", {}, `${dateTr(e.field_time)}`), h("span", {}, eventText(e), e.kind === "retrained" && h("small", {}, why(e.details.reason ?? m.versions.find(v => v.version === e.details.version)?.reason))))))));
}

// error per day on top, one lane per version below, on the same dates
function life(m) {
  const by = new Map(); m.daily.forEach(d => { const o = by.get(d.day) ?? { n: 0, a: 0, b: 0 }; o.n += d.forecasts; o.a += d.mae * d.forecasts; o.b += d.persistence_mae * d.forecasts; by.set(d.day, o); });
  const days = [...by].map(([k, o]) => ({ t: dayMs(k), k, a: o.a / o.n, b: o.b / o.n })).sort((x, y) => x.t - y.t), end = dayMs(m.last_tick), start = Math.min(dayMs(m.versions[0].serving_from ?? m.last_tick), days[0]?.t ?? end), span = Math.max(7, end - start), last = start + span;
  const host = h("div", { class: "life" });
  const draw = () => {
    const W = host.clientWidth || 900, l = 44, r = 14, top = 22, ch = 190, lane = 24, H = top + ch + 26 + m.versions.length * lane + 6, x = t => l + (t - start) / (span + 1) * (W - l - r), hi = Math.max(0.3, ...days.flatMap(d => [d.a, d.b])) * 1.1, y = v => top + ch - v / hi * ch, step = [1, 2, 7, 14, 28].find(s => span / s * 62 < W - l - r) ?? 28;
    const pts = k => days.map(d => `${x(d.t + 0.5)},${y(d[k])}`).join(" "), marks = []; for (let t = start; t <= last; t += step) marks.push(t); const at = t => { const d = new Date(t * 864e5); return `${d.getUTCDate()} ${AY[d.getUTCMonth()].slice(0, 3)}`; };
    fill(host, h("div", { class: "legend" }, h("span", {}, h("i", { class: "water" }), "yayındaki model"), h("span", {}, h("i", { class: "grey" }), "nem değişmez deseydik")),
      h("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": "Gün gün hata ve sürümlerin yayında kaldığı süreler" }, h("text", { x: 0, y: 12, class: "tick" }, "puan"), niceTicks(0, hi, 4).map(v => [h("line", { x1: l, x2: W - r, y1: y(v), y2: y(v), class: v ? "grid" : "base" }), h("text", { x: l - 8, y: y(v) + 4, class: "tick", "text-anchor": "end" }, nf(v, v % 1 ? 1 : 0))]),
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
  return block("Girdiler eğitimdekine benziyor mu?", f.length ? (n >= set.drift_features ? `${n} girdi kaydı. ${set.drift_features} girdide yeni model eğitilir.` : n ? "1 girdi kaydı, tek başına alarm değil." : "Evet, kayan girdi yok.") : "Yeterli veri birikince burada görünecek.",
    used.length > 0 && h("div", { class: "bars leaf limitline", style: { "--limit": set.drift_ks } }, used.map(([k, v]) => h("div", { title: `Eğitimde ortanca ${nf(v.training_median, 2)}, şimdi ${nf(v.live_median, 2)}` }, h("span", {}, FEATURE[k] ?? k), h("i", {}, h("em", { class: v.ks >= set.drift_ks ? "warn" : "", style: { width: `${v.ks * 100}%` } })), h("b", {}, nf(v.ks, 2)))), h("p", { class: "axis" }, `0 aynı, 1 bambaşka. Çizgi alarm sınırı, ${nf(set.drift_ks, 2)}`)));
}

// ====================================================================== system

const alertTr = (a, o) => ({ worker_down: "Arka plan işçisi yanıt vermiyor. Fotoğraf inceleme ve model takibi durdu.", jobs_waiting: `${o.jobs.by_status.queued} inceleme sırada bekliyor.`, jobs_failed: `${o.jobs.by_status.failed} fotoğraf incelemesi başarısız oldu.`, sensor: "Sensörden bu saat için veri gelmiyor.", assistant: `Asistan son 24 saatte ${o.llm.errors} kez yanıt veremedi.${/402|balance/i.test(o.llm.last_error ?? "") ? " DeepSeek bakiyesi bitmiş." : ""}`, api_errors: `Sunucu son 24 saatte ${o.requests.errors_5xx} isteği tamamlayamadı.`, photo_confidence: "Model son fotoğraflarda daha az emin. Fotoğraflar eskisinden farklı olabilir.", photo_quality: "Son fotoğrafların yarısından çoğu karanlık ya da bulanık.", sensor_rejected: "Sensör verisi bozuk geldi. Nem tahmini ve eğitim durduruldu.", model_error: "Nem tahmininin hatası beklenenin üstünde. Yeni model kendiliğinden eğitilecek.", model_drift: "Nem modelinin girdileri eğitimdekinden uzaklaştı.", model_file: "Bir model dosyası eksik ya da bozuk." })[a.kind] ?? a.message;
const MODEL = { fruit_detector: "Domates bulucu", ripeness_classifier: "Olgunluk", leaf_disease: "Yaprak tarama", moisture_forecaster: "Yedek nem tahmini" };
const LEVEL = { critical: "acil", warning: "uyarı", info: "bilgi" };
const table = (heads, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((t, i) => h("th", { class: i ? "r" : "" }, t)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map((c, i) => h("td", { class: i ? "r" : "" }, c)))))));
const ms = v => v == null ? "–" : `${nf(v)} ms`;

export async function system(el, ctx) {
  const o = await get("/monitoring"), again = () => system(el, ctx).catch(fail), J = o.jobs, A = o.alerts, routes = [...o.requests.routes].sort((a, b) => b.count - a.count).slice(0, 8), worst = A.some(a => a.level === "critical"), arm = h("select", { "aria-label": "Görev" }, h("option", { value: "fruit" }, "Meyve sayımı"), h("option", { value: "leaf" }, "Yaprak tarama")), armed = Object.entries(J.armed_faults ?? {}).filter(([, v]) => v);
  fill(el, head(worst ? "Müdahale gerekiyor" : A.some(a => a.level === "warning") ? "Çalışıyor, bakılacak şeyler var" : "Her şey çalışıyor", null, h("button", { onclick: again }, "Yenile")),
    A.length > 0 && h("ul", { class: "alarms" }, A.map(a => h("li", { class: a.level }, h("b", {}, LEVEL[a.level]), alertTr(a, o)))),
    h("div", { class: "figures" }, [["Arka plan işçisi", o.worker.alive ? "Açık" : "Kapalı", "", o.worker.workers[0] ? `${nf(o.worker.workers[0].seen_seconds_ago)} sn önce göründü` : "hiç görünmedi"], ["Bekleyen inceleme", nf(J.by_status.queued + J.by_status.running), "", `${nf(J.by_status.succeeded)} tamamlandı, ${nf(J.by_status.failed)} başarısız`], ["Yanıt süresi", ms(o.requests.p95_ms), "", `isteklerin %95’i, ${nf(o.requests.count)} istek`], ["Asistan", nf(o.llm.calls - o.llm.errors), `/ ${nf(o.llm.calls)}`, "24 saatte başarılı çağrı"]].map(([a, b, u, n]) => h("div", {}, h("span", {}, a), h("strong", {}, b, u && b !== "–" && h("small", {}, u)), h("span", {}, n)))),
    J.recent_failures.length > 0 && block("Başarısız incelemeler", null, h("ul", { class: "tasks" }, J.recent_failures.map(f => h("li", {}, h("span", {}, h("b", {}, `Fotoğraf ${f.media_id}, ${f.task === "fruit" ? "meyve sayımı" : "yaprak tarama"}`), h("small", {}, `${f.attempts} deneme. ${f.last_error}`)), h("button", { onclick: busy(async () => { await api("POST", `/jobs/${f.id}/retry`); toast("Yeniden sıraya alındı"); again(); }) }, "Yeniden dene"))))),
    h("div", { class: "cols" }, block("En çok kullanılan istekler", null, table(["İstek", "Sayı", "Ortanca", "%95"], routes.map(r => [h("code", {}, r.route), nf(r.count), ms(r.p50_ms), ms(r.p95_ms)]))),
      block("Modeller", null, table(["Model", "Süre (%95)", "Durum"], [...o.models.map(x => [h("span", {}, MODEL[x.name] ?? x.name, h("small", {}, x.version?.split("@").pop()?.slice(0, 10))), /detector/.test(x.name) ? ms(J.latency.fruit?.p95_ms) : /leaf/.test(x.name) ? ms(J.latency.leaf?.p95_ms) : "–", x.ok ? "hazır" : x.optional ? "kurulu değil" : "eksik"])]))),
    block("Arıza tatbikatı", "Sıradaki incelemeyi bilerek bozar; sistem yeniden denemeli ve kendini toparlamalı.", h("div", { class: "acts" }, arm, h("button", { onclick: busy(async () => { await api("POST", "/admin/faults", { task: arm.value, failures: 1 }); toast("Sıradaki inceleme bir kez hata verecek"); again(); }) }, "Bir arıza ekle"), armed.length > 0 && h("span", { class: "sub" }, `Bekleyen arıza: ${armed.map(([k, v]) => `${k === "fruit" ? "meyve" : "yaprak"} ${v}`).join(", ")}`))));
}
