// The operators' site: model versions, system health and the replay clock. Served on its own port.
import { h, $, fill, get, api, dateText, hm, fail, busy, wall } from "./lib.js";
import * as pages from "./pages.js";

const ROUTES = { model: ["Model", pages.model], system: ["System", pages.system] };
let current = null, clock = null;
const ctx = { id: null, changed: () => {}, advance: hours => advance({ advance_hours: hours }) };

fill($("nav"), Object.entries(ROUTES).map(([k, [t]]) => h("a", { href: `#/${k}`, "data-k": k }, t)), h("a", { href: `http://${location.hostname}:3000/d/nisaba`, target: "_blank", rel: "noopener" }, "Grafana"));

function problem(e) {
  fill($("page"), h("div", { class: "empty" }, h("h1", {}, "The system cannot be reached"), h("p", {}, e.message), h("button", { class: "primary", onclick: () => location.reload() }, "Try again"))); console.error(e);
}

async function show() {
  const k = location.hash.replace(/^#\//, "").split("/")[0], key = ROUTES[k] ? k : "model", moved = key !== current; current = key;
  document.title = `${ROUTES[key][0]} · Nisaba operations`; $("nav").querySelectorAll("a[data-k]").forEach(a => a.dataset.k === key ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  document.body.dataset.page = key; $("page").className = `page ${key}`; if (moved) { fill($("page"), h("p", { class: "loading" }, "Loading…")); $("page").scrollTop = 0; }
  await ROUTES[key][1]($("page"), ctx);
}

async function tick(force) {
  const c = await get("/clock"), moved = clock && c.replay_now !== clock.replay_now; clock = c;
  fill($("clock"), `${dateText(c.replay_now)}, ${hm(c.replay_now)}`); if (moved || force) await show();
}
async function advance(body) { await api("POST", "/clock", body); await tick(true); }

// ---- clock menu
const menu = h("div", { class: "menu", hidden: true, role: "dialog", "aria-label": "Field clock" }); document.body.append(menu);
const closeMenu = () => { menu.hidden = true; $("clock").setAttribute("aria-expanded", "false"); };
$("clock").onclick = () => {
  if (!menu.hidden) return closeMenu(); const b = $("clock").getBoundingClientRect(), c = clock?.sensor_coverage, input = h("input", { type: "datetime-local", "aria-label": "Field time", value: clock?.replay_now.slice(0, 16), min: c?.start?.slice(0, 16), max: c?.end?.slice(0, 16) }), err = h("p", { class: "err", role: "alert" });
  fill(menu, h("h2", {}, "Move the clock"), h("div", { class: "jumps" }, [[1, "1 hour"], [6, "6 hours"], [24, "1 day"], [168, "7 days"]].map(([n, t]) => h("button", { onclick: busy(() => advance({ advance_hours: n }), err) }, `+${t}`))),
    h("form", { onsubmit: busy(async () => { await advance({ now: input.value }); closeMenu(); }, err) }, input, h("button", {}, "Go")), err, h("p", { class: "sub" }, `Sensor and weather are replayed from the records of ${c ? `${dateText(c.start)} to ${dateText(c.end)} ${wall(c.end).y}` : "the past"}.`));
  menu.hidden = false; $("clock").setAttribute("aria-expanded", "true"); menu.style.top = `${b.bottom + 6}px`; menu.style.left = `${Math.max(12, Math.min(b.left, innerWidth - 312))}px`;
};
addEventListener("pointerdown", e => { if (!menu.hidden && !menu.contains(e.target) && !$("clock").contains(e.target)) closeMenu(); });
addEventListener("keydown", e => { if (e.key === "Escape" && !menu.hidden) { closeMenu(); $("clock").focus(); } });

addEventListener("hashchange", () => { document.querySelectorAll("dialog[open]").forEach(d => d.close()); show().catch(problem); });
setInterval(() => { if (!document.hidden) tick().catch(() => {}); }, 15000);
tick().catch(() => {}); show().catch(problem);
