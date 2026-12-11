"""Offline evaluation of the pinned vision models on the labelled demo sample.

Fruit: count error and box matching (IoU >= 0.5) against the reference YOLO
labels for 16 images from the ParsaVictor dataset, plus CPU latency.
Leaf: top-1 label on the PlantVillage examples.
Writes reports/evaluation.json (also the drift baseline) and reports/evaluation.md.

    python scripts/evaluate.py

Caveat: the detector was trained on the same source collection; these numbers
check integration and latency, they are not an independent field accuracy.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nisaba import registry, vision  # noqa: E402
from nisaba.monitoring import percentile  # noqa: E402

DEMO = ROOT / "data" / "demo"


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def reference_boxes(label_path: Path, width: int, height: int) -> list[list[float]]:
    boxes = []
    for line in label_path.read_text().split("\n"):
        parts = line.split()
        if len(parts) < 5:
            continue
        cx, cy, w, h = (float(v) for v in parts[1:5])
        boxes.append([(cx - w / 2) * width, (cy - h / 2) * height, (cx + w / 2) * width, (cy + h / 2) * height])
    return boxes


def match(pred: list, ref: list, threshold: float = 0.5) -> int:
    pairs = sorted(((iou(p, r), i, j) for i, p in enumerate(pred) for j, r in enumerate(ref)), reverse=True)
    used_p, used_r, matched = set(), set(), 0
    for score, i, j in pairs:
        if score < threshold:
            break
        if i not in used_p and j not in used_r:
            used_p.add(i)
            used_r.add(j)
            matched += 1
    return matched


GROUPS = {"pap": "greenhouse on-plant", "sxsc7": "picked / arranged", "defects": "conveyor"}


def main() -> None:
    fruit = vision.get_analyzer("fruit")
    manifest = json.loads((DEMO / "fruit" / "sample-manifest.json").read_text())
    rows = []
    for sample in manifest["samples"]:
        name = Path(sample["local_image"]).name
        image = vision.open_image(DEMO / "fruit" / "images" / name)
        started = time.perf_counter()
        result, _ = fruit.analyze(image)
        latency = (time.perf_counter() - started) * 1000
        ref = reference_boxes(DEMO / "fruit" / "labels" / (Path(name).stem + ".txt"), image.width, image.height)
        pred = [d["box"] for d in result["detections"]]
        rows.append({"image": name, "group": GROUPS.get(sample["group"], sample["group"]), "reference": len(ref),
                     "detected": len(pred), "matched": match(pred, ref), "latency_ms": round(latency, 1),
                     "mean_detection_confidence": result["mean_detection_confidence"],
                     "ripeness_counts": result["ripeness_counts"]})
        print(f"{name:16s} ref {len(ref):3d} det {len(pred):3d} matched {rows[-1]['matched']:3d} {latency:7.0f} ms")

    def summarise(items):
        ref, det, hit = (sum(r[k] for r in items) for k in ("reference", "detected", "matched"))
        return {"images": len(items), "reference": ref, "detected": det, "matched": hit,
                "count_mae": round(mean(abs(r["detected"] - r["reference"]) for r in items), 3),
                "precision": round(hit / det, 3) if det else None, "recall": round(hit / ref, 3) if ref else None}

    warm = [r["latency_ms"] for r in rows[1:]]  # first call includes lazy initialisation
    report = {
        "models": {name: registry.version_tag(name) for name in registry.load_manifest()},
        "fruit": {
            "overall": summarise(rows),
            "by_group": {g: summarise([r for r in rows if r["group"] == g]) for g in GROUPS.values()},
            "latency_ms": {"p50": percentile(warm, 0.5), "p95": percentile(warm, 0.95), "first_call": rows[0]["latency_ms"]},
            "mean_detection_confidence": round(mean(r["mean_detection_confidence"] for r in rows
                                                    if r["mean_detection_confidence"] is not None), 4),
            "per_image": rows,
        },
        "caveat": "Reference images come from the detector's own source collection; this checks integration "
                  "and latency, not independent field accuracy. Ripeness labels are not evaluated (no per-box "
                  "ripeness reference in this sample).",
    }
    leaf = vision.get_analyzer("leaf")
    leaf_rows = []
    for path in sorted((DEMO / "leaf").glob("*.jpg")):
        started = time.perf_counter()
        result, _ = leaf.analyze(vision.open_image(path))
        leaf_rows.append({"image": path.name, "expected": path.stem, "predicted": result["top_label"],
                          "score": result["top_score"], "correct": result["top_label"] == path.stem,
                          "latency_ms": round((time.perf_counter() - started) * 1000, 1)})
    report["leaf"] = {"examples": leaf_rows, "correct": sum(r["correct"] for r in leaf_rows), "total": len(leaf_rows)}

    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    o = report["fruit"]["overall"]
    lines = ["# Model evaluation (demo sample)", "", f"Models: {', '.join(report['models'].values())}", "",
             "## Fruit counting (IoU >= 0.5)", "",
             "| Group | Images | Reference | Detected | Matched | Count MAE | Precision | Recall |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for group, s in [("**all**", o), *report["fruit"]["by_group"].items()]:
        lines.append(f"| {group} | {s['images']} | {s['reference']} | {s['detected']} | {s['matched']} | "
                     f"{s['count_mae']} | {s['precision']} | {s['recall']} |")
    lat = report["fruit"]["latency_ms"]
    lines += ["", f"CPU latency per photo (detector + ripeness): p50 {lat['p50']} ms, p95 {lat['p95']} ms "
              f"(first call {lat['first_call']} ms).", "",
              "## Leaf screening", "", "| Image | Predicted | Score | Correct |", "|---|---|---:|---|"]
    lines += [f"| {r['image']} | {r['predicted']} | {r['score']} | {'yes' if r['correct'] else 'no'} |" for r in leaf_rows]
    lines += ["", f"_{report['caveat']}_", ""]
    (out / "evaluation.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
