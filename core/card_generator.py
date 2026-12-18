"""Portrait CR-80 card faces matching the TNCSC studio layout."""
from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from schema import coerce_record

WIDTH, HEIGHT = round(53.98 / 25.4 * 300), round(85.60 / 25.4 * 300)
MM_TO_PT = 72 / 25.4
COLORS = {"green": "#008d50", "blue": "#0077a8", "red": "#c43237"}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    folder = Path("C:/Windows/Fonts")
    names = ["arialbd.ttf", "calibrib.ttf"] if bold else ["arial.ttf", "calibri.ttf"]
    for name in names:
        path = folder / name
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


def _load_emblem(name: str, fallback: Path, size: tuple[int, int]) -> Image.Image:
    assets = Path(__file__).resolve().parents[1] / "assets"
    path = assets / "card" / name
    if not path.is_file():
        path = fallback
    with Image.open(path) as source:
        emblem = source.convert("RGBA")
    return ImageOps.contain(emblem, size, method=Image.Resampling.LANCZOS)


def _base(color: str, header_height: int) -> tuple[Image.Image, ImageDraw.ImageDraw, str]:
    if color not in COLORS:
        color = "blue"
    primary = COLORS[color]
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH - 1, header_height), fill=primary)
    return image, draw, primary


def _fit(draw: ImageDraw.ImageDraw, value: str, xy: tuple[int, int], max_width: int,
         size: int, fill: str = "#142d3d", bold: bool = False) -> None:
    while size > 17 and draw.textbbox((0, 0), value, font=_font(size, bold))[2] > max_width:
        size -= 1
    draw.text(xy, value, font=_font(size, bold), fill=fill)


def _center(draw: ImageDraw.ImageDraw, value: str, y: int, max_width: int, size: int,
            color: str, bold: bool = True) -> None:
    font = _font(size, bold)
    while size > 13 and draw.textbbox((0, 0), value, font=font)[2] > max_width:
        size -= 1
        font = _font(size, bold)
    draw.text((WIDTH // 2, y), value, fill=color, font=font, anchor="mt")


def _wrap(draw: ImageDraw.ImageDraw, text: str, max_width: int, font: ImageFont.FreeTypeFont) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        cand = f"{line} {word}" if line else word
        if line and draw.textbbox((0, 0), cand, font=font)[2] > max_width:
            lines.append(line)
            line = word
        else:
            line = cand
    if line:
        lines.append(line)
    return lines


def _safe_asset(path: str, output_dir: Path) -> Image.Image | None:
    if not path:
        return None
    candidate = Path(path).resolve()
    if candidate.parent != output_dir.resolve() or not candidate.is_file():
        return None
    try:
        with Image.open(candidate) as source:
            return source.copy()
    except Exception:
        return None


def _fmt_dob(value: str) -> str:
    return value.replace("/", ".")


def _fmt_blood(value: str) -> str:
    m = re.fullmatch(r"([A-Za-z0-9]+)\s*([+-])\s*ve", value.strip(), re.I)
    return f"\u2018{m[1].upper()}\u2019 {m[2]}ve" if m else value


def _fmt_aadhaar(value: str) -> str:
    digits = re.sub(r"\s+", "", value)
    return f"{digits[:4]} {digits[4:8]} {digits[8:]}" if re.fullmatch(r"\d{12}", digits) else value


def _with_tag(value: str, tag: str) -> str:
    return value if re.search(rf"\(\s*{tag}\s*\)", value, re.I) else f"{value} ({tag})"


def render_front(record: dict[str, str], output_dir: Path,
                 card_color: str = "blue") -> Image.Image:
    record = coerce_record(record)
    image, draw, primary = _base(card_color, 220)
    assets = Path(__file__).resolve().parents[1] / "assets"
    fallback = assets / "logo.png"
    if not fallback.exists():
        fallback = assets / "tncsc_logo.png"
    left_emblem = _load_emblem("emblem_left.png", fallback, (114, 129))
    right_emblem = _load_emblem("emblem_right.png", fallback, (105, 118))
    image.paste(left_emblem, (29, 46), left_emblem)
    image.paste(right_emblem, (WIDTH - 29 - right_emblem.width, 53), right_emblem)

    heading = (
        "TAMIL NADU CIVIL", "SUPPLIES CORPORATION", "CHENNAI - NORTH",
        "9, Conron Smith Road,", "Gopalapuram, Chennai - 600 086.",
        "Ph : 2835 1504 / 14 / 65",
    )
    y = 42
    for text, size in zip(heading, (21, 20, 19, 18, 17, 17)):
        draw.text((WIDTH // 2, y), text, fill="white", font=_font(size, True), anchor="mt")
        y += 25

    pw, ph, radius = 230, 308, 14
    px, py = (WIDTH - pw) // 2, 248
    photo = _safe_asset(record["photo_path"], output_dir)
    if photo:
        fitted = ImageOps.fit(photo.convert("RGB"), (pw, ph), method=Image.Resampling.LANCZOS)
        mask = Image.new("L", (pw, ph), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=radius, fill=255)
        image.paste(fitted, (px, py), mask)
    draw.rounded_rectangle((px - 2, py - 2, px + pw + 1, py + ph + 1),
                           radius=radius + 2, outline=primary, width=4)

    y = 584
    ecpf = f"ECPF No. : {record['ecpf_no']}" if record["ecpf_no"] else "ECPF No. : —"
    for value, size in ((record["name"], 35), (record["designation"], 34), (ecpf, 33)):
        _center(draw, value, y, WIDTH - 44, size, primary)
        y += 61

    auth_sig = assets / "authority_signature.png"
    if not auth_sig.is_file():
        auth_sig = assets / "card" / "default_signature.png"
    if auth_sig.is_file():
        with Image.open(auth_sig) as source:
            sig = source.convert("RGBA")
        sig.thumbnail((182, 72), Image.Resampling.LANCZOS)
        image.paste(sig, (WIDTH - sig.width - 52, 818), sig)

    bar_y = 894
    draw.rectangle((0, bar_y, WIDTH - 1, bar_y + 38), fill=primary)
    draw.text((WIDTH - 52, bar_y + 8), "Issuing Authority", fill="white",
              font=_font(22, True), anchor="rt")
    draw.text((WIDTH - 36, bar_y + 49), "DRO / Senior Regional Manager",
              fill=primary, font=_font(23), anchor="rt")
    draw.rectangle((7, 7, WIDTH - 8, HEIGHT - 8), outline="#242424", width=3)
    return image


def render_back(record: dict[str, str], output_dir: Path,
                card_color: str = "blue") -> Image.Image:
    record = coerce_record(record)
    image, draw, primary = _base(card_color, 104)

    def row(label: str, value: str, y: int) -> None:
        draw.text((51, y), label, fill="#333233", font=_font(28))
        draw.text((262, y), ":", fill="#414041", font=_font(28))
        _fit(draw, value or "—", (286, y), WIDTH - 314, 28, fill=primary)

    parts = []
    if record["address_line1"]:
        parts.append(record["address_line1"].rstrip(",.") + ",")
    if record["address_line2"]:
        parts.append(record["address_line2"].rstrip(",.") + ",")
    if record["address_taluk"]:
        parts.append(_with_tag(record["address_taluk"].rstrip(",."), "tk") + ",")
    if record["address_district"]:
        parts.append(_with_tag(record["address_district"].rstrip(",."), "dt") + ",")
    addr_font = _font(27)
    lines = [line for part in parts for line in _wrap(draw, part, WIDTH - 314, addr_font)]
    if record["address_pincode"]:
        lines.append(f"Pincode : {record['address_pincode']}.")
    lines = lines[:7]

    draw.text((51, 149), "Address", fill="#333233", font=_font(28))
    draw.text((262, 149), ":", fill="#414041", font=_font(28))
    pitch = 33 if len(lines) > 6 else 36
    if lines:
        for index, line in enumerate(lines):
            _fit(draw, line, (286, 149 + index * pitch), WIDTH - 314, 27, fill=primary)
    else:
        _fit(draw, "—", (286, 149), WIDTH - 314, 27, fill=primary)

    row("Contact No.", ", ".join(filter(None, (record["contact_no1"], record["contact_no2"]))), 392)
    row("Blood Group", _fmt_blood(record["blood_group"]) if record["blood_group"] else "", 496)
    row("Date of Birth", _fmt_dob(record["dob"]) if record["dob"] else "", 565)
    row("Aadhar No.", _fmt_aadhaar(record["aadhaar_no"]) if record["aadhaar_no"] else "", 634)

    signature = _safe_asset(record["signature_path"], output_dir)
    if signature:
        signature.thumbnail((290, 74), Image.Resampling.LANCZOS)
        image.paste(signature, (WIDTH - signature.width - 52, 780),
                    signature if signature.mode == "RGBA" else None)
    draw.text((WIDTH - 52, 862), "Holder\u2019s Signature", fill=primary,
              font=_font(22, True), anchor="rt")

    draw.rectangle((0, 891, WIDTH - 1, HEIGHT - 1), fill=primary)
    draw.text((WIDTH // 2, 916),
              "The responsibility of a preservation of the I.D.",
              fill="white", font=_font(20, True), anchor="mt")
    draw.text((WIDTH // 2, 947),
              "Card is on the Card Holder It is not Transferable",
              fill="white", font=_font(20, True), anchor="mt")
    draw.rectangle((7, 7, WIDTH - 8, HEIGHT - 8), outline="#242424", width=3)
    return image


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(300, 300))
    return buffer.getvalue()


def pdf_bytes(front: Image.Image, back: Image.Image) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(53.98 * MM_TO_PT, 85.60 * MM_TO_PT))
    for side in (front, back):
        pdf.drawImage(ImageReader(side), 0, 0, width=53.98 * MM_TO_PT,
                      height=85.60 * MM_TO_PT)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
