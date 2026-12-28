"""Nisaba web interface (Streamlit). Talks to the REST API only.

    streamlit run ui/app.py
"""
from __future__ import annotations

import json
import os
import uuid

from pathlib import Path

import httpx
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

API = os.environ.get("NISABA_API_URL", "http://localhost:8000")

st.set_page_config(page_title="Nisaba", page_icon="🍅", layout="wide")


# --------------------------------------------------------------------------- API helpers

@st.cache_resource
def client() -> httpx.Client:
    key = os.environ.get("NISABA_API_KEY")
    return httpx.Client(base_url=API, timeout=300, headers={"X-API-Key": key} if key else None)


def call(method: str, path: str, **kwargs):
    """Returns (data, error_message)."""
    try:
        response = client().request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        return None, f"API unreachable at {API}: {exc}"
    try:
        data = response.json()
    except ValueError:
        data = response.text
    if response.status_code >= 400:
        message = data.get("error") if isinstance(data, dict) else None
        if not message and isinstance(data, dict) and "detail" in data:
            message = json.dumps(data["detail"])
        return None, message or f"HTTP {response.status_code}"
    return data, None


def get(path: str, **params):
    data, error = call("GET", path, params=params)
    if error:
        st.error(error)
    return data


def form_key(name: str) -> str:
    """Stable idempotency key per form until it is submitted successfully."""
    key = f"idem_{name}"
    if key not in st.session_state:
        st.session_state[key] = str(uuid.uuid4())
    return st.session_state[key]


def rotate_key(name: str) -> None:
    st.session_state.pop(f"idem_{name}", None)


def image_bytes(path: str) -> bytes | None:
    try:
        response = client().get(path)
        return response.content if response.status_code == 200 else None
    except httpx.HTTPError:
        return None


def time_frame(rows: list[dict]) -> pd.DataFrame:
    """Rows with ISO 'time' -> frame indexed by field-local wall time (for charts)."""
    df = pd.DataFrame(rows)
    df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
    return df.set_index("time")


# --------------------------------------------------------------------------- sidebar

clock = get("/clock") or {}
with st.sidebar:
    st.title("🍅 Nisaba")
    st.caption("Smart monitoring for one tomato field")
    page = st.radio("Page", ["Tarla", "Assistant", "Field diary", "Photos", "Estimates", "Field & weather",
                             "Model", "Monitoring"],
                    label_visibility="collapsed")
    st.divider()
    st.markdown(f"**Field time (replay)**  \n`{clock.get('replay_now', '?')}`")
    cov = clock.get("sensor_coverage") or {}
    st.caption(f"Sensor replay covers {cov.get('start', '?')[:10]} → {cov.get('end', '?')[:10]}")
    c1, c2, c3 = st.columns(3)
    for col, hours, label in ((c1, 1, "+1 h"), (c2, 6, "+6 h"), (c3, 24, "+1 d")):
        if col.button(label, width="stretch"):
            call("POST", "/clock", json={"advance_hours": hours})
            st.rerun()
    with st.popover("Set field time"):
        new_time = st.text_input("ISO time (field-local)", value=clock.get("replay_now", "")[:19])
        if st.button("Set"):
            _, err = call("POST", "/clock", json={"now": new_time})
            st.error(err) if err else st.rerun()
    st.caption("Sensor and weather data are a historical replay of public datasets, "
               "not live measurements of the photographed plants.")


# --------------------------------------------------------------------------- pages

FIELD_TEMPLATE = Path(__file__).with_name("field_view.html")


def ensure_conversation() -> int | None:
    if "conversation_id" not in st.session_state:
        data, err = call("POST", "/conversations")
        if err:
            st.error(err)
            return None
        st.session_state.conversation_id = data["conversation_id"]
    return st.session_state.conversation_id


def page_twin():
    """Farmer-facing field screen: the digital twin drawn as a field, plus a question box."""
    snap, err = call("GET", "/twin")
    if err:
        st.error(f"Tarla verisi alınamadı: {err}")
        return
    data = json.dumps(snap, ensure_ascii=False).replace("</", "<\\/")
    html = FIELD_TEMPLATE.read_text(encoding="utf-8").replace("__NISABA_DATA__", data)
    rows = len(snap.get("rows", []))
    components.html(html, height=max(1100, 780 + rows * 38), scrolling=True)
    with st.form("ask_field", clear_on_submit=True):
        cols = st.columns([6, 1])
        question = cols[0].text_input("Nisaba'ya sor", placeholder="Örn. 7. karığı en son ne zaman suladım?",
                                      label_visibility="collapsed")
        asked = cols[1].form_submit_button("Sor", width="stretch")
    if asked and question.strip():
        cid = ensure_conversation()
        if cid is None:
            return
        with st.spinner("Nisaba düşünüyor…"):
            data, err = call("POST", f"/conversations/{cid}/messages", json={"text": question, "media_ids": []})
        if err:
            st.error(err)
        else:
            st.session_state["field_answer"] = (question, data["reply"])
            if any(t["tool"].startswith(("record_", "correct_", "update_", "label_")) for t in data["tools_used"]):
                st.rerun()  # a record changed: redraw the field
    if st.session_state.get("field_answer"):
        q, a = st.session_state["field_answer"]
        with st.chat_message("user"):
            st.markdown(q)
        with st.chat_message("assistant"):
            st.markdown(a)


def page_assistant():
    st.header("Assistant")
    cid = ensure_conversation()
    if cid is None:
        return
    top = st.columns([4, 1])
    top[0].caption(f"Conversation #{cid}. Messages and records are stored; they survive a restart.")
    if top[1].button("New conversation"):
        st.session_state.pop("conversation_id")
        st.rerun()

    with st.expander("Attach a photo", expanded=False):
        up = st.file_uploader("Photo", type=["jpg", "jpeg", "png", "webp"], key="chat_upload")
        cols = st.columns(4)
        kind = cols[0].selectbox("Photo shows", ["fruit", "leaf", "unknown"], key="chat_kind")
        row = cols[1].number_input("Row (karık), 0 = unknown", min_value=0, max_value=1000, value=0, key="chat_row")
        unit = cols[2].selectbox("Frame covers", ["", "truss", "plant", "meter"], key="chat_unit",
                                 help="What the photo shows: trusses (salkım), plants or metres of row")
        amount = cols[3].number_input("How many", min_value=0.0, max_value=1000.0, value=1.0, step=0.5,
                                      key="chat_amount")
        if up and st.button("Upload and attach"):
            form = {"kind_hint": kind, "sample_unit": unit or ""}
            if row:
                form["row_number"] = str(int(row))
            if unit:
                form["sample_amount"] = str(amount)
            data, err = call("POST", "/media", files={"file": (up.name, up.getvalue(), up.type)}, data=form)
            if err:
                st.error(err)
            else:
                st.session_state.setdefault("attached", []).append(data["id"])
                st.success(f"Photo #{data['id']} attached" + (" (already uploaded before)" if data["duplicate"] else ""))
        if st.session_state.get("attached"):
            st.info(f"Will be sent with the next message: photos {st.session_state['attached']}")

    history = get(f"/conversations/{cid}") or {"messages": []}
    for m in history["messages"]:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    prompt = st.chat_input("Tell me about watering, harvests, photos, or ask about your field…")
    if prompt:
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Thinking…"):
                data, err = call("POST", f"/conversations/{cid}/messages",
                                 json={"text": prompt, "media_ids": st.session_state.get("attached", [])})
            if err:
                st.error(f"The assistant could not answer: {err}")
            else:
                st.session_state["attached"] = []
                st.markdown(data["reply"])
                if data["tools_used"]:
                    with st.expander(f"Tools used ({len(data['tools_used'])})"):
                        for t in data["tools_used"]:
                            st.markdown(f"**{t['tool']}** {'⚠️ error' if t['is_error'] else ''}")
                            st.code(t["arguments"] or "{}", language="json")
                            st.json(t["result"], expanded=False)


def page_diary():
    st.header("Field diary")
    tabs = st.tabs(["Irrigation", "Harvest", "Weighed sample", "Observation", "Field profile"])
    forms = {
        "irrigation": (tabs[0], [("litres", "number", "Litres"), ("duration_minutes", "number", "Duration (min)"),
                                 ("method", "text", "Method"), ("note", "text", "Note")]),
        "harvest": (tabs[1], [("fruit_count", "int", "Fruit count"), ("mass_kg", "number", "Mass (kg)"),
                              ("note", "text", "Note")]),
        "sample_weight": (tabs[2], [("sampled_fruit_count", "int", "Fruits weighed"),
                                    ("total_mass_g", "number", "Total mass (g)"), ("note", "text", "Note")]),
        "observation": (tabs[3], [("note", "text", "Observation")]),
    }
    for kind, (tab, fields) in forms.items():
        with tab, st.form(f"form_{kind}", clear_on_submit=True):
            values = {}
            for name, typ, label in fields:
                if typ == "number":
                    values[name] = st.number_input(label, min_value=0.0, value=None, step=1.0)
                elif typ == "int":
                    values[name] = st.number_input(label, min_value=0, value=None, step=1)
                else:
                    values[name] = st.text_input(label) or None
            when = st.text_input("When (field-local ISO, blank = now)", value="")
            if st.form_submit_button("Save"):
                body = {"kind": kind, "occurred_at": when or None,
                        "data": {k: v for k, v in values.items() if v not in (None, "")}}
                data, err = call("POST", "/events", json=body, headers={"Idempotency-Key": form_key(kind)})
                if err:
                    st.error(err)
                else:
                    rotate_key(kind)
                    st.success(f"Saved event #{data['id']}" + (" (duplicate submit ignored)" if data["duplicate"] else ""))
    with tabs[4]:
        profile = get("/field/profile") or {}
        with st.form("profile"):
            cols = st.columns(3)
            cultivars = [""] + profile.get("supported_harvest_cultivars", [])
            cur = profile.get("cultivar") or ""
            cultivar = cols[0].selectbox("Cultivar", cultivars if cur in cultivars else cultivars + [cur],
                                         index=(cultivars if cur in cultivars else cultivars + [cur]).index(cur))
            transplant = cols[1].text_input("Transplant date (YYYY-MM-DD)", value=profile.get("transplant_date") or "")
            area = cols[2].number_input("Area (m²)", min_value=0.0, value=profile.get("area_m2"))
            rows = cols[0].number_input("Crop rows", min_value=0, value=profile.get("row_count"), step=1)
            plants = cols[1].number_input("Plants per row", min_value=0, value=profile.get("plants_per_row"), step=1)
            trusses = cols[2].number_input("Trusses per plant", min_value=0.0, value=profile.get("trusses_per_plant"))
            if st.form_submit_button("Save profile"):
                changes = {"cultivar": cultivar or None, "transplant_date": transplant or None, "area_m2": area,
                           "row_count": rows, "plants_per_row": plants, "trusses_per_plant": trusses}
                changes = {k: v for k, v in changes.items() if v not in (None, 0, 0.0) and v != profile.get(k)}
                if changes:
                    data, err = call("PATCH", "/field/profile", json={"changes": changes})
                    st.error(err) if err else st.success(f"Updated: {', '.join(data['changed'])}")
        st.caption("Change history")
        st.dataframe(pd.DataFrame(get("/field/profile/history") or []), hide_index=True, width="stretch")

    st.subheader("Recent events")
    kind = st.selectbox("Kind", ["all", "irrigation", "harvest", "sample_weight", "observation"])
    events = get("/events", **({} if kind == "all" else {"kind": kind}), limit=100) or []
    if events:
        df = pd.DataFrame([{"id": e["id"], "kind": e["kind"], "occurred_at": e["occurred_at"], "source": e["source"],
                            "revision": e["revision"], **e["data"]} for e in events])
        st.dataframe(df, hide_index=True, width="stretch")
        with st.expander("Correct an event"):
            with st.form("correct"):
                event_id = st.number_input("Event id", min_value=1, step=1)
                changes = st.text_input('Changes as JSON, e.g. {"litres": 100}', value="{}")
                delete = st.checkbox("Delete this event")
                reason = st.text_input("Reason")
                if st.form_submit_button("Apply correction"):
                    try:
                        body = {"changes": {**json.loads(changes or "{}"), "delete": delete}, "reason": reason}
                    except json.JSONDecodeError:
                        st.error("Changes must be valid JSON")
                    else:
                        data, err = call("POST", f"/events/{int(event_id)}/corrections", json=body)
                        st.error(err) if err else st.success(f"Event #{data['id']} is now revision {data['revision']}")
    else:
        st.info("No events yet.")
    summary = get("/irrigation/summary") or {}
    st.metric("Total irrigation recorded", f"{summary.get('total_litres', 0)} L", f"{summary.get('event_count', 0)} events")


def page_photos():
    st.header("Photos and analyses")
    with st.form("upload", clear_on_submit=True):
        up = st.file_uploader("Photo", type=["jpg", "jpeg", "png", "webp"])
        cols = st.columns(4)
        kind = cols[0].selectbox("Shows", ["fruit", "leaf", "unknown"])
        sample = cols[1].text_input("Sample label")
        unit = cols[2].selectbox("One photo =", ["", "row", "plant", "truss"])
        capture = cols[3].text_input("Capture time (optional)")
        analyse = st.checkbox("Analyse after upload", value=True)
        if st.form_submit_button("Upload") and up:
            data, err = call("POST", "/media", files={"file": (up.name, up.getvalue(), up.type)},
                             data={"kind_hint": kind, "sample_id": sample, "sample_unit": unit, "capture_time": capture})
            if err:
                st.error(err)
            else:
                st.success(f"Photo #{data['id']} saved" + (" (already existed)" if data["duplicate"] else ""))
                if data["quality"]["flags"]:
                    st.warning(f"Quality flags: {', '.join(data['quality']['flags'])}")
                if analyse and kind in ("fruit", "leaf"):
                    job, err = call("POST", "/analyses", json={"media_id": data["id"], "task": kind})
                    st.error(err) if err else st.info(f"Analysis job #{job['id']} is {job['status']}")

    jobs = get("/jobs", limit=10) or []
    active = [j for j in jobs if j["status"] in ("queued", "running")]
    if active:
        st.info(f"{len(active)} analysis job(s) in progress. ")
        if st.button("Refresh"):
            st.rerun()
    failed = [j for j in jobs if j["status"] == "failed"]
    for j in failed:
        cols = st.columns([5, 1])
        cols[0].error(f"Job #{j['id']} ({j['task']}, photo #{j['media_id']}) failed after {j['attempts']} attempts: "
                      f"{j['last_error']}")
        if cols[1].button("Retry", key=f"retry{j['id']}"):
            call("POST", f"/jobs/{j['id']}/retry")
            st.rerun()

    for item in get("/media", limit=30) or []:
        with st.container(border=True):
            left, right = st.columns([1, 2])
            detail = get(f"/media/{item['id']}") or {}
            runs = detail.get("runs", [])
            fruit_run = next((r for r in runs if r["task"] == "fruit"), None)
            img = image_bytes(f"/runs/{fruit_run['id']}/annotated") if fruit_run and fruit_run["annotated_path"] else None
            left.image(img or image_bytes(f"/media/{item['id']}/file"), width="stretch")
            right.markdown(f"**Photo #{item['id']}** · {item['kind_hint']} · sample `{item['sample_key']}` "
                           f"{'· one ' + item['sample_unit'] if item['sample_unit'] else ''}  \n"
                           f"Uploaded {item['uploaded_at'][:19]} · quality flags: {item['quality']['flags'] or 'none'}")
            bcols = right.columns(3)
            for col, task in ((bcols[0], "fruit"), (bcols[1], "leaf")):
                if col.button(f"Analyse as {task}", key=f"an{task}{item['id']}"):
                    job, err = call("POST", "/analyses", json={"media_id": item["id"], "task": task, "force": True})
                    st.error(err) if err else st.toast(f"Job #{job['id']} {job['status']}")
            for r in runs:
                res = r["result"]
                if r["task"] == "fruit":
                    right.markdown(f"Run #{r['id']} · **{r['effective_count']} visible tomatoes** "
                                   f"(model {res['count']}) · ripeness {res['ripeness_counts']} · "
                                   f"conf {res['mean_detection_confidence']} · {r['latency_ms']:.0f} ms")
                    with right.popover(f"Correct run #{r['id']}"):
                        cc = st.number_input("True count", min_value=0, step=1, key=f"cc{r['id']}",
                                             value=r["effective_count"])
                        cr = st.number_input("True ripe count", min_value=0, step=1, key=f"cr{r['id']}",
                                             value=r["effective_ripe_count"])
                        if st.button("Save correction", key=f"sc{r['id']}"):
                            _, err = call("POST", f"/runs/{r['id']}/corrections",
                                          json={"corrected_count": cc, "corrected_ripe_count": cr})
                            st.error(err) if err else st.rerun()
                else:
                    right.markdown(f"Run #{r['id']} · leaf screen: **{res['top_display']}** ({res['top_score']:.2f})"
                                   f"{' · corrected to ' + r['effective_label'] if r['correction'] else ''}")
                    for w in res["warnings"]:
                        right.warning(w)
                right.caption(f"models: {', '.join(r['model_versions'].values())}")


def page_estimates():
    st.header("Estimates")
    left, right = st.columns(2)
    with left, st.form("quantity"):
        st.subheader("Visible crop quantity")
        runs = [r for r in (get("/runs", task="fruit", limit=50) or [])]
        labels = {f"run #{r['id']} · photo #{r['media_id']} · {r['effective_count']} fruit": r["id"] for r in runs}
        chosen = st.multiselect("Representative samples (one run per sample)", list(labels))
        unit = st.selectbox("Each photo shows one", ["row", "plant", "truss"])
        units = st.number_input("Units in the field (blank = from profile)", min_value=0, value=None, step=1)
        mass = st.number_input("Mean fruit mass g (blank = latest weighed sample)", min_value=0.0, value=None)
        if st.form_submit_button("Estimate"):
            data, err = call("POST", "/estimates/quantity",
                             json={"run_ids": [labels[c] for c in chosen], "unit": unit,
                                   "units_in_field": units or None, "mean_fruit_mass_g": mass or None})
            if err:
                st.error(err)
            else:
                r = data["result"]
                st.metric("Visible fruit in field", r["estimated_visible_fruit"],
                          f"range {r['scenario_range_fruit'][0]}–{r['scenario_range_fruit'][1]}")
                if "estimated_visible_mass_kg" in r:
                    st.metric("Approx. mass", f"{r['estimated_visible_mass_kg']} kg")
                for a in r["assumptions"]:
                    st.caption("• " + a)
    with right, st.form("harvest"):
        st.subheader("First ripe harvest")
        profile = get("/field/profile") or {}
        cultivar = st.selectbox("Cultivar", profile.get("supported_harvest_cultivars", []))
        transplant = st.text_input("Transplant date", value=profile.get("transplant_date") or "")
        if st.form_submit_button("Estimate"):
            data, err = call("POST", "/estimates/first-harvest", json={"cultivar": cultivar,
                                                                       "transplant_date": transplant or None})
            if err:
                st.error(err)
            else:
                r = data["result"]
                if r["status"] == "threshold_reached":
                    st.metric("Estimated first ripe harvest", r["estimated_first_harvest"])
                else:
                    st.metric("Degree-days still needed (°F)", r["remaining_fdd"])
                    st.caption(r.get("message", ""))
                st.progress(min(1.0, r["accumulated_fdd"] / r["target_fdd"]),
                            text=f"{r['accumulated_fdd']:.0f} / {r['target_fdd']:.0f} °F-days")
                for c in r["caveats"]:
                    st.caption("• " + c)
    st.subheader("Saved estimates")
    rows = get("/estimates", limit=50) or []
    st.dataframe(pd.DataFrame([{"id": e["id"], "kind": e["kind"], "as_of": e["as_of"],
                                "method": e["method_version"], "result": json.dumps(e["result"])[:160]}
                               for e in rows]), hide_index=True, width="stretch")


def page_field():
    st.header("Field status and weather")
    status = get("/field/status") or {}
    if status.get("status") != "ok":
        st.warning(status.get("message", f"Sensor status: {status.get('status')}"))
    latest = status.get("latest") or {}
    cols = st.columns(4)
    cols[0].metric("Soil moisture", f"{latest.get('soil_moisture_pct', '–')} %",
                   (status.get("last_24h") or {}).get("soil_moisture_change"))
    cols[1].metric("Soil temperature", f"{latest.get('soil_temperature_c', '–')} °C")
    cols[2].metric("Air temperature", f"{latest.get('air_temperature_c', '–')} °C")
    cols[3].metric("Reading age", f"{status.get('reading_age_minutes', '–')} min")
    rule = status.get("review_rule") or {}
    if rule.get("below_threshold"):
        st.warning(f"Moisture is below the review threshold ({rule['low_moisture_threshold_pct']} %). {rule['origin']}")
    hours = st.slider("History (hours)", 6, 24 * 7, 48)
    series = (get("/field/sensors", hours=hours) or {}).get("series", [])
    if series:
        df = time_frame(series)
        st.line_chart(df[["soil_moisture_pct"]], height=220)
        st.line_chart(df[["soil_temperature_c", "air_temperature_c"]], height=220)
    st.caption(status.get("provenance", ""))
    st.subheader("Forecast available at this field time")
    horizon = st.slider("Horizon (hours)", 12, 240, 72, step=12)
    fc, err = call("GET", "/weather/forecast", params={"horizon_hours": horizon})
    if err:
        st.error(err)
    elif fc:
        s = fc["summary"]
        cols = st.columns(4)
        cols[0].metric("Run (UTC)", fc["run_utc"][:16])
        cols[1].metric("Temp range", f"{s['temperature_min_c']}–{s['temperature_max_c']} °C")
        cols[2].metric("Rain total", f"{s['precipitation_total_mm']} mm")
        cols[3].metric("Missing rain hours", s["precipitation_missing_hours"])
        df = time_frame(fc["hourly"])
        st.line_chart(df[["temperature_c"]], height=200)
        st.bar_chart(df[["precipitation_mm"]], height=160)
        st.caption(fc["provenance"])
    st.subheader("Open tasks")
    for t in get("/tasks") or []:
        cols = st.columns([6, 1])
        cols[0].markdown(f"**#{t['id']} {t['title']}** — {t.get('reason') or ''} "
                         f"{'(due ' + t['due_date'] + ')' if t.get('due_date') else ''}")
        if cols[1].button("Done", key=f"task{t['id']}"):
            call("POST", f"/tasks/{t['id']}/complete")
            st.rerun()


def page_model():
    st.header("Moisture model in production")
    m = get("/ml/status")
    if not m:
        return
    h = m["health"]
    if not h:
        st.info("The production loop has not run yet. Is the worker running?")
        return
    live, limits = h["live"], m["settings"]
    if m["sensor_check"] != "ok":
        st.error(f"Sensor data rejected, forecasts and retraining are paused: {m['sensor_check']}")
    cols = st.columns(5)
    cols[0].metric("In service", f"v{h['version']}", f"trained {h['age_days']} days ago", delta_color="off", delta_arrow="off")
    if live.get("mae") is not None:
        cols[1].metric("Live error (7 days)", f"{live['mae']:.2f} pts", f"expected {h['expected_mae']:.2f}",
                       delta_color="off", delta_arrow="off")
        cols[2].metric("If moisture never changed", f"{live['persistence_mae']:.2f} pts",
                       f"model is {1 - live['mae'] / live['persistence_mae']:.0%} better"
                       if live["mae"] < live["persistence_mae"] else "model is not better",
                       delta_color="normal" if live["mae"] < live["persistence_mae"] else "inverse", delta_arrow="off")
        cols[3].metric("Inside the 10-90 % band", f"{live['coverage']:.0%}", "ideal 80 %", delta_color="off", delta_arrow="off")
    drifted = h["drift"]["drifted"]
    cols[4].metric("Shifted inputs", f"{len(drifted)}", f"alarm at {limits['drift_features']}", delta_color="off", delta_arrow="off")
    st.caption("Labels are free here: 1-48 h after each forecast the sensor shows what really happened. Windows with "
               "watering or rain are left out, because the forecast answers 'if nobody waters'.")

    if m["shadow"]:
        s, r = m["shadow"], m["shadow"]["so_far"]
        text = f"**v{s['version']} is running in shadow** since {s['since'][:10]} ({s['reason']}). "
        text += (f"So far {r['challenger_mae']:.3f} against {r['champion_mae']:.3f} for v{h['version']}, "
                 f"probability better {r['probability_better']:.0%}." if r.get("n") else "No outcomes to compare yet.")
        st.info(text + " Growers only see the version in service.")

    if len(m["daily"]) < 3:
        st.info("The model has just gone live. Let a few days pass to see its error, input shifts and new versions.")
    else:
        st.subheader("Error per day")
        df = pd.DataFrame(m["daily"])
        df["day"] = pd.to_datetime(df["day"])
        g = df.groupby("day").agg(model=("mae", "mean"), baseline=("persistence_mae", "mean"))
        st.line_chart(g.rename(columns={"model": "model in service", "baseline": "moisture stays the same"}),
                      height=260, color=["#2e7d32", "#b0a99a"], y_label="mean absolute error (points)")

    left, right = st.columns(2)
    with left:
        st.subheader("Versions")
        st.dataframe(pd.DataFrame([{"version": f"v{v['version']}", "stage": v["stage"],
                                    "in service": f"{(v['serving_from'] or '–')[:10]} → {(v['serving_until'] or '')[:10]}"
                                    if v["serving_from"] else "never", "why trained": v["reason"],
                                    "decision": v["decision"] or ""} for v in reversed(m["versions"])]),
                     hide_index=True, width="stretch")
        if len([v for v in m["versions"] if v["serving_from"]]) > 1:
            if st.button("Roll back to the previous version"):
                data, err = call("POST", "/ml/rollback")
                st.error(err) if err else st.rerun()
    with right:
        st.subheader("Events")
        st.dataframe(pd.DataFrame([{"field time": e["field_time"][:16], "event": e["message"]} for e in m["events"]]),
                     hide_index=True, width="stretch")
    if h["drift"]["features"]:
        st.subheader("Inputs now against training")
        st.dataframe(pd.DataFrame([{"input": n, "KS distance": v["ks"], "training median": v["training_median"],
                                    "live median": v["live_median"],
                                    "read by the model": "yes" if v["used_by_model"] else "no, context only",
                                    "shifted": "⚠️" if v["ks"] >= limits["drift_ks"] else ""}
                                   for n, v in h["drift"]["features"].items()]), hide_index=True, width="stretch")
    if st.button("Let 7 days pass"):
        call("POST", "/clock", json={"advance_hours": 168})
        st.rerun()
    st.caption(f"Production loop last ran at {m['last_tick'][:16]} field time; the worker catches up in the background.")


def page_monitoring():
    st.header("Monitoring")
    o = get("/monitoring")
    if not o:
        return
    for a in o["alerts"]:
        {"critical": st.error, "warning": st.warning}.get(a["level"], st.info)(a["message"])
    if not o["alerts"]:
        st.success("No active alerts.")
    w, j, r, l = o["worker"], o["jobs"], o["requests"], o["llm"]
    cols = st.columns(5)
    cols[0].metric("Worker", "alive" if w["alive"] else "DOWN")
    cols[1].metric("Queued / running", f"{j['by_status']['queued']} / {j['by_status']['running']}")
    cols[2].metric("Failed jobs", j["by_status"]["failed"])
    cols[3].metric("API p95 (24 h)", f"{r['p95_ms']} ms", f"{r['count']} requests")
    cols[4].metric("LLM p95 (24 h)", f"{l['p95_ms']} ms", f"{l['calls']} calls, {l['errors']} errors")
    left, right = st.columns(2)
    with left:
        st.subheader("Inference latency")
        st.dataframe(pd.DataFrame([{"task": t, **v} for t, v in j["latency"].items()]), hide_index=True)
        st.subheader("Model quality signals")
        q = o["model_quality"]
        st.json(q, expanded=True)
    with right:
        st.subheader("API routes (24 h)")
        st.dataframe(pd.DataFrame(r["routes"]), hide_index=True, width="stretch")
        st.subheader("Assistant tools")
        st.dataframe(pd.DataFrame(l["tools"]), hide_index=True, width="stretch")
        st.caption(f"LLM tokens in/out: {l['input_tokens']} / {l['output_tokens']} · models {l['models']}")
    st.subheader("Data freshness")
    st.json(o["data"], expanded=False)
    st.subheader("Pinned models")
    st.dataframe(pd.DataFrame([{k: m[k] for k in ("name", "version", "license", "optional", "ok")} for m in o["models"]]),
                 hide_index=True)
    st.subheader("Failure drill")
    st.caption("Arm injected failures to show retry, backoff and the failed-job path during a demo.")
    cols = st.columns(3)
    task = cols[0].selectbox("Task", ["fruit", "leaf"])
    n = cols[1].number_input("Next N attempts fail", min_value=0, max_value=10, value=1)
    if cols[2].button("Arm"):
        data, err = call("POST", "/admin/faults", json={"task": task, "failures": int(n)})
        st.error(err) if err else st.success(f"Armed: {data}")
    st.caption(f"Currently armed: {j['armed_faults']}")
    if j["recent_failures"]:
        st.dataframe(pd.DataFrame(j["recent_failures"]), hide_index=True, width="stretch")


{"Tarla": page_twin, "Assistant": page_assistant, "Field diary": page_diary, "Photos": page_photos, "Estimates": page_estimates,
 "Field & weather": page_field, "Model": page_model, "Monitoring": page_monitoring}[page]()
