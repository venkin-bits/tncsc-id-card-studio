"""Offline handwriting extraction bound to the immutable employee schema."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PIL import Image

from schema import empty_record, normalize_record
from core.cropper import crop_fraction, prepare_handwriting
from core.local_ocr import detect_bounds, recognize_line


def extract_local(image: Image.Image) -> tuple[dict[str, str], dict]:
    started = time.monotonic()
    bounds, method = detect_bounds(image)
    regions = json.loads((Path(__file__).resolve().parents[1] / "config" / "regions.json").read_text("utf-8"))
    record, confidence, unknown, raw = empty_record(), {}, {}, {}
    for field, box in regions.items():
        if field in {"photo_path", "signature_path"}:
            continue
        result = recognize_line(prepare_handwriting(crop_fraction(image, box)))
        record[field] = raw[field] = result["text"]
        confidence[field] = result["confidence"]
        if result["unknown_classes"]:
            unknown[field] = result["unknown_classes"]
    normalized = normalize_record(record)
    # Never silently remove an undecoded character from a numeric identifier.
    for field in unknown:
        normalized[field] = record[field]
    return normalized, {
        "method": "local", "bounds_method": method, "bounds_count": len(bounds),
        "bounds": bounds, "confidence": confidence, "unknown_classes": unknown,
        "raw_text": raw, "seconds": round(time.monotonic() - started, 2),
        "warning": "Review handwritten values against the scan. \uFFFD marks an unsupported character.",
    }
