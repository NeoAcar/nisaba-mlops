// The assistant drawer, available from every page.
import { h, $, fill, get, api, uuid, busy } from "./lib.js";

const TRY = ["Hangi karık önce kuruyacak?", "Bu hafta ne kadar su verdim?", "Hasat ne zaman başlar?"];
const TOOL = { get_field_profile: "tarla bilgileri", update_field_profile: "tarla bilgileri", record_irrigation: "günlük", record_harvest: "günlük", record_sample_weight: "günlük", record_observation: "günlük", correct_field_event: "günlük", list_field_events: "günlük", get_irrigation_history: "sulama kayıtları", get_field_status: "sensör", get_weather_forecast: "hava tahmini", list_photos: "fotoğraflar", label_photo: "fotoğraflar", analyze_photo: "fotoğraflar", get_analysis_history: "fotoğraflar", correct_analysis: "fotoğraflar", estimate_quantity: "miktar tahmini", get_field_map: "tarla haritası", forecast_soil_moisture: "nem tahmini", search_handbook: "el kitabı", estimate_first_harvest: "hasat tahmini", create_review_task: "yapılacaklar", list_tasks: "yapılacaklar", complete_task: "yapılacaklar" };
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

const bubble = (role, text, tools) => h("div", { class: `msg ${role}` }, role === "user" ? h("p", {}, text.replace(/\n\[Attached photo:[^\]]*\]/g, "")) : md(text), tools?.length > 0 && h("small", { class: "src" }, `Baktığı yerler: ${[...new Set(tools.map(t => TOOL[t.tool] ?? t.tool.replaceAll("_", " ")))].join(", ")}`));

async function conversation() { if (!id) { id = (await api("POST", "/conversations")).conversation_id; localStorage.setItem("nisaba-chat", id); } return id; }

export async function openChat(changed) {
  onChange = changed; const el = $("chat"); if (!el.hidden) return closeChat(); el.hidden = false; $("ask").setAttribute("aria-expanded", "true");
  id = +localStorage.getItem("nisaba-chat") || null;
  const log = h("div", { class: "log-msgs", "aria-live": "polite" }), box = h("textarea", { rows: 1, placeholder: "Sor ya da yaz", "aria-label": "Mesaj", required: true }), file = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", hidden: true }), chip = h("div", { class: "chip", hidden: true });
  const greet = () => fill(log, h("div", { class: "hello" }, h("p", {}, "Tarlanı biliyorum: nemi, sulamaları, fotoğrafları ve tahminleri. Söylediğin işleri günlüğe de yazarım."), TRY.map(t => h("button", { onclick: () => send(t) }, t))));
  const clearPhoto = () => { photo = null; chip.hidden = true; };
  const send = async text => {
    if (log.querySelector(".hello")) fill(log); log.append(bubble("user", text)); const wait = h("div", { class: "msg assistant wait" }, h("p", {}, "Bakıyorum…")); log.append(wait); log.scrollTop = log.scrollHeight; box.value = ""; box.style.height = ""; form.querySelector(".primary").disabled = true;
    try {
      const media = photo ? [photo.id] : [], r = await api("POST", `/conversations/${await conversation()}/messages`, { text, media_ids: media }, uuid()); clearPhoto(); wait.replaceWith(bubble("assistant", r.reply, r.tools_used));
      if (r.tools_used.some(t => /^(record|correct|update|label|create|complete)_/.test(t.tool))) onChange();
    } catch (e) { wait.replaceWith(h("div", { class: "msg assistant bad" }, h("p", {}, e.message), h("button", { onclick: ev => { ev.currentTarget.parentElement.remove(); log.lastElementChild?.remove(); send(text); } }, "Yeniden dene"))); }
    form.querySelector(".primary").disabled = false; log.scrollTop = log.scrollHeight;
  };
  const form = h("form", { onsubmit: e => { e.preventDefault(); if (box.value.trim() && !form.querySelector(".primary").disabled) send(box.value.trim()); } }, chip, h("div", { class: "line" }, h("button", { type: "button", class: "quiet", onclick: () => file.click() }, "Fotoğraf"), box, h("button", { class: "primary" }, "Gönder")), file);
  box.addEventListener("input", () => { box.style.height = "auto"; box.style.height = `${Math.min(140, box.scrollHeight)}px`; });
  box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  file.onchange = busy(async () => { if (!file.files[0]) return; const f = new FormData(); f.append("file", file.files[0]); photo = await api("POST", "/media", f); chip.hidden = false; fill(chip, h("img", { src: `api/media/${photo.id}/file`, alt: "" }), "Fotoğraf eklendi", h("button", { type: "button", "aria-label": "Fotoğrafı çıkar", onclick: clearPhoto }, "×")); });
  fill(el, h("header", {}, h("h2", {}, "Nisaba’ya sor"), h("div", { class: "step" }, h("button", { class: "link", onclick: () => { id = null; localStorage.removeItem("nisaba-chat"); greet(); } }, "Yeni sohbet"), h("button", { "aria-label": "Kapat", onclick: closeChat }, "×"))), log, form);
  greet(); box.focus();
  if (id) try { const c = await get(`/conversations/${id}`); if (c.messages.length) { fill(log, c.messages.map(m => bubble(m.role, m.content))); log.scrollTop = log.scrollHeight; } } catch { id = null; localStorage.removeItem("nisaba-chat"); }
}
export function closeChat() { $("chat").hidden = true; $("ask").setAttribute("aria-expanded", "false"); $("ask").focus(); }
addEventListener("keydown", e => { if (e.key === "Escape" && !$("chat").hidden && !document.querySelector("dialog[open]")) { e.stopImmediatePropagation(); closeChat(); } }, true);
