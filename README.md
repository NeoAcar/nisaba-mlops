# Nisaba: smart monitoring for a tomato field

YZV 448E MLOps (Fall 2026) · Abdullah Vefa Yankın · Emin Acar · Mustafa Kerem Bulut

A grower decides every day which row to water, whether a leaf spot matters and when to harvest. The evidence is
scattered over memory, a few photos, one soil sensor and a weather app. Nisaba keeps it in one place, shows the field
as a map, warns **before** a row gets too dry and answers questions, in English or Turkish, from the field's own records.

This is an MLOps project: the work is in the system around the models. How the design follows from the course topics,
with measurements and what did not work, is in **[docs/DESIGN.md](docs/DESIGN.md)**.

| Model | Job | Origin | Kept healthy by |
|---|---|---|---|
| Moisture forecaster | Soil moisture for the next 48 h if nobody waters | **Trained here** on public sensor data (GBDT, 55 KB) | Live error, input drift, automatic retraining, shadow test, rollback |
| Tomato detector + ripeness | Count and grade visible fruit in a photo | Pretrained YOLO26s, pinned | Photo-quality flags, confidence drop, grower corrections |
| Leaf screening | Point out likely leaf diseases | Pretrained DINOv2, pinned | Wrong-scene guard, low-confidence warning |
| Assistant | Turn messages into records, explain the numbers | DeepSeek API | Numbers only from tools, call log; the rest works without it |

## How it fits together

```mermaid
flowchart LR
  subgraph offline [Offline pipeline · DVC]
    RAW[Published sensor file<br/>SHA-256 checked] --> VAL[Validate] --> FE[Hourly table] --> TR[Search + train<br/>MLflow] --> BUN[Model v1]
  end
  subgraph product [Running product]
    UI[Web app<br/>3D field twin · three.js] -->|REST| API[FastAPI]
    API <--> DB[(SQLite<br/>records, jobs, forecasts,<br/>versions, logs)]
    W[Worker] <--> DB
    W --> VIS[Photo models]
    W --> LOOP[Model loop<br/>check data · log · label · monitor<br/>retrain · shadow · promote]
    API --> LLM[Assistant tools]
  end
  BUN --> API
  LOOP -->|new version| API
```

## Quick start

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python --index-strategy unsafe-best-match -r requirements.txt
cp .env.example .env                           # put your DEEPSEEK_API_KEY in .env (only the assistant needs it)
.venv/bin/python scripts/bootstrap_assets.py   # pinned photo models, 120 MB, SHA-256 checked
./scripts/run_dev.sh                           # API :8000, worker, UI :8501
.venv/bin/python scripts/seed_demo.py          # demo history, safe to run twice
```

Open http://localhost:8501 for the grower's site and http://localhost:8502 for the operators' site (model versions, system
health, replay clock). Set `API_PORT` / `UI_PORT` / `ADMIN_PORT` if the ports are taken.

Docker: run the `bootstrap_assets.py` step, then `docker compose up --build`. One image runs four services: API
(2 processes), worker, UI and the MLflow page (http://localhost:5000). The build fails if a model file was altered.
Prometheus and Grafana start with them; the operations dashboard is at http://localhost:3000/d/nisaba.

Without Docker, `./scripts/run_monitoring.sh` starts the same dashboard next to `run_dev.sh` (first run downloads 600 MB).

## Releases

CI tests every push. A tag such as `v1.0.0` goes through the same tests, and the image that passed them is published to
`ghcr.io/neoacar/nisaba`. A farm's machine needs Docker, a copy of this repository and a `.env` file:

```bash
scripts/deploy.sh v1.0.0       # copy the database, switch, check; go back by itself if the release is not healthy
scripts/deploy.sh --rollback   # return to the release before
```

This rolls back the *application*. The moisture model has its own versions and its own rollback on the *Model* page.
In CI, `scripts/test_deploy.sh` updates real containers, tries a release that crashes and checks that the old one is back
with the diary intact. `python -m nisaba.backup` copies the database at any time; keep a copy on another disk.

## Rebuild the data and the model

```bash
uv pip install --python .venv/bin/python --index-strategy unsafe-best-match -r requirements-dev.txt
source .venv/bin/activate
dvc repro            # prepare -> search -> train -> season; runs only what changed
dvc metrics show     # every reported number
dvc params diff      # what changed in params.yaml
mlflow ui --backend-store-uri sqlite:///var/mlflow.db
```

`params.yaml` holds every setting, `dvc.lock` the exact version of every input and output. The raw file (780 KB), the
hourly table and model v1 are in git, so a clone works without a DVC remote; no shared remote is configured. The
`season` stage compares with Chronos-2 only if `bootstrap_assets.py --optional` fetched it.

## The interface

`ui/web` is a small web app without a build step (plain JavaScript modules, three.js and fonts included, nothing is loaded
from other sites). `ui/server.py` serves it and forwards `/api/*` to the REST API, so the API key never reaches the browser.

The two sites are two processes on two ports. The grower's site refuses model rollback, system health and the clock, and with
`NISABA_ADMIN_KEY` set the API asks for that second key too (`nisaba/access.py`). Both ports only listen on this machine by
default; there are no user accounts yet, so put a login in front before opening either one.

The field page is a 3D twin drawn from `/twin`: soil shade is each row's moisture, fruit colours are its share of green,
turning and ripe tomatoes, sun and shadows follow the field's own time and place. The barn, trees and hills are scenery.

## Demo walkthrough

1. **Field**: the headline says what needs attention first. The seed plants two problems: row 7's drip line was skipped (the
   forecast says it dries out at about 11:00) and row 7 has a leaf-spot note. **Drag the 48-hour line** (or press play): the
   sun moves and the soil dries as the model expects, and row 7 crosses the limit. *Harvest* recolours the field by ripeness, *Watering* by moisture.
2. Click row 7, then **Water**: the watering is saved, the row turns dark and the warning goes away. *Undo* undoes it.
   *Watering* lists which rows need water and by when, with the last cool hours before it. **Season** compares the water and
   the crop of each row: row 7 got half the water of the others.
3. **Ask Nisaba** (needs a DeepSeek key): "I watered 140 litres at 7 this morning", then "It was 130 litres". The assistant
   saves the event and corrects it; the previous value is kept. *Diary* shows and edits the same records.
4. **Photos**: add a photo of a row. The worker counts tomatoes and ripeness; correct the count if needed.
5. Operators' site, **Model**: press *Advance 7 days* a few times. The worker logs forecasts, scores them against the sensor, notices shifted
   inputs, trains a challenger, runs it in shadow and promotes or rejects it. *Roll back* undoes a promotion.
6. Operators' site, **System → Failure drill**: break the next photo analysis on purpose. The job retries with backoff and succeeds
   without a duplicate run; after three failures it raises an alert and can be retried by hand.
7. **Restart**: stop and start `run_dev.sh`; the diary, analyses and conversation are still there.

## Results

**Moisture forecast after deployment** (1 March - 25 April, after the model was chosen; 220 forecast times,
3,521 forecasts without watering or rain; mean absolute error in points of soil moisture):

| Method | 1-48 h | 24 h | 48 h |
|---|---:|---:|---:|
| Moisture stays the same | 0.429 | 0.455 | 0.722 |
| Yesterday's drying rate continues | 0.463 | 0.473 | 0.866 |
| Chronos-2, zero-shot (478 MB) | 0.398 | 0.431 | 0.780 |
| **Our model, never retrained** (55 KB) | 0.322 | 0.363 | 0.544 |
| **Our model, retrained when a trigger fires** | 0.319 | 0.352 | 0.544 |

The gain over "stays the same" is 25 % (95 % interval 5 to 46 %). Over Chronos-2 it is 19 % (-1 to 40 %), so eight weeks do not
prove that ours is better, only that a far smaller model is enough.

**Fruit photos** (16 labelled photos, 165 tomatoes): precision 0.97, recall 0.96, count error 0.19 per photo, p95 220 ms
on a laptop CPU. The photos come from the detector's own collection, so this checks integration, not field accuracy.

**Service**: field map p95 20 ms for one user. With 32 simultaneous users 1 API process serves 31 maps/s and 4
processes 108 maps/s, without errors (`scripts/load_test.py`, laptop with 16 threads).

All numbers are in `reports/`; limits and failed ideas are in [docs/DESIGN.md](docs/DESIGN.md).

## Where things are

| Path | What |
|---|---|
| `nisaba/ml/` | Data checks, features, training, versions, production loop, season experiment |
| `nisaba/moisture_forecast.py` | Serves the version in service; falls back to Chronos-2, then to a simple rule |
| `nisaba/worker.py`, `analysis.py` | Job queue with retries; runs photo jobs and the model loop |
| `nisaba/vision.py`, `registry.py` | Photo models, pinned by revision and SHA-256 |
| `nisaba/twin.py` | Row-by-row state of the field |
| `nisaba/plan.py`, `scorecard.py` | Watering plan for 48 hours; water and crop per row this season |
| `nisaba/records.py`, `media.py`, `estimates.py` | Diary with correction history, photos, quantity and harvest estimates |
| `nisaba/agent/` | Assistant loop and its 24 tools |
| `nisaba/monitoring.py`, `monitoring/` | Alerts, `/monitoring`, `/metrics`; Prometheus rules and Grafana dashboard |
| `scripts/deploy.sh`, `nisaba/backup.py` | Install a release, roll back, copy the database |
| `params.yaml`, `dvc.yaml`, `dvc.lock` | Settings, pipeline, exact versions |
| `.github/workflows/tests.yml` | Tests, model rebuild and quality gate, image, monitoring and update tests; publishes tagged releases |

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

## Data and models

| Source | Used for | License / caveat |
|---|---|---|
| [ParsaVictor/tomato-ripeness-yolo26](https://huggingface.co/ParsaVictor/tomato-ripeness-yolo26) `c9e792b` | Tomato detector + ripeness classifier | AGPL-3.0 |
| [rodynaemad/plant-disease-dinov2-small](https://huggingface.co/rodynaemad/plant-disease-dinov2-small) `06ebf5e` | Leaf disease screening | CC-BY-SA-4.0; trained on lab-style PlantVillage photos |
| [ParsaVictor/tomato-ripeness-detection](https://huggingface.co/datasets/ParsaVictor/tomato-ripeness-detection) | 16 labelled demo/evaluation photos | Same source collection as the detector |
| [EcoIrrigate Kolkata](https://data.mendeley.com/datasets/8x4v7yy3ds/1) | Training data (2 farms, 110 days) and the live replay (farm 1) | CC BY 4.0; naive timestamps, read as Asia/Kolkata (assumption) |
| [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api) | Archived ECMWF IFS forecasts | Run used only if published (run + 7 h) before the field time |
| TAGEM *Sebze Zararlıları Zirai Mücadele Teknik Talimatları*; İklim Dostu Çiftlikler *Domates ve Biber Hastalık ve Zararlıları* (Hatay) | `search_handbook`: BM25 over 111 pages, cited by title and page | Public Turkish documents; built with `scripts/build_handbook.py`; no doses are given |
| [amazon/chronos-2](https://huggingface.co/amazon/chronos-2) `29ec376` | Benchmark and optional fallback for the moisture forecast | Apache-2.0; 478 MB, not needed to run the product |
| [OSU EM 9305 Table 6](https://extension.oregonstate.edu/catalog/em-9305-vegetable-degree-day-models-introduction-farmers-gardeners) | First-harvest degree-day targets | Western Oregon calibration; 4 cultivars |

Photos and sensor readings come from unrelated public sources. The demo labels them as such and never
presents them as the same real field.

## Tests

```bash
.venv/bin/python -m pytest -q -m "not slow"   # 88 tests, no model downloads
.venv/bin/python -m pytest -q -m slow         # 4 tests with the real pretrained models
```

Beyond the usual unit and API tests they check that serving and training compute identical features, that no label from
the future is used, that the model beats every simple baseline, that a shifted probe does not change the predicted
drying, that bad sensor data stops the loop, that a worse challenger is rejected and that a rollback works.

## Team ownership

| Member | Area |
|---|---|
| Abdullah Vefa Yankın | Field data and estimates: records, sensor/weather replay, quantity and first-harvest tools |
| Mustafa Kerem Bulut | Computer vision and serving: model registry, worker, evaluation, versioned predictions |
| Emin Acar | Interface and integration: assistant, API, UI, deployment, monitoring, end-to-end tests |

## License

The code is published under the [GNU AGPL 3.0](LICENSE), because the tomato models and the Ultralytics library it uses are.
The source of a published image is this repository at the tag with the same name. Models, data and documents from others
keep their own licenses, listed under *Data and models*.
