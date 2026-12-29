# Design decisions

Why the system looks the way it does, ordered like the life of the product. Each section names the course week it
builds on, what we decided, the evidence, and what did not work. Numbers come from `reports/` and can be rebuilt with
`dvc repro`, `scripts/load_test.py` and `scripts/stress_vision.py`.

## 1. What the product must achieve (W01, W02)

| Who | Wants | So the system must |
|---|---|---|
| Grower | To know which row needs water, early enough to act | Warn before the review level is reached, in plain Turkish, on a map |
| Farm adviser | To trust and check a number | Show where it came from: records, photo, model version |
| Operator (us) | To sleep at night | Notice failures without labels from the field, and undo a bad release in one click |

- **Business goal → ML goal.** "No row dries out unnoticed" becomes a regression: soil moisture for the next 48 h *if
  nobody waters*. A yes/no "water now?" model would need labels nobody has, and would hide the grower's own judgement.
- **ML only where it pays.** Harvest date is a published degree-day rule, quantity is arithmetic with a range, and the
  field map is a set of documented rules. The forecast uses ML because it beat the simple rules (section 4).
- **Requirements.** Reliability: retries, repeatable steps, fallbacks. Scalability: more API processes. Maintainability:
  one settings file, versions of everything. Adaptability: the model loop in section 6.

## 2. Data (W03)

- **Sources**: grower input, sensor stream, archived weather forecasts, public documents, system logs. Each has its own
  checks, because each fails differently.
- **Formats**: SQLite (rows, transactions) for records and jobs, Parquet (columns) for training tables, JSON for reports.
  One field writes a few rows per minute; a message broker would add a service to operate and solve no problem we have.
  API and worker pass data through the database, which also keeps jobs safe when a process dies.
- **Checks**: the published file must match its SHA-256. Every reading, in training *and* live, passes the same
  `quarantine`: physical range, stuck probe, gaps, duplicates.
- **Drill**: we made the gateway report Fahrenheit for two days. The next 6-hour check stopped forecasting and
  retraining and raised one alert; both resumed when a clean day had passed. Without this check a unit error looks like drift
  and the system would train on it.

## 3. Labels and features (W04, W05)

- **Labels are free**: up to 48 h later the sensor shows the outcome. Windows with watering or rain (11 % of the season's forecasts) get no
  label, since they answer another question. This is also a bias: the error on such days is unknown.
- **Leakage we found in our own product**: the "too dry" level was the 10th percentile of the *whole* sensor file,
  including the future (9.82 instead of 9.57). A row was called dry although nobody could have known that level yet. It is
  fixed and tested.
- **Splits by time**, and a row is used only when its label was already known (origin + horizon ≤ training time).
- **One feature function** for training and serving. A test cuts the history at three points and requires identical
  features, which rules out look-ahead and train-serving skew.
- **Fewer features were better.** Adding temperature and pressure raised the validation error from 0.194 to 0.214: they
  climb with the season, so the model meets values it never saw. They are monitored but not used.
- **Second farm**: training on both farms gave 0.194, on our farm alone 0.215.

## 4. Choosing and testing the model (W06)

Order of work: rules, linear model, trees, foundation model. All choices used three one-week folds before 1 March;
every run is in MLflow and `reports/ml/search.json`.

| Validation error before 1 March | |
|---|---:|
| Moisture stays the same | 0.427 |
| Yesterday's rate continues | 0.321 |
| Ridge regression | 0.246 |
| Blend of ridge and trees | 0.212 |
| **Gradient-boosted trees, 4 leaves** | **0.194** |

Trees with 6 leaves scored 0.191 and dropping the drying history 0.185. With three folds such gaps are noise, so we kept
the setting chosen first instead of chasing them.

On the season after deployment the model has 25 % less error than "no change" (95 % interval 5 to 46 %, whole weeks
resampled) and 19 % less than Chronos-2, the pretrained 478 MB model we used before (-1 to 40 %). Eight weeks are too few to
call it better than Chronos-2; what is certain is that it is about 8,700 times smaller. **Slices** show where it is weak:

| Error by slice | No change | Chronos-2 | Ours |
|---|---:|---:|---:|
| March | 0.396 | 0.358 | 0.241 |
| April | 0.476 | 0.453 | 0.434 |
| Within 3 days of watering or rain | 0.747 | 0.740 | 0.563 |
| Dry spell | 0.287 | 0.245 | 0.214 |

April looks bad because of three days: on 21-23 April the soil went from its wettest state of the season down by 5.6 points
within a day, and no method saw it coming. These days cause 58 % of April's error; without them April is at 0.215.

- **Behaviour tests**: a probe that reads 2 points too high must not change the predicted drying; two days without water
  must end drier.
- **Noise**: 0.05 points of sensor noise is harmless (0.325), 0.1 is not (0.522), because noise starts to look like
  watering. A cheaper probe would need smoothing first.
- **Band**: the 10-90 % band holds 74 % of outcomes instead of 80 %. It is slightly too narrow, and more so after
  retraining on short calm periods (68 %).
- **The warning itself is not proven.** In the test season the field never fell below the review level without rain or
  watering, so we can count false alarms (5 in 220 forecast times; 4 for Chronos-2) but not caught events.

- **From forecast to a decision.** The watering plan turns the forecast into a deadline per row and the last cool hours before
  it, never an amount. We wanted it to say "wait, rain is coming" and checked that first (`scripts/check_rain_forecast.py`): of
  5 spells with 10 mm or more in the forecast, the soil got wetter in 2. So rain is shown but moves no deadline.
- **Comparing rows** (*Sezon*): the crop is compared only for rows with a photo or harvest of their own. One photo is weak
  evidence, so the page says how many there are and asks for another one.

## 5. Serving (W07, W08)

- **Both prediction modes**: forecasts are computed on request (8 ms) from the current features, and the worker also
  stores one every 6 h for scoring. Photos take 0.1-0.4 s and go through a queue, so a slow photo never blocks the map.
- **Fallbacks**: version in service → Chronos-2 if installed → "yesterday's rate continues", labelled as a simple
  estimate on the map. With bad sensor data there is no forecast at all; a wrong one is worse than none.
- **Runs on the farm's own machine** (edge): photos stay there, and the moisture forecast needs no internet.
- **Compression, tried and rejected**: 8-bit weights cut the leaf model from 88 to 25 MB and from 84 to 60 ms, but 2 of 15
  photos got another diagnosis. Speed is not the bottleneck here, so the original stays.
- **Scaling**: one API process is limited by Python (31 maps/s with 32 users); four reach 108. SQLite would be the next
  limit; moving to Postgres touches `db.py` and the SQL dialect.

## 6. Keeping the model healthy (W09, W10)

Every 6 h of field time the worker checks the data, logs features and forecasts, and joins outcomes. Once a day it compares
live error and live inputs with training. A trigger trains a **challenger** on everything known so far; it runs in
**shadow** for at least 4 days on the same inputs; it is **promoted** only if a day-wise bootstrap gives ≥ 80 % probability that it is
better. Anything else is rejected with the reason. All of this is on the *Model* page, with a rollback button.

- **Why not A/B or canary?** One field has one stream of forecasts. Splitting it would halve the evidence and show rows
  inconsistent numbers. Shadow compares both models on every forecast.
- **Drift alarm by distance, not p-value**: readings a few hours apart are not independent, so a p-value reports "drift"
  almost daily. We compare the KS distance with a threshold, only for inputs the model reads.
- **Versions live in field time**: moving the clock back shows the version that served then, never one that has seen
  later data.

**What a season of this was worth** (same code, three policies):

| Policy | Trainings | Error | Promoted |
|---|---:|---:|---:|
| Never retrain | 0 | 0.322 | – |
| Weekly | 7 | 0.318 | 1 |
| When triggered | 9 | 0.319 | 3 |

Retraining gained about 1 %, which is within noise. The features were chosen to be stable, so there was little to repair.
Weekly retraining is as good as triggers and simpler. The performance trigger also fired after calm weeks, when the expected
error was measured on easy days; measuring it relative to the "no change" rule would be fairer.

**What is the shadow test worth?** It kept 12 of 16 new models out, but with healthy models that changed nothing: weekly
retraining without the test had the same error (0.318). It is insurance, so we caused two accidents that raise no error message
and compared the following week (`reports/ml/bad_release.json`):

| Mistake in one weekly training | With shadow test | Without |
|---|---:|---:|
| Watering filter typed as 2.5 instead of 0.25 | rejected, 0.379 | live, 0.407 |
| Only the last 20 days were loaded | rejected, 0.379 | live, 0.392 |

The healthy model of that day was rejected too (live without the test: 0.387). The test does not recognise mistakes; it turns
away whatever is not clearly better. One week and two mistakes show the mechanism, not a rate.

**Not fully blind.** The model was chosen before 1 March. The drift rule (count only inputs the model reads, two instead of three)
was changed once after a first run over the season, so the result of the triggered policy is slightly favoured.

**Photos have no labels**, so we damaged the 16 test photos on purpose:

| Photos | Recall | Count error | Mean confidence | Quality flag |
|---|---:|---:|---:|---:|
| Original | 0.96 | 0.19 | 0.85 | 5 of 16 |
| Dark | 0.90 | 0.06 | 0.84 | 14 of 16 |
| Blurred | 0.90 | 0.88 | 0.77 | 16 of 16 |
| Very blurred | 0.25 | 7.56 | 0.64 | 16 of 16 |

The photo-quality flag reacts before the confidence alarm, but also flags a third of the good photos. It is therefore a hint to
retake the photo, not a filter.

## 7. Infrastructure (W11)

| Layer | Choice | Reason |
|---|---|---|
| Storage and compute | SQLite and files on one CPU machine | One field; no cloud bill |
| Development | Pinned packages, git, DVC, MLflow, GitHub Actions | Same result on every machine; CI rebuilds the model and compares it |
| Releases | A version tag publishes the image that passed CI; `scripts/deploy.sh` installs it and returns to the old one if it is not healthy | The farm runs what was tested, and nobody has to be there when an update fails |
| Monitoring | The product decides what is wrong; Prometheus and Grafana keep the history | A dead API cannot report itself, and a trend shows more than the current number |
| Scheduling | The worker's own loop; DVC for the offline pipeline | Six steps with one order; Airflow or Kubernetes would need more care than the product |
| Model store | `model_deployments` table + model folder with SHA-256, linked to its MLflow run | Serving must not depend on a tracking server |

**Build or buy**: bought the vision models, the language model and the tracking tools. Built the loop in section 6, because
"if nobody waters" labels and field-time versions are specific to this product.

## 8. People, privacy, fairness, security

- **The grower decides.** The product never gives irrigation or pesticide doses. Every model output can be corrected; the
  correction is kept next to the original and counted in monitoring.
- **Privacy**: photos stay on the machine and GPS coordinates are removed before saving. The assistant provider sees chat
  text and structured results. A farm that does not want that can run without a key; everything except the chat works.
- **Fairness**: the forecaster has seen two farms in one city and one season, and the photo models have seen mostly
  greenhouse fruit. Growers with other soils or varieties get worse service until their own data arrives. The *Model* page makes this visible as
  live error for their field.
- **Security**: services listen only on the local machine, an API key can be required for every route, model files are
  loaded only if their checksum matches (a changed joblib file could run code), and the container runs without root.
  There are no user accounts, so one installation serves one farm.
- **When a supplier fails**: the assistant explains the outage and the rest keeps working; operators see the cause.

## 9. Limits and next steps

- Photos, sensor and harvest data come from different public sources, so accuracy for one real tomato field is unproven.
  The sensor farm's crop is not documented.
- Row differences on the map are rules, not measurements; one probe stands for the field.
- The assistant has functional tests but no scored set of conversations.
- No shared DVC remote, and one machine: the database is copied before each update, but to the same disk. A disk failure
  loses the records unless a copy is kept elsewhere.
- Alarms are shown on the dashboard; nobody is called or messaged yet. Dashboard time is real time, so after a clock jump
  in the demo a week of field time appears as one step.
- Next: judge live error relative to the "no change" rule, handle the fast drainage after a soaking, and
  a season on a real field with two probes.
