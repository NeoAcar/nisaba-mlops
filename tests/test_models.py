"""Real pinned models on demo images (slow: loads ~120 MB of weights on CPU)."""
from pathlib import Path

import pytest

from nisaba import registry, vision

DEMO = Path(__file__).resolve().parent.parent / "data" / "demo"
pytestmark = pytest.mark.slow


def test_manifest_hashes_match():
    assert all(m["ok"] for m in registry.status_all(verify_hash=True))


def test_fruit_pipeline_counts_reference_image():
    result, annotated = vision.get_analyzer("fruit").analyze(vision.open_image(DEMO / "fruit/images/pap_01.jpg"))
    labels = (DEMO / "fruit/labels/pap_01.txt").read_text().strip().splitlines()
    assert abs(result["count"] - len(labels)) <= 1
    assert set(result["ripeness_counts"]) == {"half_ripe", "raw", "ripe", "rotten"}
    assert annotated.size == tuple(result["image_size"])


def test_leaf_screen_and_scene_guard():
    leaf = vision.get_analyzer("leaf")
    blight, _ = leaf.analyze(vision.open_image(DEMO / "leaf/Tomato___Late_blight.jpg"))
    assert blight["top_label"] == "Tomato___Late_blight" and not blight["warnings"]
    fruit_photo, _ = leaf.analyze(vision.open_image(DEMO / "fruit/images/pap_01.jpg"))
    assert any("fruit detected" in w for w in fruit_photo["warnings"])
