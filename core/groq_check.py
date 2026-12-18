"""Optional online double-check: send only low-confidence *text* crops to a Groq vision model.

Digits (Aadhaar, phone, ECPF, pincode, date of birth) are never asked about. Agreement between the
local reader and Groq clears the field's Check flag; disagreement keeps Groq's reading but leaves
the flag for the operator.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw

from schema import normalize_record

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
# Vision model available on Groq (Dec 2026); override with GROQ_MODEL if Groq retires it.
MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b")
CHECK_BELOW = 0.96  # same threshold as the UI's Check badge (ui/app.js)
ADDRESS_FIELDS = ("address_line1", "address_line2", "address_taluk", "address_district")
# What each crop is, for the prompt. Address is one crop of the whole handwritten block.
HINTS = {
    "name": "employee name: an initial and a Tamil name, e.g. R. KARTHIKEYAN",
    "designation": "job title, e.g. ASSISTANT, JUNIOR ASSISTANT (often written J.A), BILL CLERK, SUPERINTENDENT",
    "blood_group": "blood group, e.g. O+ve, B positive, A1+ve, AB-",
    "address": "address block with Tamil place names, e.g. MAYILADUTHURAI, THANJAVUR, PATTUKKOTTAI",
}


def _norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _crop(image: Image.Image, box: list[float]) -> Image.Image:
    w, h = image.size
    x, y, bw, bh = box
    pad = 0.01
    return image.crop((max(0, round((x - pad) * w)), max(0, round((y - pad) * h)),
                       min(w, round((x + bw + pad) * w)), min(h, round((y + bh + pad) * h)))).convert("RGB")


def _stack(crops: list[Image.Image]) -> str:
    """One numbered image: Groq bills ~1800 tokens per image regardless of size, so send one per form."""
    width = 760
    rows = [c.resize((width - 40, max(32, round(c.height * (width - 40) / c.width)))) for c in crops]
    sheet = Image.new("RGB", (width, sum(r.height + 12 for r in rows) + 12), "white")
    draw, y = ImageDraw.Draw(sheet), 12
    for number, row in enumerate(rows, 1):
        draw.text((8, y + row.height // 2 - 6), str(number), fill="red")
        sheet.paste(row, (40, y))
        draw.line((0, y + row.height + 6, width, y + row.height + 6), fill="#bbbbbb")
        y += row.height + 12
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _ask(api_key: str, image_url: str, prompt: str, model: str, timeout: float = 25) -> dict:
    body = json.dumps({
        "model": model, "temperature": 0, "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image_url}}]}],
    }).encode()
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
               "User-Agent": "id-card-studio/1.0"}
    for attempt in range(2):
        try:
            with urlopen(Request(ENDPOINT, data=body, method="POST", headers=headers), timeout=timeout) as response:
                return json.loads(json.load(response)["choices"][0]["message"]["content"])
        except HTTPError as error:
            wait = float(error.headers.get("retry-after") or 0) if error.code == 429 else 0
            if attempt or not 0 < wait <= 20:  # free tier: retry once if the wait is short
                raise
            time.sleep(wait)
    raise RuntimeError("unreachable")


def recheck(image: Image.Image, record: dict, metadata: dict, api_key: str, model: str = MODEL,
            ask=_ask) -> tuple[dict, dict]:
    """Return (record, metadata) with low-confidence text fields cross-checked online, in one request."""
    confidence = dict(metadata.get("confidence", {}))
    regions = metadata.get("regions", {})
    record = dict(record)
    report = {"model": model, "checked": [], "agreed": [], "changed": [], "error": ""}
    unsure = lambda k: bool(record.get(k)) and (confidence.get(k, 0) < CHECK_BELOW or "�" in record[k])
    items = [k for k in ("name", "designation", "blood_group") if unsure(k) and k in regions]
    if any(unsure(k) for k in ADDRESS_FIELDS) and "address_line1" in regions:
        items.append("address")
    if not items:
        return record, {**metadata, "online_check": report}
    local = {k: (", ".join(record[a] for a in ADDRESS_FIELDS if record[a]) if k == "address" else record[k])
             for k in items}
    lines = "\n".join(f'{n}. {HINTS[k]}. Local OCR read: "{local[k]}"' for n, k in enumerate(items, 1))
    reply_shape = {k: ({"line1": "", "line2": "", "taluk": "", "district": ""} if k == "address" else "")
                   for k in items}
    prompt = ("The image shows handwritten fields from a Tamil Nadu employee form, numbered in red, top to bottom:\n"
              f"{lines}\nTranscribe exactly what is handwritten in each, in capitals. For the address, split it "
              "into line1 (door number and street), line2 (area, village or post), taluk and district, and leave "
              "out the pincode. If a field or line is written in Tamil or another non-English script, or you cannot "
              "read it, return an empty string for it rather than guessing. "
              f"Reply only as JSON: {json.dumps(reply_shape)}")
    try:
        answer = ask(api_key, _stack([_crop(image, regions["address_line1" if k == "address" else k])
                                      for k in items]), prompt, model)
        for k in items:
            if k == "address":
                parts = answer.get("address") or {}
                for field, part in zip(ADDRESS_FIELDS, ("line1", "line2", "taluk", "district")):
                    if unsure(field) or not record[field]:
                        _apply(record, confidence, report, field, str(parts.get(part, "")).strip())
            else:
                _apply(record, confidence, report, k, str(answer.get(k, "")).strip())
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, AttributeError) as error:
        detail = error.read().decode(errors="replace")[:200] if isinstance(error, HTTPError) else str(error)
        report["error"] = f"{type(error).__name__}: {detail}"
    return normalize_record(record), {**metadata, "confidence": confidence, "online_check": report}


def _apply(record: dict, confidence: dict, report: dict, field: str, text: str) -> None:
    report["checked"].append(field)
    if not text:
        return
    candidate = normalize_record({**record, field: text})[field]
    if _norm(candidate) == _norm(normalize_record(record)[field]):
        confidence[field] = 1.0  # two independent readers agree: clear the Check flag
        report["agreed"].append(field)
    else:
        record[field] = text
        report["changed"].append(field)


if __name__ == "__main__":
    # Offline self-check with a fake model: one request, agreement clears the flag, disagreement
    # replaces the value, and digit fields are never part of the request.
    from schema import empty_record

    img = Image.new("RGB", (400, 400), "white")
    rec = {**empty_record(), "name": "S.KUMARASAMV", "designation": "ASSISTANT", "blood_group": "Bovet",
           "aadhaar_no": "123412341234", "address_line1": "DOORNO 2LH"}
    meta = {"confidence": {"name": .93, "designation": .80, "blood_group": .88, "aadhaar_no": .5, "address_line1": .9},
            "regions": {k: [.1, .1, .5, .1] for k in ("name", "designation", "blood_group", "aadhaar_no", "address_line1")}}
    calls = []
    def fake(key, url, prompt, model):
        calls.append(prompt)
        return {"name": "S. KUMARASAMY", "designation": "Assistant", "blood_group": "B+ve",
                "address": {"line1": "DOOR NO 24", "line2": "", "taluk": "", "district": ""}}
    out, m = recheck(img, rec, meta, "key", ask=fake)
    assert len(calls) == 1 and "123412341234" not in calls[0], calls
    assert out["name"] == "S. KUMARASAMY" and "name" in m["online_check"]["changed"], m
    assert m["confidence"]["designation"] == 1.0 and out["blood_group"] == "B +ve", (out, m)
    assert out["address_line1"] == "DOOR NO 24" and out["aadhaar_no"] == "123412341234"
    print("groq_check self-check OK")
