# Model evaluation (demo sample)

Models: ParsaVictor/tomato-ripeness-yolo26@c9e792b, ParsaVictor/tomato-ripeness-yolo26@c9e792b, rodynaemad/plant-disease-dinov2-small@06ebf5e

## Fruit counting (IoU >= 0.5)

| Group | Images | Reference | Detected | Matched | Count MAE | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| **all** | 16 | 165 | 164 | 159 | 0.188 | 0.97 | 0.964 |
| greenhouse on-plant | 6 | 66 | 65 | 61 | 0.5 | 0.938 | 0.924 |
| picked / arranged | 6 | 75 | 75 | 75 | 0 | 1.0 | 1.0 |
| conveyor | 4 | 24 | 24 | 23 | 0 | 0.958 | 0.958 |

CPU latency per photo (detector + ripeness): p50 129.3 ms, p95 222.24 ms (first call 386.2 ms).

## Leaf screening

| Image | Predicted | Score | Correct |
|---|---|---:|---|
| Tomato___Early_blight.jpg | Tomato___Early_blight | 0.9941 | yes |
| Tomato___Late_blight.jpg | Tomato___Late_blight | 0.9982 | yes |
| Tomato___healthy.jpg | Tomato___healthy | 0.9914 | yes |

_Reference images come from the detector's own source collection; this checks integration and latency, not independent field accuracy. Ripeness labels are not evaluated (no per-box ripeness reference in this sample)._
