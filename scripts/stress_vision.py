"""What bad photos and a smaller model do to the vision side.

    python scripts/stress_vision.py

1. Perturbation test: the 16 labelled photos, darkened, blurred, noisy, shrunk.
   Does the count suffer, and would monitoring (mean confidence, quality flags)
   notice without labels?
2. Compression: the leaf model with 8-bit linear layers against the original:
   size, latency, agreement.
Writes reports/stress_vision.json.
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate import DEMO, match, reference_boxes  # noqa: E402
from nisaba import media, monitoring, vision  # noqa: E402


def noisy(image: Image.Image) -> Image.Image:
    a = np.asarray(image, dtype=np.float32) + np.random.default_rng(0).normal(0, 25, (*image.size[::-1], 3))
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def small(image: Image.Image) -> Image.Image:
    return image.resize((image.width // 4, image.height // 4)).resize(image.size)


CHANGES = {"original": lambda i: i,
           "dark (35 % light)": lambda i: ImageEnhance.Brightness(i).enhance(0.35),
           "very dark (12 % light)": lambda i: ImageEnhance.Brightness(i).enhance(0.12),
           "blurred": lambda i: i.filter(ImageFilter.GaussianBlur(max(i.size) / 160)),
           "very blurred": lambda i: i.filter(ImageFilter.GaussianBlur(max(i.size) / 60)),
           "sensor noise": noisy, "low resolution": small}


def photos() -> dict:
    model, out = vision.get_analyzer("fruit"), {}
    paths = sorted((DEMO / "fruit" / "images").glob("*.jpg"))
    baseline = None
    for name, change in CHANGES.items():
        found = matched = reference = 0
        count_error, confidences, flagged = [], [], 0
        for path in paths:
            image = change(vision.open_image(path))
            boxes = model.detect(image)
            truth = reference_boxes(DEMO / "fruit" / "labels" / f"{path.stem}.txt", *image.size)
            matched += match([b for b, _ in boxes], truth)
            found, reference = found + len(boxes), reference + len(truth)
            count_error.append(abs(len(boxes) - len(truth)))
            if boxes:
                confidences.append(np.mean([c for _, c in boxes]))
            flagged += bool(media.image_quality(image)["flags"])
        confidence = float(np.mean(confidences)) if confidences else 0.0
        baseline = baseline or confidence
        out[name] = {"recall": round(matched / reference, 3), "precision": round(matched / max(found, 1), 3),
                     "count_mae": round(float(np.mean(count_error)), 2), "mean_confidence": round(confidence, 3),
                     "flagged_photos": f"{flagged}/{len(paths)}",
                     "confidence_alarm": baseline - confidence > monitoring.CONFIDENCE_DROP_ALERT,
                     "quality_alarm": flagged / len(paths) > 0.5}
        print(name, out[name])
    return out


def compression() -> dict:
    import torch
    leaf = vision.LeafAnalyzer()
    quantized = torch.ao.quantization.quantize_dynamic(leaf.model, {torch.nn.Linear}, dtype=torch.qint8)
    images = [vision.open_image(p) for p in sorted((DEMO / "leaf").glob("*.jpg"))]
    images += [f(i) for f in (CHANGES["dark (35 % light)"], CHANGES["blurred"], lambda i: i.rotate(20),
                              lambda i: i.transpose(Image.Transpose.FLIP_LEFT_RIGHT)) for i in images[:3]]
    inputs = [leaf.processor(images=i, return_tensors="pt") for i in images]

    def run(model):
        with torch.inference_mode():
            model(**inputs[0])
            times, probabilities = [], []
            for x in inputs * 2:
                started = time.perf_counter()
                probabilities.append(model(**x).logits.softmax(-1)[0])
                times.append((time.perf_counter() - started) * 1000)
        buffer = io.BytesIO()
        torch.save(model.state_dict(), buffer)
        return {"size_mb": round(buffer.tell() / 1e6, 1), "p50_ms": round(float(np.median(times)), 1),
                "p95_ms": round(float(np.percentile(times, 95)), 1)}, torch.stack(probabilities[:len(inputs)])

    (a, pa), (b, pb) = run(leaf.model), run(quantized)
    out = {"original": a, "8-bit": b, "images": len(inputs),
           "same_top_class": round(float((pa.argmax(1) == pb.argmax(1)).float().mean()), 3),
           "largest_top_score_change": round(float((pa.max(1).values - pb.max(1).values).abs().max()), 3)}
    print(out)
    return out


def main() -> None:
    report = {"photos": photos()}
    try:
        report["leaf_compression"] = compression()
    except Exception as exc:  # noqa: BLE001 - depends on the CPU's quantisation backend
        report["leaf_compression"] = {"error": f"{type(exc).__name__}: {exc}"}
        print(report["leaf_compression"])
    (ROOT / "reports" / "stress_vision.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
