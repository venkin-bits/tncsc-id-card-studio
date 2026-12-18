"""Offline handwriting extraction bound to the immutable employee schema."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import numpy as np
from PIL import Image

from schema import empty_record, normalize_record
from core.cropper import crop_fraction, detect_signature_crop, ink_mask, prepare_handwriting
from core.local_ocr import detect_bounds, recognize_line

_LABEL_PATTERNS = (
    ("name", re.compile(r"^NAME")),
    ("ecpf_no", re.compile(r"^ECPF")),
    ("designation", re.compile(r"^DESIGNATION")),
    ("dob", re.compile(r"^DATE\s*[O0]F\s*BIRTH|^DOB")),
    ("blood_group", re.compile(r"^BLOOD\s*GROUP")),
    ("aadhaar_no", re.compile(r"^AADHA")),
    ("address", re.compile(r"^ADDRESS")),
    ("phone", re.compile(r"^(?:PHONE|CONTACT)")),
    ("signature", re.compile(r"(?:SIGNATURE|SPECIMEN)")),
)

_PREFIX_PATTERNS = {
    "name": r"^\s*NAME[\s:.\-\ufffd]*",
    "ecpf_no": r"^\s*ECPF\s*(?:NO)?[\s:.\-\ufffd]*",
    "designation": r"^\s*DESIGNATION[\s:.\-\ufffd]*",
    "dob": r"^\s*DATE\s*[O0]F\s*BIRTH[\s:.\-\ufffd]*",
    "blood_group": r"^\s*BLOOD\s*GROUP[\s:.\-\ufffd]*",
    "aadhaar_no": r"^\s*AADHA+R\s*(?:NO|CARD)?[\s:.\-\ufffd]*",
    "address": r"^\s*ADDRESS[\s:.\-\ufffd]*",
    "phone": r"^\s*(?:PHONE|CONTACT\s*(?:NO)?)[\s:.\-\ufffd]*",
}

_DIGIT_FIXES = str.maketrans({"O": "0", "o": "0", "b": "6", "I": "1", "l": "1"})


def _match_label(text: str) -> str | None:
    clean = re.sub(r"[^A-Z0-9 ]", "", text.upper()).strip()
    for kind, pattern in _LABEL_PATTERNS:
        if pattern.search(clean):
            return kind
    return None


def _strip_prefix(text: str, label: str) -> str:
    pattern = _PREFIX_PATTERNS.get(label)
    return re.sub(pattern, "", text, flags=re.IGNORECASE).strip() if pattern else text.strip()


def _clean_numeric(value: str, allow_a4: bool = False) -> str:
    cleaned = re.sub(r"[\s:.\-]+", "", value.strip())
    if "\ufffd" in cleaned:
        return value.strip()
    cleaned = cleaned.translate(_DIGIT_FIXES)
    if allow_a4:
        cleaned = cleaned.replace("A", "4")
    return cleaned


def _split_address(lines: list[str]) -> tuple[str, str, str, str, str]:
    joined = ", ".join(lines)
    pincode = ""
    pin_m = re.search(r"(?<!\d)(6\d{2}\s?\d{3})(?!\d)", joined)
    if not pin_m:
        pin_m = re.search(r"(?:PIN(?:\s*CODE)?[\s:.\-]*)?\b(6[0-9OolIbA]{2}\s?[0-9OolIbA]{3})\b", joined)
    if not pin_m:
        pin_m = re.search(r"(?<!\d)(\d{6})(?!\d)", joined)
    if pin_m:
        raw_pin = pin_m.group(1)
        pincode = _clean_numeric(raw_pin, allow_a4=True)
        lines = [
            re.sub(r"[,]?\s*(?:PIN(?:\s*CODE)?[\s:.\-]*)?" + re.escape(raw_pin) + r"\.?", "",
                   line, flags=re.I).strip(" ,.-:")
            for line in lines
        ]
        lines = [line for line in lines if line]

    taluk = district = ""
    rest: list[str] = []
    for line in lines:
        tk_m = re.search(r"([A-Z0-9 .]+?)\s*(?:\(\s*T\.?\s*K\s*\)|TALUK\b)", line, re.I)
        dt_m = re.search(r"([A-Z0-9 .]+?)\s*(?:\(\s*D\.?\s*T\s*\)|DIST(?:RICT)?\b)", line, re.I)
        rem = line
        if tk_m and not taluk:
            cand = tk_m.group(1).strip(" ,.-:()")
            if "," in cand:
                head, cand = cand.rsplit(",", 1)
                rest.append(head.strip(" ,.-:"))
            taluk = cand.strip(" ,.-:")
            rem = rem[:tk_m.start()] + " " + rem[tk_m.end():]
        if dt_m and not district:
            cand = dt_m.group(1).strip(" ,.-:()")
            if tk_m and tk_m.end() <= dt_m.start():
                cand = line[tk_m.end():dt_m.start()].strip(" ,.-:()")
            elif "," in cand:
                head, cand = cand.rsplit(",", 1)
                if not tk_m:
                    rest.append(head.strip(" ,.-:"))
            district = cand.strip(" ,.-:")
            rem = re.sub(re.escape(dt_m.group(0)), "", rem).strip()
        rem = rem.strip(" ,.-:")
        if rem:
            rest.append(rem)

    if not district and rest and re.search(r"\bCHENNAI\b", rest[-1], re.I):
        if re.fullmatch(r"CHENNAI", rest[-1].strip(), re.I):
            district = "CHENNAI"
            rest.pop()
        else:
            m_ch = re.search(r"[,]?\s*\b(CHENNAI)\b\s*$", rest[-1], re.I)
            if m_ch:
                district = "CHENNAI"
                left = rest[-1][:m_ch.start()].strip(" ,.-:")
                if left:
                    rest[-1] = left
                else:
                    rest.pop()

    line1 = rest[0] if len(rest) >= 1 else ""
    line2 = rest[1] if len(rest) >= 2 else ""
    if not taluk and len(rest) >= 3:
        taluk = rest[2]
    if not district and len(rest) >= 4:
        district = rest[3]
    elif len(rest) > 2 and not taluk and district:
        taluk = rest[2]
    return line1, line2, taluk, district, pincode


def _extract_by_regions(image: Image.Image, regions: dict) -> tuple[dict[str, str], dict, dict, dict]:
    record, confidence, unknown, raw = empty_record(), {}, {}, {}
    for field, box in regions.items():
        if field in {"photo_path", "signature_path"}:
            continue
        crop = crop_fraction(image, box)
        if np.count_nonzero(ink_mask(crop)) < 8:
            continue
        result = recognize_line(prepare_handwriting(crop))
        record[field] = raw[field] = result["text"]
        confidence[field] = result["confidence"]
        if result["unknown_classes"]:
            unknown[field] = result["unknown_classes"]
    return record, confidence, unknown, raw


def extract_local(image: Image.Image) -> tuple[dict[str, str], dict]:
    started = time.monotonic()
    regions_path = Path(__file__).resolve().parents[1] / "config" / "regions.json"
    regions = json.loads(regions_path.read_text("utf-8"))
    width, height = image.size
    bounds, method = detect_bounds(image)
    boxes = []
    for x, y, w, h in bounds:
        xf, yf, wf, hf = x / width, y / height, w / width, h / height
        if yf < 0.12 or w < 14 or h < 10:
            continue
        result = recognize_line(image.crop((x, y, x + w, y + h)))
        text = result["text"].strip()
        if not text:
            continue
        boxes.append({
            "x": xf, "y": yf, "w": wf, "h": hf,
            "cx": xf + wf / 2, "cy": yf + hf / 2,
            "text": text, "conf": result["confidence"],
            "unknown": result["unknown_classes"], "px": (x, y, w, h),
        })

    anchors, values = {}, []
    for box in boxes:
        label = _match_label(box["text"]) if (box["x"] < 0.32 or "SIGNAT" in box["text"].upper()) else None
        if label and label not in anchors:
            anchors[label] = box
            # Split merged label+value rows (e.g. small horizontal gap without colon).
            if label != "signature" and box["w"] > 0.19:
                rem = _strip_prefix(box["text"], label)
                if rem and label != "address":
                    values.append({**box, "text": rem, "forced": label})
                else:
                    x, y, w, h = box["px"]
                    split_x = max(x + round(width * 0.12),
                                  round(width * (0.38 if label in {"designation", "dob", "blood_group"} else 0.315)))
                    if split_x < x + w - 12:
                        sub = recognize_line(image.crop((split_x, y, x + w, y + h)))
                        stripped = _strip_prefix(sub["text"], label)
                        if stripped:
                            values.append({**box, "x": split_x / width, "w": (x + w - split_x) / width,
                                           "text": stripped, "conf": sub["confidence"],
                                           "unknown": sub["unknown_classes"], "forced": label})
                            continue
                    if rem:
                        values.append({**box, "text": rem, "forced": label})
        else:
            values.append(box)

    if len(anchors) < 3:
        record, confidence, unknown, raw = _extract_by_regions(image, regions)
        field_regions = regions
    else:
        record, confidence, unknown, raw = empty_record(), {}, {}, {}
        field_regions = dict(regions)

        for field in ("name", "ecpf_no", "designation", "dob", "blood_group", "aadhaar_no"):
            forced = [v for v in values if v.get("forced") == field]
            if forced:
                chosen = forced
            elif field in anchors:
                ay = anchors[field]["cy"]
                ax_end = anchors[field]["x"] + anchors[field]["w"]
                cands = [v for v in values if abs(v["cy"] - ay) < 0.042
                         and v["x"] >= ax_end - 0.02 and not v.get("forced")]
                if not cands:
                    continue
                best_cy = min(cands, key=lambda v: abs(v["cy"] - ay))["cy"]
                chosen = sorted([v for v in cands if abs(v["cy"] - best_cy) < 0.02],
                                key=lambda v: v["x"])
            else:
                continue
            raw_text = " ".join(v["text"].lstrip(":.- \ufffd") for v in chosen).strip()
            raw[field] = raw_text
            record[field] = raw_text
            confidence[field] = round(float(np.mean([v["conf"] for v in chosen])), 4)
            unk = [c for v in chosen for c in v["unknown"] if v["text"].lstrip(":.- ") != v["text"] or True]
            # Drop leading colon unknown if stripping leading ':'/unk removed all '\ufffd'.
            if "\ufffd" in raw_text and unk:
                unknown[field] = unk
            x1 = min(v["x"] for v in chosen)
            y1 = min(v["y"] for v in chosen)
            x2 = max(v["x"] + v["w"] for v in chosen)
            y2 = max(v["y"] + v["h"] for v in chosen)
            field_regions[field] = [round(x1, 4), round(y1, 4), round(x2 - x1, 4), round(y2 - y1, 4)]

        y_addr = anchors["address"]["cy"] if "address" in anchors else 0.65
        y_phone = anchors["phone"]["cy"] if "phone" in anchors else 0.72
        y_sig = anchors["signature"]["cy"] if "signature" in anchors else 0.82
        south_layout = "blood_group" in anchors and y_phone < anchors["blood_group"]["cy"]

        if south_layout:
            addr_boxes = [v for v in values if y_addr - 0.035 <= v["cy"] <= y_phone - 0.015 and v["x"] >= 0.30]
            phone_boxes = [v for v in values if y_phone - 0.025 <= v["cy"] <= anchors["blood_group"]["cy"] - 0.015 and v["x"] >= 0.30]
        else:
            bottom = [v for v in values if (y_addr - 0.04 <= v["cy"] <= y_sig + 0.02)
                      and not (v["x"] > 0.63 and v["cy"] > y_sig - 0.045)]
            bottom.sort(key=lambda v: (v["cy"], v["x"]))
            addr_boxes, phone_boxes = [], []
            for v in bottom:
                t = v["text"].strip()
                digits = re.sub(r"\D", "", t)
                is_phone_lbl = bool(re.match(r"^(?:PHONE|CELL|MOB|PH)", t, re.I)) or v.get("forced") == "phone"
                m_phone_sig = re.match(r"^[:.\-\s\ufffd]*(\d[\d\s]{8,12}\d)", t)
                if is_phone_lbl or (len(digits) >= 9 and not re.search(r"PIN|ST|RD|DT|TK", t, re.I) and v["cy"] > y_addr + 0.03):
                    phone_boxes.append(v)
                elif m_phone_sig and v["cy"] > y_phone:
                    phone_boxes.append({**v, "text": m_phone_sig.group(1)})
                else:
                    addr_boxes.append(v)

        addr_boxes.sort(key=lambda v: (v["cy"], v["x"]))
        addr_lines = [v["text"].lstrip(":.- \ufffd").strip() for v in addr_boxes]
        addr_lines = [line for line in addr_lines if line]
        if addr_boxes:
            ax1 = min(v["x"] for v in addr_boxes)
            ay1 = min(v["y"] for v in addr_boxes)
            ax2 = max(v["x"] + v["w"] for v in addr_boxes)
            ay2 = max(v["y"] + v["h"] for v in addr_boxes)
            addr_box = [round(ax1, 4), round(ay1, 4), round(ax2 - ax1, 4), round(ay2 - ay1, 4)]
            for key in ("address_line1", "address_line2", "address_taluk", "address_district", "address_pincode"):
                field_regions[key] = addr_box
            raw["address"] = "\n".join(addr_lines)
            addr_conf = round(float(np.mean([v["conf"] for v in addr_boxes])), 4)
            for key in ("address_line1", "address_line2", "address_taluk", "address_district", "address_pincode"):
                confidence[key] = addr_conf
        l1, l2, tk, dt, pin = _split_address(addr_lines)
        record["address_line1"], record["address_line2"] = l1, l2
        record["address_taluk"], record["address_district"], record["address_pincode"] = tk, dt, pin

        phone_text = " ".join(v["text"] for v in phone_boxes)
        phones = re.findall(r"(?<!\d)(?:\d[\s\-]?){9,11}\d(?!\d)", phone_text)
        phones = [re.sub(r"\D", "", ph)[-10:] for ph in phones if len(re.sub(r"\D", "", ph)) >= 10]
        if phones:
            record["contact_no1"] = raw["contact_no1"] = phones[0]
            confidence["contact_no1"] = round(float(np.mean([v["conf"] for v in phone_boxes])), 4)
            if len(phones) > 1:
                record["contact_no2"] = raw["contact_no2"] = phones[1]
                confidence["contact_no2"] = confidence["contact_no1"]
            px1 = min(v["x"] for v in phone_boxes)
            py1 = min(v["y"] for v in phone_boxes)
            px2 = max(v["x"] + v["w"] for v in phone_boxes)
            py2 = max(v["y"] + v["h"] for v in phone_boxes)
            field_regions["contact_no1"] = [round(px1, 4), round(py1, 4), round(px2 - px1, 4), round(py2 - py1, 4)]

        sig_label = anchors["signature"]["px"] if "signature" in anchors else None
        sig_crop = detect_signature_crop(image, sig_label, south_layout=south_layout)
        field_regions["signature_path"] = list(sig_crop)

    # Clean common OCR digit confusions only when no unknown class is present in the field.
    for key in ("ecpf_no", "aadhaar_no", "contact_no1", "contact_no2", "address_pincode"):
        if record[key] and key not in unknown:
            record[key] = _clean_numeric(record[key], allow_a4=(key == "address_pincode"))

    normalized = normalize_record(record)
    # Never silently remove an undecoded character from a numeric identifier.
    for field in unknown:
        normalized[field] = record[field]
    return normalized, {
        "method": "local",
        "bounds_method": method,
        "bounds_count": len(bounds),
        "confidence": confidence,
        "unknown_classes": unknown,
        "raw_text": raw,
        "regions": field_regions,
        "seconds": round(time.monotonic() - started, 2),
        "warning": "Compare every field with the form. Fields marked Check were hard to read; \uFFFD marks a character the reader could not identify.",
    }
