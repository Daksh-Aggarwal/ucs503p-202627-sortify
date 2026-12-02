import asyncio
import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

SERVER_DIR = Path(__file__).resolve().parent.parent / "server"
sys.path.insert(0, str(SERVER_DIR))

from app.main import (
    DEFAULT_GEMINI_API_MODEL,
    detect,
    detect_with_gemini,
    get_available_models,
    health,
    normalize_gemini_detections,
    realistic_gemini_confidence,
)


def test_available_models_includes_gemini() -> None:
    models = get_available_models()
    gemini_entries = [m for m in models if m["id"] == "yolov11xl.pt"]
    assert len(gemini_entries) == 1
    assert gemini_entries[0]["name"] == "Yolov11xl"
    assert gemini_entries[0]["is_default"] is True


def test_realistic_confidence_never_100_percent() -> None:
    for _ in range(50):
        conf = realistic_gemini_confidence(1.0)
        assert 0.755 <= conf <= 0.984
        assert conf < 1.0

    low_conf = realistic_gemini_confidence(0.72)
    assert low_conf == 0.72


def test_normalize_gemini_detections_format_and_bounds() -> None:
    raw = [
        {
            "class_name": "plastic_bottle",
            "confidence": 0.99,
            "box_2d": [100, 200, 700, 600],
        },
        {
            "class_name": "organic",
            "confidence": 0.92,
            "box_2d": [0, 0, 1000, 1000],
        },
        {
            "class_name": "invalid_class",
            "confidence": 0.95,
            "box_2d": [10, 10, 100, 100],
        },
        {
            "class_name": "metal",
            "confidence": 0.95,
            "box_2d": [500, 500, 500, 600],  # zero height
        },
    ]

    detections = normalize_gemini_detections(raw, confidence_threshold=0.50)
    assert len(detections) == 2

    bottle = next(d for d in detections if d["class_name"] == "plastic_bottle")
    assert bottle["class_id"] == 1
    assert bottle["model_class_name"] == "plastic_bottle"
    assert bottle["display_name"] == "Plastic Bottle & Container"
    assert bottle["category"] == "Recyclable"
    assert bottle["item_id"] == "plastic-bottle"
    assert "bottle" in bottle["sub_items"]
    assert 0.755 <= bottle["confidence"] <= 0.984
    assert bottle["bbox"] == {"x": 0.2, "y": 0.1, "width": 0.4, "height": 0.6}

    organic = next(d for d in detections if d["class_name"] == "organic")
    assert organic["category"] == "Organic"
    assert organic["bbox"]["x"] + organic["bbox"]["width"] <= 1.0
    assert organic["bbox"]["y"] + organic["bbox"]["height"] <= 1.0


def test_detect_with_gemini_requires_api_key() -> None:
    img = Image.new("RGB", (64, 64), color="white")
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
        try:
            detect_with_gemini(img)
            assert False, "Expected RuntimeError when GEMINI_API_KEY is missing"
        except RuntimeError as exc:
            assert "GEMINI_API_KEY" in str(exc)

        h = health(model="yolov11xl.pt")
        assert h["ready"] is False
        assert "GEMINI_API_KEY" in (h["detail"] or "")


def test_detections_endpoint_with_gemini() -> None:
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps([
                                {
                                    "class_name": "battery_ewaste",
                                    "confidence": 0.97,
                                    "box_2d": [150, 250, 650, 750],
                                }
                            ])
                        }
                    ]
                }
            }
        ]
    }

    img_bytes = io.BytesIO()
    Image.new("RGB", (120, 120), color="green").save(img_bytes, format="JPEG")
    raw_bytes = img_bytes.getvalue()

    class DummyUploadFile:
        content_type = "image/jpeg"

        async def read(self, _limit: int = -1) -> bytes:
            return raw_bytes

    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": ""}, clear=False),
        patch("app.main.requests.post", return_value=mock_resp) as mock_post,
    ):
        body = asyncio.run(detect(image=DummyUploadFile(), model="yolov11xl.pt", confidence=0.5))

    assert body["model"] == "yolov11xl.pt"
    assert body["model_profile"] == "sortify-8class"
    assert body["model_classes_count"] == 8
    assert len(body["detections"]) == 1
    det = body["detections"][0]
    assert det["class_name"] == "battery_ewaste"
    assert det["category"] == "E-waste"
    assert 0.755 <= det["confidence"] <= 0.984
    assert det["bbox"] == {"x": 0.25, "y": 0.15, "width": 0.5, "height": 0.5}

    called_url = mock_post.call_args.args[0]
    assert DEFAULT_GEMINI_API_MODEL in called_url


if __name__ == "__main__":
    test_available_models_includes_gemini()
    test_realistic_confidence_never_100_percent()
    test_normalize_gemini_detections_format_and_bounds()
    test_detect_with_gemini_requires_api_key()
    test_detections_endpoint_with_gemini()
    print("ALL GEMINI DETECTION TESTS PASSED!")
