// Small helpers shared by every page: DOM, API, Turkish dates and numbers.
export function h(tag, props = {}, ...kids) {
  const svg = ["svg", "g", "path", "line", "rect", "circle", "polyline", "polygon", "text", "title"].includes(tag) && !(tag === "title" && !props.svg);
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.setAttribute("class", v);
    else if (k === "style" && typeof v === "object") for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
    else if (k in el && !svg && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(Infinity).filter(x => x != null && x !== false).map(x => x instanceof Node ? x : String(x)));
  return el;
}
export const $ = id => document.getElementById(id);
export const fill = (el, ...kids) => { el.replaceChildren(...kids.flat(Infinity).filter(x => x != null && x !== false)); return el; };

const PROBLEMS = [
  [/not reachable/, "Nisaba’nın sunucusuna ulaşılamıyor. Birazdan yeniden dene."],
  [/after the current field time/, "Bu zaman tarla saatinden ileride. Gelecekteki bir iş kaydedilemez."],
  [/not an ISO date/, "Tarih ya da saat okunamadı."], [/litres/, "Kaç litre su verdiğini yaz (0’dan büyük)."],
  [/harvest needs/, "Adet ya da kilo yaz."], [/note is required/, "Ne gördüğünü yaz."],
  [/sampled_fruit_count|total_mass_g/, "Kaç domates tarttığını ve toplam gramı yaz."],
  [/no earlier version/, "Dönülecek daha eski bir sürüm yok."], [/too large/i, "Dosya çok büyük."],
  [/does not exist/, "Bu kayıt ya da karık yok."], [/image|photo/i, "Bu dosya fotoğraf olarak açılamadı. JPG, PNG ya da WEBP dene."],
];
export async function api(method, path, body, key) {
  const form = body instanceof FormData, headers = {};
  if (body && !form) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  let r, data;
  try { r = await fetch("api" + path, { method, headers, body: form ? body : body ? JSON.stringify(body) : undefined }); data = await r.json(); }
  catch { throw new Error(PROBLEMS[0][1]); }
  if (!r.ok) { const raw = data.error || (Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail) || `Hata ${r.status}`; throw new Error(PROBLEMS.find(([re]) => re.test(raw))?.[1] ?? raw); }
  return data;
}
export const get = path => api("GET", path);

export const nf = (x, d = 0) => x == null ? "–" : Number(x).toLocaleString("tr-TR", { minimumFractionDigits: d, maximumFractionDigits: d });
export const pct = (x, d = 1) => x == null ? "–" : `%${nf(x, d)}`;
export const AY = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"];
export const GUN = ["Pazar", "Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi"];
// field times carry their own offset; show the wall clock of the field, never the browser's
export const wall = iso => { const m = /^(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d))?/.exec(iso || ""); return m ? { y: +m[1], mo: +m[2], d: +m[3], h: m[4] ?? "00", mi: m[5] ?? "00", day: Date.UTC(+m[1], +m[2] - 1, +m[3]) / 864e5 } : null; };
export const hm = iso => { const t = wall(iso); return `${t.h}.${t.mi}`; };
export const dayName = iso => GUN[new Date(wall(iso).day * 864e5).getUTCDay()];
export const dateTr = iso => { const t = wall(iso); return t ? `${t.d} ${AY[t.mo - 1]}` : "–"; };
export function near(iso, now) {
  const d = wall(iso).day - wall(now).day, day = { 0: "bugün", 1: "yarın", "-1": "dün" }[d] ?? (d < 0 && d > -7 ? `${-d} gün önce` : dateTr(iso));
  return d < -1 ? day : `${day} ${hm(iso)}`;
}
export const isoLocal = iso => iso?.slice(0, 16);

const ONES = { 1: "i", 2: "yi", 3: "ü", 4: "ü", 5: "i", 6: "yı", 7: "yi", 8: "i", 9: "u" }, TENS = { 1: "u", 2: "yi", 3: "u", 4: "ı", 5: "yi", 6: "ı", 7: "i", 8: "i", 9: "ı" };
export const acc = n => `${n}’${n % 10 ? ONES[n % 10] : n % 100 ? TENS[n / 10 % 10] : "ü"}`;
export function rowList(rows, total) {
  if (!rows?.length || rows.length === total) return "bütün tarla";
  const s = [...rows].sort((a, b) => a - b), out = []; let i = 0;
  while (i < s.length) { let j = i; while (s[j + 1] === s[j] + 1) j++; out.push(j - i > 1 ? `${s[i]}–${s[j]}` : j > i ? `${s[i]}, ${s[j]}` : s[i]); i = j + 1; }
  return `karık ${out.join(", ")}`;
}
export const uuid = () => crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;

let toastTimer;
export function toast(text, action) {
  const t = $("toast"); clearTimeout(toastTimer);
  fill(t, h("span", {}, text), action && h("button", { onclick: () => { t.classList.remove("on"); action.run(); } }, action.label)); t.classList.add("on");
  toastTimer = setTimeout(() => t.classList.remove("on"), action ? 9000 : 4500);
}
export const fail = e => toast(e.message);

// runs an async action with the button disabled, errors go to `at` or to the toast
export const busy = (fn, at) => async e => {
  e?.preventDefault?.(); const b = e?.submitter ?? e?.currentTarget; if (b?.disabled) return; if (b) b.disabled = true; if (at) at.textContent = "";
  try { await fn(e); } catch (x) { at ? at.textContent = x.message : fail(x); } finally { if (b) b.disabled = false; }
};

export function rowPicker(n, chosen, { all = true } = {}) {
  const set = new Set(chosen), cells = [];
  const draw = () => cells.forEach((c, i) => c.setAttribute("aria-pressed", set.has(i + 1)));
  for (let k = 1; k <= n; k++) cells.push(h("button", { type: "button", "aria-label": `Karık ${k}`, onclick: () => { set.has(k) ? set.delete(k) : set.add(k); draw(); } }, k));
  draw();
  const el = h("div", { class: "rowpick", role: "group", "aria-label": "Karıklar" }, cells, all && h("button", { type: "button", class: "all", onclick: () => { const full = set.size === n; set.clear(); if (!full) for (let k = 1; k <= n; k++) set.add(k); draw(); } }, "Hepsi"));
  el.value = () => [...set].sort((a, b) => a - b); return el;
}
export const field = (label, input, hint) => h("label", { class: "f" }, h("span", {}, label), input, hint && h("small", {}, hint));
export const num = (name, value, o = {}) => h("input", { name, type: "number", inputmode: "decimal", min: "0", step: "any", value: value ?? "", ...o });
export const segmented = (options, value, onpick, label) => { const el = h("div", { class: "seg", role: "group", "aria-label": label }, options.map(([v, t]) => h("button", { type: "button", "data-v": v, "aria-pressed": String(v === value), onclick: () => { el.set(v); onpick(v); } }, t))); el.set = v => el.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.v === String(v)))); return el; };

export function dialog(title, ...body) {
  const d = h("dialog", { "aria-label": title }, h("header", {}, h("h2", {}, title), h("button", { class: "x", "aria-label": "Kapat", onclick: () => d.close() }, "×")), h("div", { class: "body" }, body));
  d.addEventListener("close", () => d.remove()); d.addEventListener("click", e => { if (e.target === d) d.close(); }); document.body.append(d); d.showModal(); return d;
}

// ---- tiny charts -------------------------------------------------------------------------
export const niceTicks = (lo, hi, n = 4) => { const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), s = [1, 2, 5, 10].map(x => x * p).find(x => x >= raw), out = []; for (let v = Math.ceil(lo / s - 1e-9) * s; v <= hi + 1e-9; v += s) out.push(+v.toFixed(6)); return out; };
