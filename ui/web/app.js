// Routing, the clock and the shell. The 3D field stays alive while other pages are shown.
import { h, $, fill, get, api, dateTr, dayName, hm, fail, busy, wall } from "./lib.js";
import * as field from "./field.js";
import * as pages from "./pages.js";
import { openChat } from "./ask.js";

const ROUTES = { tarla: ["Tarla"], gunluk: ["Günlük", pages.diary], sezon: ["Sezon", pages.season], fotograflar: ["Fotoğraflar", pages.photos], model: ["Model", pages.model], sistem: ["Sistem", pages.system] };
let current = null, clock = null, loaded = false, stale = true;
const ctx = { id: null, changed: () => { stale = true; }, advance: hours => advance({ advance_hours: hours }) };

fill($("nav"), Object.entries(ROUTES).map(([k, [t]]) => h("a", { href: `#/${k}`, "data-k": k }, t)));
$("ask").onclick = () => openChat(() => { stale = true; show().catch(problem); });

function problem(e) {
  const box = h("div", { class: "empty" }, h("h1", {}, "Tarlaya ulaşılamıyor"), h("p", {}, e.message), h("button", { class: "primary", onclick: () => location.reload() }, "Yeniden dene"));
  if (current === "tarla" && loaded) return fail(e); $("page").hidden = false; $("field").hidden = true; fill($("page"), box); console.error(e);
}

async function show() {
  const [k = "tarla", id] = location.hash.replace(/^#\//, "").split("/"), key = ROUTES[k] ? k : "tarla", moved = key !== current; current = key; ctx.id = id ?? null;
  document.title = `${ROUTES[key][0]} · Nisaba`; $("nav").querySelectorAll("a").forEach(a => a.dataset.k === key ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  const home = key === "tarla"; $("field").hidden = !home; $("page").hidden = home; document.body.dataset.page = key;
  if (!home) { field.setActive(false); $("page").className = `page ${key}`; if (moved) { fill($("page"), h("p", { class: "loading" }, "Yükleniyor…")); $("page").scrollTop = 0; } await ROUTES[key][1]($("page"), ctx); return; }
  if (stale) { stale = false; await field.load({ animate: loaded ? 900 : 0 }); loaded = true; $("field").classList.add("ready"); }
  field.setActive(true);
  if (id) { history.replaceState(null, "", "#/tarla"); field.select(+id); }
}

async function tick(force) {
  const c = await get("/clock"); const moved = clock && c.replay_now !== clock.replay_now; clock = c;
  fill($("clock"), dateTr(c.replay_now), h("span", { class: "wide-only" }, ` ${dayName(c.replay_now)}`), `, ${hm(c.replay_now)}`); if (moved || force) { stale = true; field.reset(); await show(); }
}
async function advance(body) { await api("POST", "/clock", body); await tick(true); }

// ---- clock menu
const menu = h("div", { class: "menu", hidden: true, role: "dialog", "aria-label": "Tarla saati" }); document.body.append(menu);
const closeMenu = () => { menu.hidden = true; $("clock").setAttribute("aria-expanded", "false"); };
$("clock").onclick = () => {
  if (!menu.hidden) return closeMenu(); const b = $("clock").getBoundingClientRect(), c = clock?.sensor_coverage, input = h("input", { type: "datetime-local", "aria-label": "Tarla zamanı", value: clock?.replay_now.slice(0, 16), min: c?.start?.slice(0, 16), max: c?.end?.slice(0, 16) }), err = h("p", { class: "err", role: "alert" });
  fill(menu, h("h2", {}, "Zamanı ilerlet"), h("div", { class: "jumps" }, [[1, "1 saat"], [6, "6 saat"], [24, "1 gün"], [168, "7 gün"]].map(([n, t]) => h("button", { onclick: busy(() => advance({ advance_hours: n }), err) }, `+${t}`))),
    h("form", { onsubmit: busy(async () => { await advance({ now: input.value }); closeMenu(); }, err) }, input, h("button", {}, "Git")), err, h("p", { class: "sub" }, `Sensör ve hava, ${c ? `${dateTr(c.start)} – ${dateTr(c.end)} ${wall(c.end).y}` : "geçmiş"} kayıtlarından yeniden oynatılıyor.`));
  menu.hidden = false; $("clock").setAttribute("aria-expanded", "true"); menu.style.top = `${b.bottom + 6}px`; menu.style.left = `${Math.max(12, Math.min(b.left, innerWidth - 312))}px`;
};
addEventListener("pointerdown", e => { if (!menu.hidden && !menu.contains(e.target) && !$("clock").contains(e.target)) closeMenu(); });
addEventListener("keydown", e => { if (e.key === "Escape" && !menu.hidden) { closeMenu(); $("clock").focus(); } });

addEventListener("hashchange", () => { document.querySelectorAll("dialog[open]").forEach(d => d.close()); show().catch(problem); });
setInterval(() => { if (!document.hidden) tick().catch(() => {}); }, 15000);
tick().catch(() => {}); show().catch(problem);
