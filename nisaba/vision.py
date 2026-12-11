"""Pretrained image models: fruit counting + ripeness, and leaf disease screening.

No training happens here. Models are loaded once per process (the worker),
on CPU by default, and every result carries the pinned model versions.
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw

from . import registry
from .settings import get_settings

RIPENESS_COLORS = {"raw": (46, 160, 67), "half_ripe": (230, 160, 20), "ripe": (214, 40, 40),
                   "rotten": (110, 70, 40)}
DETECT_PARAMS = {"imgsz": 640, "conf": 0.25, "iou": 0.5, "agnostic_nms": True}
CLASSIFY_IMGSZ = 160
CROP_PADDING = 0.10
LEAF_LOW_CONFIDENCE = 0.60
SCENE_FRUIT_CONFIDENCE = 0.50

_lock = threading.Lock()
_cache: dict[str, object] = {}


def _torch_setup() -> None:
    import torch
    torch.set_num_threads(get_settings().torch_threads)


class FruitAnalyzer:
    """YOLO26s tomato detector -> padded crop -> YOLO26s-cls ripeness classifier."""

    def __init__(self) -> None:
        from ultralytics import YOLO
        _torch_setup()
        self.detector = YOLO(str(registry.require("fruit_detector") / "detector_yolo26s_best.pt"))
        self.classifier = YOLO(str(registry.require("ripeness_classifier") / "ripeness_yolo26s-cls_best.pt"))
        self.class_names = [self.classifier.names[i] for i in sorted(self.classifier.names)]
        self.versions = {"fruit_detector": registry.version_tag("fruit_detector"),
                         "ripeness_classifier": registry.version_tag("ripeness_classifier")}

    def detect(self, image: Image.Image) -> list[tuple[list[float], float]]:
        result = self.detector.predict(image, device="cpu", verbose=False, **DETECT_PARAMS)[0]
        return [(box, float(conf)) for box, conf in
                zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist())]

    def analyze(self, image: Image.Image) -> tuple[dict, Image.Image]:
        started = time.perf_counter()
        detections = self.detect(image)
        crops = []
        for (x1, y1, x2, y2), _ in detections:
            pad_x, pad_y = (x2 - x1) * CROP_PADDING, (y2 - y1) * CROP_PADDING
            crops.append(image.crop((max(0, int(x1 - pad_x)), max(0, int(y1 - pad_y)),
                                     min(image.width, int(x2 + pad_x)), min(image.height, int(y2 + pad_y)))))
        labels = []
        if crops:
            for r in self.classifier.predict(crops, imgsz=CLASSIFY_IMGSZ, device="cpu", verbose=False):
                labels.append((self.classifier.names[r.probs.top1], float(r.probs.top1conf)))
        items = [{"box": [round(v, 1) for v in box], "detection_confidence": round(conf, 4),
                  "ripeness": label, "ripeness_confidence": round(lconf, 4)}
                 for (box, conf), (label, lconf) in zip(detections, labels)]
        counts = Counter(i["ripeness"] for i in items)
        result = {
            "count": len(items),
            "ripeness_counts": {name: counts.get(name, 0) for name in self.class_names},
            "ripe_count": counts.get("ripe", 0),
            "mean_detection_confidence": round(sum(i["detection_confidence"] for i in items) / len(items), 4)
            if items else None,
            "mean_ripeness_confidence": round(sum(i["ripeness_confidence"] for i in items) / len(items), 4)
            if items else None,
            "low_confidence_detections": sum(1 for i in items if i["detection_confidence"] < 0.5),
            "detections": items,
            "image_size": [image.width, image.height],
            "parameters": {**DETECT_PARAMS, "classifier_imgsz": CLASSIFY_IMGSZ, "crop_padding": CROP_PADDING},
            "inference_seconds": round(time.perf_counter() - started, 3),
            "interpretation": "Visible tomatoes in this photo only; hidden fruit is not counted.",
        }
        return result, self._annotate(image, items)

    @staticmethod
    def _annotate(image: Image.Image, items: list[dict]) -> Image.Image:
        canvas = image.copy()
        draw = ImageDraw.Draw(canvas)
        width = max(2, round(min(image.size) / 250))
        for n, item in enumerate(items, start=1):
            color = RIPENESS_COLORS.get(item["ripeness"], (40, 90, 200))
            draw.rectangle(item["box"], outline=color, width=width)
            x1, y1 = item["box"][0], item["box"][1]
            draw.text((x1 + 3, max(0, y1 - 12)), f"{n}:{item['ripeness']}", fill=color)
        return canvas


def _pretty_label(label: str) -> str:
    crop, _, condition = label.partition("___")
    return f"{crop.replace('_', ' ')}: {condition.replace('_', ' ')}".strip(": ")


class LeafAnalyzer:
    """DINOv2-small with a PlantVillage classification head, used as a screening aid."""

    def __init__(self, fruit: FruitAnalyzer | None = None) -> None:
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification
        _torch_setup()
        folder = registry.require("leaf_disease")
        self.torch = torch
        self.processor = AutoImageProcessor.from_pretrained(folder)
        self.model = AutoModelForImageClassification.from_pretrained(folder).eval()
        self.fruit = fruit
        self.versions = {"leaf_disease": registry.version_tag("leaf_disease")}
        if fruit is not None:
            self.versions["fruit_detector"] = fruit.versions["fruit_detector"]

    def analyze(self, image: Image.Image) -> tuple[dict, None]:
        started = time.perf_counter()
        with self.torch.inference_mode():
            inputs = self.processor(images=image, return_tensors="pt")
            probabilities = self.model(**inputs).logits.softmax(dim=-1)[0]
        values, indices = probabilities.topk(3)
        top = [{"label": self.model.config.id2label[int(i)],
                "display": _pretty_label(self.model.config.id2label[int(i)]),
                "score": round(float(v), 4)} for v, i in zip(values, indices)]
        best = top[0]
        warnings = []
        if not best["label"].startswith("Tomato"):
            warnings.append("Top class is not a tomato class; the photo may not be a tomato leaf.")
        if best["score"] < LEAF_LOW_CONFIDENCE:
            warnings.append(f"Low confidence (< {LEAF_LOW_CONFIDENCE}); ask for a clearer close-up leaf photo.")
        scene = None
        if self.fruit is not None:
            fruit = [c for _, c in self.fruit.detect(image) if c >= SCENE_FRUIT_CONFIDENCE]
            scene = {"tomatoes_detected": len(fruit)}
            if fruit:
                warnings.append("Tomato fruit detected in the photo; leaf screening expects a close-up leaf, "
                                "so this result is not reliable.")
        result = {
            "top_label": best["label"],
            "top_display": best["display"],
            "top_score": best["score"],
            "healthy": best["label"].endswith("healthy"),
            "top3": top,
            "warnings": warnings,
            "scene_check": scene,
            "inference_seconds": round(time.perf_counter() - started, 3),
            "interpretation": ("Screening aid trained on lab-style PlantVillage leaf photos. Not a diagnosis "
                               "or treatment advice; field photos may differ from the training images."),
        }
        return result, None


def get_analyzer(task: str):
    """Load each model once per process; thread-safe."""
    with _lock:
        if task == "fruit":
            if "fruit" not in _cache:
                _cache["fruit"] = FruitAnalyzer()
            return _cache["fruit"]
        if task == "leaf":
            if "leaf" not in _cache:
                if "fruit" not in _cache:
                    _cache["fruit"] = FruitAnalyzer()
                _cache["leaf"] = LeafAnalyzer(_cache["fruit"])
            return _cache["leaf"]
    raise ValueError(f"Unknown task {task!r}")


def open_image(path: Path) -> Image.Image:
    from PIL import ImageOps
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")
