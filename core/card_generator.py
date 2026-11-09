"""Portrait CR-80 card faces based on the supplied TNCSC reference."""
from __future__ import annotations

import io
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


def _base(color: str) -> tuple[Image.Image, ImageDraw.ImageDraw, str]:
    if color not in COLORS:
        color = "blue"
    primary = COLORS[color]
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((7, 7, WIDTH - 8, HEIGHT - 8), outline="#242424", width=3)
    draw.rectangle((9, 9, WIDTH - 10, 222), fill=primary)
    draw.rectangle((9, 215, WIDTH - 10, 224), fill=primary)
    assets = Path(__file__).resolve().parents[1] / "assets"
    logo_path = assets / "logo.png"
    if not logo_path.exists():
        logo_path = assets / "tncsc_logo.png"
    with Image.open(logo_path) as source:
        logo = source.convert("RGBA")
    logo.thumbnail((102, 102), Image.Resampling.LANCZOS)
    pad = Image.new("RGBA", (112, 112), "white")
    pad.alpha_composite(logo, ((112 - logo.width) // 2, (112 - logo.height) // 2))
    image.paste(pad.convert("RGB"), (28, 48))
    center = WIDTH // 2 + 48
    heading = ("TAMIL NADU CIVIL", "SUPPLIES CORPORATION", "CHENNAI - NORTH",
               "9, Conron Smith Road,", "Gopalapuram, Chennai - 600 086.",
               "Ph : 2835 1504 / 14 / 65")
    sizes = (22, 21, 18, 16, 15, 15)
    y = 49
    for text, size in zip(heading, sizes):
        font = _font(size, True)
        draw.text((center, y), text, fill="white", font=font, anchor="mt")
        y += 25 if size > 18 else 21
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


def render_front(record: dict[str, str], output_dir: Path,
                 card_color: str = "blue") -> Image.Image:
    record = coerce_record(record)
    image, draw, primary = _base(card_color)
    photo = _safe_asset(record["photo_path"], output_dir)
    if photo:
        photo = ImageOps.fit(photo.convert("RGB"), (260, 300))
        image.paste(photo, ((WIDTH - 260) // 2, 253))
    draw.rectangle(((WIDTH - 264) // 2, 251, (WIDTH + 264) // 2, 557),
                   outline=primary, width=5)
    y = 565
    for value, size in ((record["name"], 31), (record["designation"], 29),
                        (f"ECPF No. : {record['ecpf_no']}" if record["ecpf_no"] else "ECPF No. : —", 29)):
        _center(draw, value, y, WIDTH - 38, size, primary)
        y += 51
    # Authority area is separate from the holder's signature on the back.
    bar_y = HEIGHT - 139
    draw.rectangle((9, bar_y, WIDTH - 10, bar_y + 28), fill=primary)
    draw.text((WIDTH // 2, bar_y + 2), "Issuing Authority", fill="white",
              font=_font(17, True), anchor="mt")
    draw.text((WIDTH - 26, bar_y + 39), "DRO / Senior Regional Manager",
              fill=primary, font=_font(17), anchor="rt")
    return image


def render_back(record: dict[str, str], output_dir: Path,
                card_color: str = "blue") -> Image.Image:
    record = coerce_record(record)
    image, draw, primary = _base(card_color)
    # Back has a shallow top band in the sample card rather than the full front heading.
    draw.rectangle((9, 9, WIDTH - 10, 100), fill=primary)
    draw.rectangle((9, 101, WIDTH - 10, 224), fill="white")

    def row(label, value, y, height=42, label_size=19, value_size=20):
        draw.text((45, y), label, fill="#303030", font=_font(label_size))
        draw.text((202, y), ":", fill="#303030", font=_font(label_size))
        _fit(draw, value or "—", (226, y), WIDTH - 255, value_size, fill=primary)

    address = [record[key] for key in ("address_line1", "address_line2", "address_taluk",
                                      "address_district", "address_pincode") if record[key]]
    row("Address", address[0] if address else "", 127, 43)
    for index, line in enumerate(address[1:5]):
        _fit(draw, line, (226, 165 + index * 37), WIDTH - 255, 18, fill=primary)
    y = max(342, 175 + len(address[1:5]) * 37)
    row("Contact No.", " / ".join(filter(None, (record["contact_no1"], record["contact_no2"]))),
        y, 83)
    row("Blood Group", record["blood_group"], y + 70, 82)
    row("Date of Birth", record["dob"], y + 140, 82)
    row("Aadhar No.", record["aadhaar_no"], y + 210, 84)
    signature = _safe_asset(record["signature_path"], output_dir)
    sig_y = HEIGHT - 245
    if signature:
        signature.thumbnail((300, 82), Image.Resampling.LANCZOS)
        x = WIDTH - signature.width - 36
        image.paste(signature, (x, sig_y), signature if signature.mode == "RGBA" else None)
    draw.text((WIDTH - 33, HEIGHT - 157), "Holder's Signature", fill=primary,
              font=_font(16, True), anchor="rt")
    draw.rectangle((9, HEIGHT - 127, WIDTH - 10, HEIGHT - 9), fill=primary)
    draw.text((WIDTH // 2, HEIGHT - 107),
              "The responsibility of a preservation of the I.D.",
              fill="white", font=_font(15, True), anchor="mt")
    draw.text((WIDTH // 2, HEIGHT - 84),
              "Card is on the Card Holder It is not Transferable",
              fill="white", font=_font(15, True), anchor="mt")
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
