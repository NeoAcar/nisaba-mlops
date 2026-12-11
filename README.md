# Nisaba: Smart Agricultural Monitoring

YZV 448E MLOps (Fall 2026) · Abdullah Vefa Yankın · Emin Acar · Mustafa Kerem Bulut

Nisaba is an end-to-end ML system for one tomato field. A grower logs irrigation, harvests and weighed
samples by chat or form, uploads fruit and leaf photos, and asks questions. An LLM assistant calls tools
that read and write durable field records, run pinned pretrained vision models, scale visible-fruit
counts to the field and estimate the first ripe harvest from accumulated temperature. Every result is
stored with its inputs and model version, and every service is monitored.

The focus is the system around the models (validation, versioning, serving, a job queue, persistence,
monitoring, fault recovery), not training new models.

## Architecture

```mermaid
flowchart LR
  UI[Streamlit UI<br/>chat · forms · photos · monitoring] -->|REST| API[FastAPI]
  API --> AG[Assistant loop<br/>DeepSeek V4.1 Flash, tool calling]
  AG -->|tools| SVC[Services<br/>records · estimates · sensors · weather]
  API --> SVC
  API -->|enqueue| Q[(SQLite<br/>records · jobs · runs · logs)]
  W[Inference worker<br/>sequential, retries] -->|claim job| Q
  W --> M[Pinned models<br/>YOLO26s detector + cls<br/>DINOv2-small leaf]
  SVC --> Q
  SVC --> S[Sensor replay<br/>EcoIrrigate Kolkata]
  SVC --> WX[Open-Meteo Single Runs<br/>ECMWF IFS, cached]
  MON[Monitoring + /metrics] --> Q
```

| Component | Where | Notes |
|---|---|---|
| Field records | `nisaba/records.py` | Profile, irrigation/harvest/sample-weight/observation events, corrections with full history, tasks. Unit/date validation, idempotency keys. |
| Photos | `nisaba/media.py` | Type/size checks, SHA-256 de-duplication, quality flags (dark, bright, blurry). Photos stay local. |
| Job queue + worker | `nisaba/analysis.py`, `nisaba/worker.py` | SQLite queue, one sequential worker, exponential backoff, max attempts, stale-job recovery, heartbeat, fault injection for drills. |
| Vision models | `nisaba/vision.py`, `nisaba/registry.py` | Detector → padded crop → ripeness classifier; DINOv2 leaf screen with a fruit-in-photo guard. Files pinned by HF revision + SHA-256. |
| Estimates | `nisaba/estimates.py`, `quantity.py`, `harvest.py` | Visible-crop scaling (count, kg, scenario range); OSU EM 9305 degree-day first-harvest model. Stored with inputs and method version. |
| Environment | `nisaba/sensors.py`, `nisaba/weather.py` | Replay clock (no future leakage), freshness/staleness, archived forecast runs chosen by publication time. |
| Assistant | `nisaba/agent/` | DeepSeek chat completions with function tools; persisted conversation; every LLM and tool call logged. |
| API / UI | `nisaba/api.py`, `ui/app.py` | REST API with OpenAPI docs at `/docs`; Streamlit UI is a pure API client. |
| Monitoring | `nisaba/monitoring.py` | Latency p50/p95, error rates, queue, worker liveness, LLM tokens, confidence drift vs. evaluation baseline, correction rate, alerts, Prometheus `/metrics`. |

## Quick start

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python --index-strategy unsafe-best-match -r requirements.txt
cp .env.example .env            # then put your DEEPSEEK_API_KEY in .env
.venv/bin/python scripts/bootstrap_assets.py   # pinned models + demo data (verifies SHA-256)
./scripts/run_dev.sh            # API :8000, worker, UI :8501
.venv/bin/python scripts/seed_demo.py          # optional demo history (safe to re-run)
```

Open http://localhost:8501. Set `API_PORT` / `UI_PORT` if the ports are taken.

With Docker: `docker compose up --build` (API, worker and UI as three services sharing a data volume).
The image build fails if a model file does not match the manifest.

`bootstrap_assets.py` copies models from the local `agropilot-research/` folder when present and
otherwise downloads them from Hugging Face at the pinned revision. `--weather` pre-fetches the
forecast runs for the demo window into `data/demo/weather/` (already included).

## Demo walkthrough

0. **Tarla** (default page): the field's digital twin drawn as a field, for growers rather than engineers.
   12 rows (karık); hover a row for its moisture, last watering, estimated fruit and first ripe date; click for the
   calculation behind the count. Toggle 💧 Nem / 🍅 Hasat. The seed plants two problems: row 7's drip line was
   skipped (it shows as dry) and row 7 has a leaf-spot note. Ask "7. karık nasıl?" in the box below the map.
1. **Assistant**: "Bu sabah 7'de 140 litre suladım." The assistant saves event #N and confirms it.
   Then: "Aslında 130 litreydi." It corrects the event and keeps the previous value.
2. **Photos**: upload a row photo (sample label `row-3`, one photo = row). The worker counts visible
   tomatoes and ripeness; correct the count if needed.
3. **Estimates**: pick several row samples; get visible fruit and kg for the field, with assumptions.
   First harvest: cultivar + transplant date give a date, or the remaining degree-days if the forecast is too short.
4. **Field & weather**: replayed soil moisture and the forecast run available at the field time.
   Advance the replay clock from the sidebar.
5. **Monitoring → Failure drill**: arm 3 failures for `fruit`, analyse a photo. The job retries with
   backoff, then fails and raises an alert. Press *Retry* on the Photos page and it succeeds without a duplicate run.
6. **Restart**: stop and start `run_dev.sh`; the diary, analyses and conversation are still there.

## Digital twin (`nisaba/twin.py`)

A rule-based twin, not a physics simulator. Every number has a source:

- **Moisture per row**: the field sensor is the field average; rows differ by a small fixed offset plus a decaying
  bump after row-specific watering (`rows` on irrigation events), re-centred so the row average equals the sensor.
- **Crop stage**: degree-days since transplant (same method as the first-harvest estimate). Truss *k* sets at
  (0.38 + 0.055k)·T and ripens 0.62·T later, so the first truss ripens at the cultivar target T.
- **Photo calibration**: a photo's coloured share (half-ripe + ripe, lowest trusses) is converted into the
  degree-day point where the model shows that share; the difference at the photo's field time is a per-row offset
  that stays with the row, blended with the field average. Photos taken after the current field time are ignored.
  The temperature-only date stays available as `estimate_first_harvest`.
- **Fruit per truss**: from analysed photos labelled with their row and coverage ("this photo shows 2 trusses"),
  blended with the field average; unphotographed rows use the field average. Mass uses the latest weighed sample.
  The field range is ± one standard error of the photo samples.

Photo coverage (`row_number`, `sample_unit` truss/plant/meter, `sample_amount`) also feeds `estimate_quantity`,
which divides each count by what the photo covers and scales by field geometry (rows × row length or
rows × plants × trusses). The assistant asks for coverage when it is missing and shows the calculation chain.

## Soil-moisture forecast (`nisaba/moisture_forecast.py`)

[Chronos-2](https://huggingface.co/amazon/chronos-2) (Apache-2.0, pinned in the model manifest, ~0.2 s per forecast
on CPU, uses CUDA when available) forecasts the hourly field sensor zero-shot from the last 21 days. Watering and
rain jumps are removed from the history first, so the forecast answers "if nobody waters"; each row keeps its
current difference to the field (from the twin). The field map draws the 48 h path with its 10-90 % band, the
alerts name rows that may cross the review threshold, and the assistant calls `forecast_soil_moisture` for
"ne zaman kurur / ne zaman sulamalıyım" questions. `GET /forecast/moisture?row=&horizon_hours=` exposes it.

`python scripts/backtest_moisture.py` (rolling origins every 12 h, 48 h horizon, archived ECMWF runs for the
covariate variant) writes `reports/moisture_backtest.md`. In windows without watering or rain, 21 Feb-18 Mar:

| Method | MAE 1-48 h (points) |
|---|---|
| Chronos-2, jumps removed (used) | 0.221 |
| Chronos-2, jumps removed + forecast air temperature | 0.227 |
| Chronos-2, raw series | 0.239 |
| Repeat yesterday's drying | 0.250 |
| Persistence | 0.321 |

The air-temperature covariate did not help, so it is off by default. p10-p90 coverage is 77 % on that window and
68 % over 27 Jan-22 Apr (intervals are somewhat too narrow).

## Data and models

| Source | Used for | License / caveat |
|---|---|---|
| [ParsaVictor/tomato-ripeness-yolo26](https://huggingface.co/ParsaVictor/tomato-ripeness-yolo26) `c9e792b` | Tomato detector + ripeness classifier | AGPL-3.0 |
| [rodynaemad/plant-disease-dinov2-small](https://huggingface.co/rodynaemad/plant-disease-dinov2-small) `06ebf5e` | Leaf disease screening | CC-BY-SA-4.0; trained on lab-style PlantVillage photos |
| [ParsaVictor/tomato-ripeness-detection](https://huggingface.co/datasets/ParsaVictor/tomato-ripeness-detection) | 16 labelled demo/evaluation photos | Same source collection as the detector |
| [EcoIrrigate Kolkata](https://data.mendeley.com/datasets/8x4v7yy3ds/1) | Soil moisture/temperature replay, daily temperatures | Naive timestamps, read as Asia/Kolkata (assumption) |
| [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api) | Archived ECMWF IFS forecasts | Run used only if published (run + 7 h) before the field time |
| TAGEM *Sebze Zararlıları Zirai Mücadele Teknik Talimatları*; İklim Dostu Çiftlikler *Domates ve Biber Hastalık ve Zararlıları* (Hatay) | `search_handbook`: BM25 over 111 pages, cited by title and page | Public Turkish documents; built with `scripts/build_handbook.py`; no doses are given |
| [amazon/chronos-2](https://huggingface.co/amazon/chronos-2) `29ec376` | Soil-moisture forecast | Apache-2.0; zero-shot, no fine-tuning |
| [OSU EM 9305 Table 6](https://extension.oregonstate.edu/catalog/em-9305-vegetable-degree-day-models-introduction-farmers-gardeners) | First-harvest degree-day targets | Western Oregon calibration; 4 cultivars |

Photos and sensor readings come from unrelated public sources. The demo labels them as such and never
presents them as the same real field.

## Evaluation

`python scripts/evaluate.py` writes `reports/evaluation.md` and `reports/evaluation.json` (also the
drift baseline used by monitoring). Current results on the 16-photo demo sample (CPU):

| Group | Reference | Detected | Matched (IoU ≥ 0.5) | Count MAE | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|
| all | 165 | 164 | 159 | 0.19 | 0.97 | 0.96 |
| greenhouse on-plant | 66 | 65 | 61 | 0.50 | 0.94 | 0.92 |

Detector + ripeness latency: p50 ≈ 130 ms, p95 ≈ 220 ms per photo. Leaf screen: 3/3 PlantVillage
examples correct. These photos come from the detector's own training collection, so the numbers check
integration and latency, not independent field accuracy.

## Tests

```bash
.venv/bin/python -m pytest -q                 # 41 tests, includes real-model tests
.venv/bin/python -m pytest -q -m "not slow"   # skip model loading
```

They cover validation, idempotency, correction history, the job retry/fail/manual-retry path, stale-job
recovery, persistence across reconnects, the assistant tool loop (scripted LLM), forecast run
selection, no future leakage in the replay, estimates, the API and the real models.

## Design decisions and limits

- **SQLite + one worker**: enough for one field, keeps memory predictable on a CPU laptop, and lets
  API, worker and monitoring share state without extra infrastructure. A larger deployment would swap
  in Postgres and a broker without changing the service functions.
- **Numbers come from tools, not the LLM.** The assistant only sees structured results; photos never
  leave the machine. Tool calls are idempotent per call ID, so a retried turn cannot double-record.
- **No irrigation dosing, no diagnosis, no season-yield prediction.** Leaf results are a screening aid;
  quantity estimates are conditional on representative samples; harvest dates are model thresholds.
- The sensor review threshold is the 10th percentile of that sensor's own history, a prompt to look,
  not an agronomic threshold.

## Ethics, privacy, security

Photos and records stay local; only structured results go to the hosted LLM (DeepSeek). The API key is
read from `.env` (git-ignored). Disease screening can be wrong on field photos (domain shift from lab
images) and is labelled as such; growers can correct every model output, and corrections are tracked
as a monitoring signal. The API has no authentication: run it on a trusted network only.

## Team ownership

| Member | Area |
|---|---|
| Abdullah Vefa Yankın | Field data and estimates: records, sensor/weather replay, quantity and first-harvest tools |
| Mustafa Kerem Bulut | Computer vision and serving: model registry, worker, evaluation, versioned predictions |
| Emin Acar | Interface and integration: assistant, API, UI, deployment, monitoring, end-to-end tests |
