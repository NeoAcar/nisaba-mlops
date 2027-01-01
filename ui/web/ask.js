// The assistant drawer, available from every page.
import { h, $, fill, get, api, uuid, busy } from "./lib.js";

const TRY = ["When will row 7 dry out?", "How much did I water this week?", "When does the harvest start?"];
const TOOL = { get_field_profile: "field details", update_field_profile: "field details", record_irrigation: "diary", record_harvest: "diary", record_sample_weight: "diary", record_observation: "diary", correct_field_event: "diary", list_field_events: "diary", get_irrigation_history: "watering records", get_field_status: "sensor", get_weather_forecast: "weather forecast", list_photos: "photos", label_photo: "photos", analyze_photo: "photos", get_analysis_history: "photos", correct_analysis: "photos", estimate_quantity: "quantity estimate", get_field_map: "field map", forecast_soil_moisture: "moisture forecast", search_handbook: "handbook", estimate_first_harvest: "harvest estimate", create_review_task: "tasks", list_tasks: "tasks", complete_task: "tasks" };
let id = null, photo = null, onChange = () => {};

// the little markdown the model writes: paragraphs, bold, lists and tables, built as nodes (never as HTML)
function md(text) {
  const inline = s => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map(p => p.startsWith("**") ? h("b", {}, p.slice(2, -2)) : p.startsWith("`") ? h("code", {}, p.slice(1, -1)) : p), out = []; let list = null, rows = null;
  for (const raw of text.split("\n")) {
    const s = raw.trim(), li = /^(?:[-*•]|\d+[.)])\s+(.*)/.exec(s);
    if (/^\|.*\|$/.test(s)) { if (/^[|\s:-]+$/.test(s)) continue; const cells = s.slice(1, -1).split("|").map(c => c.trim()); if (!rows) out.push(h("table", {}, rows = h("tbody"))); rows.append(h("tr", {}, cells.map(c => h(rows.children.length ? "td" : "th", {}, inline(c))))); continue; } rows = null;
    if (li) { if (!list) out.push(list = h("ul")); list.append(h("li", {}, inline(li[1]))); continue; } list = null;
    if (s && !/^-{3,}$/.test(s)) out.push(h("p", {}, inline(s.replace(/^#+\s*/, ""))));
  }
  return out;
}

const bubble = (role, text, tools) => h("div", { class: `msg ${role}` }, role === "user" ? h("p", {}, text.replace(/\n\[Attached photo:[^\]]*\]/g, "")) : md(text), tools?.length > 0 && h("small", { class: "src" }, `Looked at: ${[...new Set(tools.map(t => TOOL[t.tool] ?? t.tool.replaceAll("_", " ")))].join(", ")}`));

async function conversation() { if (!id) { id = (await api("POST", "/conversations")).conversation_id; localStorage.setItem("nisaba-chat", id); } return id; }

export async function openChat(changed) {
  onChange = changed; const el = $("chat"); if (!el.hidden) return closeChat(); el.hidden = false; $("ask").setAttribute("aria-expanded", "true");
  id = +localStorage.getItem("nisaba-chat") || null;
  const log = h("div", { class: "log-msgs", "aria-live": "polite" }), box = h("textarea", { rows: 1, placeholder: "Ask or tell", "aria-label": "Message", required: true }), file = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", hidden: true }), chip = h("div", { class: "chip", hidden: true });
  const greet = () => fill(log, h("div", { class: "hello" }, h("p", {}, "I know your field: its moisture, waterings, photos and forecasts. Tell me what you did and I will write it in the diary."), TRY.map(t => h("button", { onclick: () => send(t) }, t))));
  const clearPhoto = () => { photo = null; chip.hidden = true; };
  const send = async text => {
    if (log.querySelector(".hello")) fill(log); log.append(bubble("user", text)); const wait = h("div", { class: "msg assistant wait" }, h("p", {}, "Looking…")); log.append(wait); log.scrollTop = log.scrollHeight; box.value = ""; box.style.height = ""; form.querySelector(".primary").disabled = true;
    try {
      const media = photo ? [photo.id] : [], r = await api("POST", `/conversations/${await conversation()}/messages`, { text, media_ids: media }, uuid()); clearPhoto(); wait.replaceWith(bubble("assistant", r.reply, r.tools_used));
      if (r.tools_used.some(t => /^(record|correct|update|label|create|complete)_/.test(t.tool))) onChange();
    } catch (e) { wait.replaceWith(h("div", { class: "msg assistant bad" }, h("p", {}, e.message), h("button", { onclick: ev => { ev.currentTarget.parentElement.remove(); log.lastElementChild?.remove(); send(text); } }, "Try again"))); }
    form.querySelector(".primary").disabled = false; log.scrollTop = log.scrollHeight;
  };
  const form = h("form", { onsubmit: e => { e.preventDefault(); if (box.value.trim() && !form.querySelector(".primary").disabled) send(box.value.trim()); } }, chip, h("div", { class: "line" }, h("button", { type: "button", class: "quiet", onclick: () => file.click() }, "Photo"), box, h("button", { class: "primary" }, "Send")), file);
  box.addEventListener("input", () => { box.style.height = "auto"; box.style.height = `${Math.min(140, box.scrollHeight)}px`; });
  box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  file.onchange = busy(async () => { if (!file.files[0]) return; const f = new FormData(); f.append("file", file.files[0]); photo = await api("POST", "/media", f); chip.hidden = false; fill(chip, h("img", { src: `api/media/${photo.id}/file`, alt: "" }), "Photo added", h("button", { type: "button", "aria-label": "Remove the photo", onclick: clearPhoto }, "×")); });
  fill(el, h("header", {}, h("h2", {}, "Ask Nisaba"), h("div", { class: "step" }, h("button", { class: "link", onclick: () => { id = null; localStorage.removeItem("nisaba-chat"); greet(); } }, "New chat"), h("button", { "aria-label": "Close", onclick: closeChat }, "×"))), log, form);
  greet(); box.focus();
  if (id) try { const c = await get(`/conversations/${id}`); if (c.messages.length) { fill(log, c.messages.map(m => bubble(m.role, m.content))); log.scrollTop = log.scrollHeight; } } catch { id = null; localStorage.removeItem("nisaba-chat"); }
}
export function closeChat() { $("chat").hidden = true; $("ask").setAttribute("aria-expanded", "false"); $("ask").focus(); }
addEventListener("keydown", e => { if (e.key === "Escape" && !$("chat").hidden && !document.querySelector("dialog[open]")) { e.stopImmediatePropagation(); closeChat(); } }, true);
