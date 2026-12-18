"""Score local extraction on inputs/*.jpeg against tests/ground_truth.json.

python tools/eval_ocr.py            # run extraction now
python tools/eval_ocr.py out.json   # also save the extracted records
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageOps  # noqa: E402

ADDRESS = ("address_line1", "address_line2", "address_taluk", "address_district", "address_pincode")


def _norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def cer(predicted: str, truth: str) -> float:
    """Character error rate on letters and digits only (Levenshtein / truth length)."""
    a, b = _norm(predicted), _norm(truth)
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1] / max(1, len(b))


def score(records: dict, truth: dict) -> dict:
    totals = {"name_cer": 0.0, "name_exact": 0, "designation_exact": 0, "blood_exact": 0, "address_cer": 0.0}
    for file, expected in truth.items():
        got = records[file]
        totals["name_cer"] += cer(got["name"], expected["name"])
        totals["name_exact"] += _norm(got["name"]) == _norm(expected["name"])
        totals["designation_exact"] += _norm(got["designation"]) == _norm(expected["designation"])
        totals["blood_exact"] += _norm(got["blood_group"]) == _norm(expected["blood_group"])
        if expected["address"] is not None:
            totals["address_cer"] += cer(" ".join(got[k] for k in ADDRESS), expected["address"])
    n, scored = len(truth), sum(e["address"] is not None for e in truth.values())
    return {k: (f"{v / (scored if k == 'address_cer' else n):.1%}" if k.endswith("cer") else f"{v}/{n}")
            for k, v in totals.items()}


def main() -> None:
    from core.cropper import normalize_scan
    from core.extractor import extract_local
    from core import groq_check

    truth = {k: v for k, v in json.loads((ROOT / "tests" / "ground_truth.json").read_text("utf-8")).items()
             if not k.startswith("_")}
    records, started = {}, time.monotonic()
    for file in truth:
        image = normalize_scan(ImageOps.exif_transpose(Image.open(ROOT / "inputs" / file)))
        record, meta = extract_local(image)
        if os.environ.get("GROQ_API_KEY"):  # also score the online double-check
            record, meta = groq_check.recheck(image, record, meta, os.environ["GROQ_API_KEY"])
            sent = meta["online_check"]
            print(f"{file[:12]:12} sent {len(sent['checked'])} agreed {len(sent['agreed'])} changed {len(sent['changed'])} {sent['error']}")
        records[file] = record
    print(json.dumps(score(records, truth), indent=1))
    print(f"{(time.monotonic() - started) / len(truth):.1f}s per form")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(records, indent=1, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    assert cer("S. KUMAR", "S KUMAR") == 0 and cer("ABC", "ABD") == 1 / 3
    main()
