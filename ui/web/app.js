// The grower's site: routing and the shell. The 3D field stays alive while other pages are shown.
import { h, $, fill, get, dateText, dayName, hm, fail } from "./lib.js";
import * as field from "./field.js";
import * as pages from "./pages.js";
import { openChat } from "./ask.js";

const ROUTES = { field: ["Field"], diary: ["Diary", pages.diary], season: ["Season", pages.season], photos: ["Photos", pages.photos] };
let current = null, clock = null, loaded = false, stale = true;
const ctx = { id: null, changed: () => { stale = true; } };

fill($("nav"), Object.entries(ROUTES).map(([k, [t]]) => h("a", { href: `#/${k}`, "data-k": k }, t)));
$("ask").onclick = () => openChat(() => { stale = true; show().catch(problem); });

function problem(e) {
  const box = h("div", { class: "empty" }, h("h1", {}, "The field cannot be reached"), h("p", {}, e.message), h("button", { class: "primary", onclick: () => location.reload() }, "Try again"));
  if (current === "field" && loaded) return fail(e); $("page").hidden = false; $("field").hidden = true; fill($("page"), box); console.error(e);
}

async function show() {
  const [k = "field", id] = location.hash.replace(/^#\//, "").split("/"), key = ROUTES[k] ? k : "field", moved = key !== current; current = key; ctx.id = id ?? null;
  document.title = `${ROUTES[key][0]} · Nisaba`; $("nav").querySelectorAll("a").forEach(a => a.dataset.k === key ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  const home = key === "field"; $("field").hidden = !home; $("page").hidden = home; document.body.dataset.page = key;
  if (!home) { field.setActive(false); $("page").className = `page ${key}`; if (moved) { fill($("page"), h("p", { class: "loading" }, "Loading…")); $("page").scrollTop = 0; } await ROUTES[key][1]($("page"), ctx); return; }
  if (stale) { stale = false; await field.load({ animate: loaded ? 900 : 0 }); loaded = true; $("field").classList.add("ready"); }
  field.setActive(true);
  if (id) { history.replaceState(null, "", "#/field"); field.select(+id); }
}

async function tick() {
  const c = await get("/clock"); const moved = clock && c.replay_now !== clock.replay_now; clock = c;
  fill($("clock"), h("span", { class: "wide-only" }, `${dayName(c.replay_now)}, `), `${dateText(c.replay_now)}, ${hm(c.replay_now)}`); if (moved) { stale = true; field.reset(); await show(); }
}

addEventListener("hashchange", () => { document.querySelectorAll("dialog[open]").forEach(d => d.close()); show().catch(problem); });
const look = () => { if (!document.hidden) tick().catch(() => {}); };
setInterval(look, 15000); document.addEventListener("visibilitychange", look);
tick().catch(() => {}); show().catch(problem);
