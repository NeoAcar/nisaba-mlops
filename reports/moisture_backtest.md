# Soil-moisture forecast backtest

Model: `amazon/chronos-2@29ec376`, zero-shot (no training). Horizon 48 h, origins every 12 h. Errors are mean absolute errors in percentage points of volumetric soil moisture.

## 2025-02-21 to 2025-03-18 (with archived ECMWF air-temperature forecasts)

51 forecast origins (8 contain a watering or rain jump in the next 48 h). p10-p90 interval coverage of the product variant (jumps removed): 77% (ideal 80 %).

**Windows without watering/rain (what the product forecasts)**

| Method | MAE 1-48 h | 6 h | 24 h | 48 h |
|---|---|---|---|---|
| Chronos-2, jumps removed **(best)** | 0.221 | 0.098 | 0.213 | 0.373 |
| Chronos-2, jumps removed + forecast air temp. | 0.227 | 0.100 | 0.202 | 0.385 |
| Chronos-2, raw series | 0.239 | 0.103 | 0.226 | 0.409 |
| repeat yesterday's drying | 0.250 | 0.127 | 0.215 | 0.410 |
| linear drying (24 h slope) | 0.297 | 0.230 | 0.215 | 0.410 |
| persistence | 0.321 | 0.231 | 0.249 | 0.434 |

**All windows**

| Method | MAE 1-48 h | 6 h | 24 h | 48 h |
|---|---|---|---|---|
| repeat yesterday's drying **(best)** | 0.318 | 0.187 | 0.301 | 0.509 |
| Chronos-2, jumps removed | 0.323 | 0.160 | 0.315 | 0.530 |
| Chronos-2, raw series | 0.327 | 0.163 | 0.315 | 0.553 |
| Chronos-2, jumps removed + forecast air temp. | 0.330 | 0.158 | 0.319 | 0.555 |
| linear drying (24 h slope) | 0.369 | 0.298 | 0.301 | 0.509 |
| persistence | 0.398 | 0.299 | 0.328 | 0.530 |

## 2025-01-27 to 2025-04-22 (sensor history only)

172 forecast origins (45 contain a watering or rain jump in the next 48 h). p10-p90 interval coverage of the product variant (jumps removed): 68% (ideal 80 %).

**Windows without watering/rain (what the product forecasts)**

| Method | MAE 1-48 h | 6 h | 24 h | 48 h |
|---|---|---|---|---|
| Chronos-2, jumps removed **(best)** | 0.386 | 0.125 | 0.381 | 0.664 |
| Chronos-2, raw series | 0.386 | 0.135 | 0.399 | 0.643 |
| repeat yesterday's drying | 0.392 | 0.152 | 0.355 | 0.681 |
| linear drying (24 h slope) | 0.426 | 0.245 | 0.355 | 0.681 |
| persistence | 0.465 | 0.261 | 0.425 | 0.685 |

**All windows**

| Method | MAE 1-48 h | 6 h | 24 h | 48 h |
|---|---|---|---|---|
| Chronos-2, raw series **(best)** | 0.582 | 0.214 | 0.595 | 0.978 |
| Chronos-2, jumps removed | 0.590 | 0.212 | 0.595 | 1.003 |
| repeat yesterday's drying | 0.605 | 0.243 | 0.587 | 1.007 |
| linear drying (24 h slope) | 0.631 | 0.330 | 0.587 | 1.007 |
| persistence | 0.648 | 0.343 | 0.620 | 0.980 |

Watering and rain are not predictable from the sensor alone; the product forecast removes them and answers "when does a row reach the review threshold if nobody waters".
