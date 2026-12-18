"""The single, locked employee record contract."""
from __future__ import annotations

import datetime as dt
import re

FIELDS = (
    "name", "designation", "ecpf_no", "address_line1", "address_line2",
    "address_taluk", "address_district", "address_pincode", "contact_no1",
    "contact_no2", "blood_group", "dob", "aadhaar_no", "photo_path",
    "signature_path",
)


def empty_record() -> dict[str, str]:
    return {key: "" for key in FIELDS}


def coerce_record(value: dict) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise ValueError("Record keys must match the locked TNCSC schema exactly")
    return {key: str(value[key] or "").strip() for key in FIELDS}


def normalize_record(value: dict) -> dict[str, str]:
    record = coerce_record(value)
    record["designation"] = re.sub(r"\s+", " ", record["designation"].upper())
    record["designation"] = {
        "ASSITANT": "ASSISTANT",
        "ASST": "ASSISTANT",
        "J.A": "JUNIOR ASSISTANT",
        "J:A": "JUNIOR ASSISTANT",
        "JA": "JUNIOR ASSISTANT",
        "JR. ASST": "JUNIOR ASSISTANT",
        "JR ASST": "JUNIOR ASSISTANT",
        "JR.ASST": "JUNIOR ASSISTANT",
    }.get(record["designation"], record["designation"])
    for key in ("ecpf_no", "address_pincode", "contact_no1", "contact_no2", "aadhaar_no"):
        record[key] = re.sub(r"\s", "", record[key])
    record["name"] = re.sub(r"\s+", " ", record["name"].upper())
    for key in ("address_line1", "address_line2", "address_taluk", "address_district"):
        record[key] = re.sub(r"\s+", " ", record[key].upper())
    blood = re.sub(r"[\s:\"'(),.\ufffd]+", "", record["blood_group"].upper())
    if blood.startswith("0"):
        blood = "O" + blood[1:]
    match = re.fullmatch(
        r"(A1|A1B|AB|A|B|O)(\+|\-|P|\+?POS(?:ITIVE|V)?|\-?NEG(?:ATIVE|V)?|\+VE|\-VE|TVE)",
        blood,
    )
    if match:
        neg = match[2].startswith("-") or "NEG" in match[2]
        record["blood_group"] = match[1] + (" -ve" if neg else " +ve")
    raw_date = record["dob"].strip().strip(".").replace("|", "1")
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            record["dob"] = dt.datetime.strptime(raw_date, fmt).strftime("%d/%m/%Y")
            break
        except ValueError:
            pass
    else:
        for pat in (
            r"^(\d{1,2})\D+(\d{1,2})\D+(\d{4})$",
            r"^(\d{2})1(\d{2})\D+(\d{4})$",
            r"^(\d{2})\D?(\d{2})\D?(\d{4})$",
        ):
            m = re.fullmatch(pat, raw_date)
            if m:
                try:
                    record["dob"] = dt.datetime(int(m[3]), int(m[2]), int(m[1])).strftime("%d/%m/%Y")
                    break
                except ValueError:
                    pass
    return record


def validate_record(record: dict[str, str]) -> dict[str, str]:
    issues: dict[str, str] = {}
    for key in FIELDS:
        if "\ufffd" in record.get(key, ""):
            issues[key] = "Correct unsupported OCR characters"
        if key not in record or not str(record[key]).strip():
            if key not in {"contact_no2"}:
                issues[key] = "Required"
    for key, length in (("ecpf_no", 6), ("address_pincode", 6), ("contact_no1", 10), ("contact_no2", 10), ("aadhaar_no", 12)):
        value = record.get(key, "")
        if value and not re.fullmatch(rf"\d{{{length}}}", value):
            issues[key] = f"Enter {length} digits"
    try:
        parsed = dt.datetime.strptime(record.get("dob", ""), "%d/%m/%Y").date()
        if parsed > dt.date.today() or parsed.strftime("%d/%m/%Y") != record.get("dob"):
            raise ValueError
    except ValueError:
        issues["dob"] = "Use DD/MM/YYYY"
    if record.get("blood_group") and not re.fullmatch(r"(?:A1?|A1?B|B|O) [+-]ve", record["blood_group"]):
        issues["blood_group"] = "Use A/B/AB/O with +ve or -ve"
    return issues
