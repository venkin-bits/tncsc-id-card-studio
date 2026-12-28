"""57 × 87 mm Pillow & CorelDRAW-ready SVG card renderer driven by core/card_spec.py.

Mandatory v2.1 specifications:
- Zero black/dark outer border around front or back faces.
- PNG & JPEG exports (true 300 or 600 DPI metadata) + standalone vector SVG (CorelDRAW-ready). Zero PDF.
- White badge backings behind left & right header emblems.
- Primary-color values on BOTH front and back matching official reference cards.
- Native OS font cascade (built-in Windows Arial first, no 3rd-party font downloads required).
- Fast NumPy/Pillow clean_signature() artifact stripping.
"""
from __future__ import annotations

import base64
import html
import io
import os
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from core.card_spec import (
    BRANCHES,
    CARD_SPEC,
    COLORS,
    DPI,
    HEIGHT,
    MM_HEIGHT,
    MM_WIDTH,
    SAFE_MARGIN_MM,
    WIDTH,
    resolve_color,
)
from core.paths import ASSETS_DIR, CARD_ASSETS_DIR, FONTS_DIR
from schema import coerce_record


def _normalize_dpi(dpi: int | str | None) -> int:
    try:
        return 600 if int(dpi or DPI) == 600 else DPI
    except (TypeError, ValueError):
        return DPI


def _font_candidates(bold: bool) -> list[Path]:
    """OS fonts first (Arial, Segoe UI, Calibri), then optional LiberationSans. Never download."""
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if bold:
        os_fonts = [
            win_fonts / "arialbd.ttf",
            win_fonts / "segoeuib.ttf",
            win_fonts / "calibrib.ttf",
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ]
        optional_liberation = [
            FONTS_DIR / CARD_SPEC["fonts"]["bold"],
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ]
    else:
        os_fonts = [
            win_fonts / "arial.ttf",
            win_fonts / "segoeui.ttf",
            win_fonts / "calibri.ttf",
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        ]
        optional_liberation = [
            FONTS_DIR / CARD_SPEC["fonts"]["regular"],
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
    return os_fonts + optional_liberation


@lru_cache(maxsize=128)
def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """Load TrueType font from the OS cascade; fall back to Pillow default (no downloads)."""
    safe_size = max(8, int(round(size)))
    for candidate in _font_candidates(bold):
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=safe_size)
            except OSError:
                continue
    for family in (("arialbd.ttf", "arial.ttf") if bold else ("arial.ttf",)):
        try:
            return ImageFont.truetype(family, size=safe_size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=safe_size)
    except TypeError:
        return ImageFont.load_default()


def _load_emblem(name: str, fallback: Path, size: tuple[int, int]) -> Image.Image:
    path = CARD_ASSETS_DIR / name
    if not path.is_file():
        path = fallback
    if path.is_file():
        with Image.open(path) as source:
            emblem = source.convert("RGBA")
        return ImageOps.contain(emblem, size, method=Image.Resampling.LANCZOS)
    placeholder = Image.new("RGBA", size, (255, 255, 255, 0))
    return placeholder


def _emblem_path(name: str, fallback: Path) -> Path | None:
    path = CARD_ASSETS_DIR / name
    if path.is_file():
        return path
    return fallback if fallback.is_file() else None


def clean_signature(image: Image.Image) -> Image.Image:
    """Strip bottom horizontal scan artifact bars, punch out white paper, and auto-crop ink."""
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    height, width = rgba.shape[:2]
    if height == 0 or width == 0:
        return image.convert("RGBA")

    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]
    is_white = (rgb[:, :, 0] > 232) & (rgb[:, :, 1] > 232) & (rgb[:, :, 2] > 232)
    is_ink = (alpha > 40) & (~is_white)

    bottom = height
    min_keep = max(1, height // 2)
    while bottom > min_keep:
        if float(is_ink[bottom - 1].mean()) > 0.65:
            bottom -= 1
        else:
            break

    rgba = rgba[:bottom]
    is_white = is_white[:bottom]
    rgba[is_white, 3] = 0

    ys, xs = np.nonzero(rgba[:, :, 3] > 25)
    if xs.size == 0 or ys.size == 0:
        return Image.fromarray(rgba, mode="RGBA")

    pad = 4
    x1 = max(0, int(xs.min()) - pad)
    y1 = max(0, int(ys.min()) - pad)
    x2 = min(rgba.shape[1], int(xs.max()) + 1 + pad)
    y2 = min(rgba.shape[0], int(ys.max()) + 1 + pad)
    return Image.fromarray(rgba[y1:y2, x1:x2], mode="RGBA")


def _safe_asset(path: str, allowed_dir: Path) -> Image.Image | None:
    if not path:
        return None
    candidate = Path(path).resolve()
    try:
        candidate.relative_to(allowed_dir.resolve())
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    try:
        with Image.open(candidate) as source:
            return source.copy()
    except OSError:
        return None


def _image_to_data_uri(image: Image.Image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _svg_root(width_mm: float, height_mm: float, view_w: float, view_h: float, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{width_mm}mm" height="{height_mm}mm" viewBox="0 0 {view_w} {view_h}">'
        f"{body}</svg>"
    )


def _svg_image(href: str, x, y, width, height, extra: str = "") -> str:
    if not href:
        return ""
    extras = f" {extra.strip()}" if extra.strip() else ""
    return (
        f'<image href="{href}" xlink:href="{href}" x="{x}" y="{y}" '
        f'width="{width}" height="{height}"{extras}/>'
    )


def _path_to_data_uri(path: Path | None, clean_sig: bool = False) -> str:
    if path is None or not path.is_file():
        return ""
    try:
        with Image.open(path) as source:
            img = clean_signature(source) if clean_sig else source.convert("RGBA")
            return _image_to_data_uri(img)
    except OSError:
        return ""


def _apply_safe_margin_raster(image: Image.Image) -> Image.Image:
    """Inset card artwork by SAFE_MARGIN_MM, bleeding edge colours out to the card edges.

    Text and images stay inside the safe area. The margin repeats the artwork's outermost
    pixels, so colour bands run to the trim edge and white areas stay white.
    """
    if SAFE_MARGIN_MM <= 0:
        return image
    cw, ch = image.size
    mx = max(1, round((SAFE_MARGIN_MM / float(MM_WIDTH)) * cw))
    my = max(1, round((SAFE_MARGIN_MM / float(MM_HEIGHT)) * ch))
    inner_w = max(1, cw - 2 * mx)
    inner_h = max(1, ch - 2 * my)
    fitted = image.convert("RGB").resize((inner_w, inner_h), Image.Resampling.LANCZOS)
    bled = np.pad(np.asarray(fitted), ((my, ch - inner_h - my), (mx, cw - inner_w - mx), (0, 0)), mode="edge")
    return Image.fromarray(bled, mode="RGB")


def _wrap_safe_margin_svg(inner_svg: str, primary: str, bands: list[tuple[float, float]]) -> str:
    """Inset SVG card artwork by SAFE_MARGIN_MM, with colour bands bleeding to the card edges.

    ``bands`` holds (y, height) of each full-width band in artwork coordinates. A band that
    touches the top or bottom of the artwork also bleeds to that edge of the card.
    """
    white = f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>'
    if SAFE_MARGIN_MM <= 0:
        return white + inner_svg
    mx = (SAFE_MARGIN_MM / float(MM_WIDTH)) * WIDTH
    my = (SAFE_MARGIN_MM / float(MM_HEIGHT)) * HEIGHT
    sx = (WIDTH - 2.0 * mx) / float(WIDTH)
    sy = (HEIGHT - 2.0 * my) / float(HEIGHT)
    bleed = []
    for y, height in bands:
        top = 0.0 if y <= 0 else my + y * sy
        bottom = float(HEIGHT) if y + height >= HEIGHT else my + (y + height) * sy
        bleed.append(f'<rect x="0" y="{top:.2f}" width="{WIDTH}" height="{bottom - top:.2f}" fill="{primary}"/>')
    return (
        white + "".join(bleed)
        + f'<g transform="translate({mx:.2f},{my:.2f}) scale({sx:.6f},{sy:.6f})">{inner_svg}</g>'
    )


def _base_canvas(color: str, header_height: int, scale: float = 1.0) -> tuple[Image.Image, ImageDraw.ImageDraw, str, int, int]:
    primary = COLORS.get(color, COLORS["blue"])
    cw = round(WIDTH * scale)
    ch = round(HEIGHT * scale)
    image = Image.new("RGB", (cw, ch), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, cw - 1, round(header_height * scale)), fill=primary)
    return image, draw, primary, cw, ch


def _wrap(draw: ImageDraw.ImageDraw, text: str, max_width: float, font: ImageFont.FreeTypeFont) -> list[str]:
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


def _wrap_approx(text: str, max_chars: int = 24) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        cand = f"{line} {word}" if line else word
        if line and len(cand) > max_chars:
            lines.append(line)
            line = word
        else:
            line = cand
    if line:
        lines.append(line)
    return lines


def _split_designation_lines(designation: str) -> list[str]:
    clean = str(designation or "").strip()
    if not clean:
        return ["DESIGNATION"]
    paren_idx = clean.find("(")
    if paren_idx > 2 and len(clean) > 18:
        return [clean[:paren_idx].strip(), clean[paren_idx:].strip()]
    if len(clean) <= 22:
        return [clean]
    words = clean.split()
    lines: list[str] = []
    line = ""
    for word in words:
        cand = f"{line} {word}" if line else word
        if line and len(cand) > 21:
            lines.append(line)
            line = word
        else:
            line = cand
    if line:
        lines.append(line)
    return lines[:2]


def _fit_left(draw: ImageDraw.ImageDraw, value: str, xy: tuple[int, int], max_width: float,
              size: int, fill: str, bold: bool = False, scale: float = 1.0) -> None:
    cur = size
    font = _load_font(round(cur * scale), bold)
    while cur > 16 and draw.textbbox((0, 0), value, font=font)[2] > max_width * scale:
        cur -= 1
        font = _load_font(round(cur * scale), bold)
    draw.text(xy, value, font=font, fill=fill)


def _center(draw: ImageDraw.ImageDraw, value: str, y: int, max_width: float, size: int,
            color: str, bold: bool = True, scale: float = 1.0) -> None:
    cur = size
    font = _load_font(round(cur * scale), bold)
    while cur > 14 and draw.textbbox((0, 0), value, font=font)[2] > max_width * scale:
        cur -= 1
        font = _load_font(round(cur * scale), bold)
    draw.text((round((WIDTH * scale) / 2), round(y * scale)), value, fill=color, font=font, anchor="mt")


def _fmt_blood(value: str) -> str:
    m = re.fullmatch(r"([A-Za-z0-9]+)\s*([+-])(?:ve)?", value.strip(), re.I)
    return f"\u2018{m[1].upper()}\u2019 {m[2]}ve" if m else value


def _fmt_aadhaar(value: str) -> str:
    digits = re.sub(r"\D+", "", value)
    return f"{digits[:4]} {digits[4:8]} {digits[8:12]}" if len(digits) == 12 else value


def _with_tag(value: str, tag: str) -> str:
    return value if re.search(rf"\(\s*{tag}\s*\)", value, re.I) else f"{value} ({tag})"


def _resolve_authority_signature(branch: str, custom_assets_dir: Path | None = None) -> Path | None:
    if custom_assets_dir is not None:
        custom = custom_assets_dir / f"signature_{branch}.png"
        if custom.is_file():
            return custom
        override_all = custom_assets_dir / "authority_signature.png"
        if override_all.is_file():
            return override_all

    branch_cfg = BRANCHES.get(branch, BRANCHES["north"])
    branch_sig = CARD_ASSETS_DIR / branch_cfg["signature"]
    if branch_sig.is_file():
        return branch_sig

    fallback = CARD_ASSETS_DIR / "default_signature.png"
    return fallback if fallback.is_file() else None


def _build_address_lines(record: dict[str, str], max_chars: int = 23) -> list[str]:
    parts: list[str] = []
    if record["address_line1"]:
        parts.append(record["address_line1"].rstrip(",.") + ",")
    if record["address_line2"]:
        parts.append(record["address_line2"].rstrip(",.") + ",")
    if record["address_taluk"]:
        parts.append(_with_tag(record["address_taluk"].rstrip(",."), "tk") + ",")
    if record["address_district"]:
        parts.append(_with_tag(record["address_district"].rstrip(",."), "dt") + ",")
    lines = [line for part in parts for line in _wrap_approx(part, max_chars)]
    if record["address_pincode"]:
        lines.append(f"Pincode - {record['address_pincode']}.")
    return lines[: CARD_SPEC["back"]["address_max_lines"]]


def render_front(
    record: dict[str, str],
    media_dir: Path,
    card_color: str = "blue",
    branch: str = "north",
    custom_assets_dir: Path | None = None,
    dpi: int = DPI,
) -> Image.Image:
    safe_dpi = _normalize_dpi(dpi)
    scale = safe_dpi / float(DPI)
    s = lambda v: round(v * scale)

    record = coerce_record(record)
    branch_key = branch if branch in BRANCHES else "north"
    branch_cfg = BRANCHES[branch_key]
    resolved_color = resolve_color(record["designation"], card_color)
    front_spec = CARD_SPEC["front"]

    image, draw, primary, cw, _ch = _base_canvas(resolved_color, front_spec["header_height"], scale=scale)
    fallback_logo = ASSETS_DIR / "logo.png"
    if not fallback_logo.is_file():
        fallback_logo = ASSETS_DIR / "tncsc_logo.png"

    el = front_spec["emblem_left"]
    er = front_spec["emblem_right"]

    # White badge backings matching official reference sheets
    lcx, lcy = (el["x"] + el["width"] / 2) * scale, (el["y"] + el["height"] / 2) * scale
    lr = float(el.get("badge_radius") or max(el["width"], el["height"]) * 0.54) * scale
    draw.ellipse((lcx - lr, lcy - lr, lcx + lr, lcy + lr), fill="white")
    draw.rounded_rectangle(
        (s(er["x"] - 6), s(er["y"] - 6), s(er["x"] + er["width"] + 6), s(er["y"] + er["height"] + 6)),
        radius=s(10),
        fill="white",
    )

    left_emblem = _load_emblem(el["asset"], fallback_logo, (s(el["width"] - 6), s(el["height"] - 8)))
    right_emblem = _load_emblem(er["asset"], fallback_logo, (s(er["width"] - 4), s(er["height"] - 4)))
    image.paste(
        left_emblem,
        (int(lcx - left_emblem.width / 2), int(lcy - left_emblem.height / 2)),
        left_emblem,
    )
    image.paste(
        right_emblem,
        (int(s(er["x"]) + (s(er["width"]) - right_emblem.width) / 2), int(s(er["y"]) + (s(er["height"]) - right_emblem.height) / 2)),
        right_emblem,
    )

    for line in front_spec["issuer_lines"]:
        text = branch_cfg["region_line"] if line.get("is_branch_line") else line["text"]
        draw.text(
            (cw // 2, s(line["y"])),
            text,
            fill="white",
            font=_load_font(s(line["size"]), line.get("bold", True)),
            anchor="mt",
        )

    ph = front_spec["photo"]
    photo = _safe_asset(record["photo_path"], media_dir)
    if photo:
        fitted = ImageOps.fit(
            photo.convert("RGB"),
            (s(ph["width"]), s(ph["height"])),
            method=Image.Resampling.LANCZOS,
        )
        mask = Image.new("L", (s(ph["width"]), s(ph["height"])), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, s(ph["width"]) - 1, s(ph["height"]) - 1),
            radius=s(ph["radius"]),
            fill=255,
        )
        image.paste(fitted, (s(ph["x"]), s(ph["y"])), mask)
    draw.rounded_rectangle(
        (s(ph["x"] - 2), s(ph["y"] - 2), s(ph["x"] + ph["width"] + 1), s(ph["y"] + ph["height"] + 1)),
        radius=s(ph["radius"] + 2),
        outline=primary,
        width=max(1, s(ph["stroke_width"])),
    )

    ecpf = f"ECPF No. : {record['ecpf_no']}" if record["ecpf_no"] else "ECPF No. : —"
    max_tw = front_spec["max_text_width"]
    desig_lines = _split_designation_lines(record["designation"].upper())
    _center(draw, record["name"], front_spec["name_y"], max_tw, front_spec["name_size"], primary, scale=scale)
    if len(desig_lines) > 1:
        for idx, line in enumerate(desig_lines):
            _center(
                draw,
                line,
                front_spec["designation_wrap_y"] + idx * front_spec["designation_wrap_gap"],
                max_tw,
                front_spec["designation_wrap_size"],
                primary,
                scale=scale,
            )
        _center(draw, ecpf, front_spec["ecpf_wrap_y"], max_tw, front_spec["ecpf_size"], primary, scale=scale)
    else:
        _center(draw, desig_lines[0], front_spec["designation_y"], max_tw, front_spec["designation_size"], primary, scale=scale)
        _center(draw, ecpf, front_spec["ecpf_y"], max_tw, front_spec["ecpf_size"], primary, scale=scale)

    sig_path = _resolve_authority_signature(branch_key, custom_assets_dir)
    if sig_path:
        with Image.open(sig_path) as source:
            sig = clean_signature(source)
        sg = front_spec["authority_signature"]
        sig.thumbnail((s(sg["width"]), s(sg["height"])), Image.Resampling.LANCZOS)
        image.paste(sig, (s(sg["x"] + sg["width"]) - sig.width, s(sg["y"] + sg["height"]) - sig.height), sig)

    bar = front_spec["authority_bar"]
    draw.rectangle((0, s(bar["y"]), cw - 1, s(bar["y"] + bar["height"])), fill=primary)
    draw.text(
        (s(bar["right_x"]), s(bar["y"] + bar["height"] / 2)),
        bar["label"],
        fill="white",
        font=_load_font(s(bar["size"]), True),
        anchor="rm",
    )

    auth_lines = branch_cfg["authority"]
    if len(auth_lines) == 1:
        single = front_spec["authority_single"]
        draw.text(
            (s(single["center_x"]), s(single["y"])),
            auth_lines[0],
            fill=primary,
            font=_load_font(s(single["size"]), True),
            anchor="mt",
        )
    else:
        multi = front_spec["authority_multi"]
        for idx, line in enumerate(auth_lines):
            draw.text(
                (s(multi["center_x"]), s(multi["start_y"] + idx * multi["line_gap"])),
                line,
                fill=primary,
                font=_load_font(s(multi["size"]), True),
                anchor="mt",
            )
    return _apply_safe_margin_raster(image)


def render_back(
    record: dict[str, str],
    media_dir: Path,
    card_color: str = "blue",
    dpi: int = DPI,
) -> Image.Image:
    safe_dpi = _normalize_dpi(dpi)
    scale = safe_dpi / float(DPI)
    s = lambda v: round(v * scale)

    record = coerce_record(record)
    resolved_color = resolve_color(record["designation"], card_color)
    back_spec = CARD_SPEC["back"]
    image, draw, primary, cw, ch = _base_canvas(resolved_color, back_spec["header_height"], scale=scale)

    label_x = s(back_spec["label_x"])
    colon_x = s(back_spec["colon_x"])
    value_x = s(back_spec["value_x"])
    max_vw = back_spec["value_max_width"]
    font_size = back_spec["font_size"]
    body_font = _load_font(s(font_size), False)

    for row in back_spec["rows"]:
        draw.text((label_x, s(row["y"])), row["label"], fill="#333233", font=body_font)
        draw.text((colon_x, s(row["y"])), ":", fill="#414041", font=body_font)

    parts: list[str] = []
    if record["address_line1"]:
        parts.append(record["address_line1"].rstrip(",.") + ",")
    if record["address_line2"]:
        parts.append(record["address_line2"].rstrip(",.") + ",")
    if record["address_taluk"]:
        parts.append(_with_tag(record["address_taluk"].rstrip(",."), "tk") + ",")
    if record["address_district"]:
        parts.append(_with_tag(record["address_district"].rstrip(",."), "dt") + ",")
    addr_lines = [line for part in parts for line in _wrap(draw, part, max_vw * scale, body_font)]
    if record["address_pincode"]:
        addr_lines.append(f"Pincode - {record['address_pincode']}.")
    addr_lines = addr_lines[: back_spec["address_max_lines"]]
    pitch = (
        back_spec["address_line_pitch_compact"]
        if len(addr_lines) > 6
        else back_spec["address_line_pitch"]
    )
    if addr_lines:
        for idx, line in enumerate(addr_lines):
            _fit_left(draw, line, (value_x, s(152 + idx * pitch)), max_vw, font_size, primary, scale=scale)
    else:
        _fit_left(draw, "—", (value_x, s(152)), max_vw, font_size, primary, scale=scale)

    # Stacked dual contact numbers (one per line, no comma)
    contacts = [c for c in (record["contact_no1"].strip(), record["contact_no2"].strip()) if c]
    if contacts:
        for idx, num in enumerate(contacts[:2]):
            _fit_left(draw, num, (value_x, s(408 + idx * 34)), max_vw, font_size, primary, scale=scale)
    else:
        _fit_left(draw, "—", (value_x, s(408)), max_vw, font_size, primary, scale=scale)

    _fit_left(draw, _fmt_blood(record["blood_group"]) if record["blood_group"] else "—", (value_x, s(504)), max_vw, font_size, primary, scale=scale)
    _fit_left(draw, record["dob"] or "—", (value_x, s(574)), max_vw, font_size, primary, scale=scale)
    _fit_left(draw, _fmt_aadhaar(record["aadhaar_no"]) if record["aadhaar_no"] else "—", (value_x, s(644)), max_vw, font_size, primary, scale=scale)

    holder_sig = _safe_asset(record["signature_path"], media_dir)
    if holder_sig:
        cleaned = clean_signature(holder_sig)
        hs = back_spec["holder_signature"]
        cleaned.thumbnail((s(hs["width"]), s(hs["height"])), Image.Resampling.LANCZOS)
        image.paste(cleaned, (s(hs["x"] + hs["width"]) - cleaned.width, s(hs["y"] + hs["height"]) - cleaned.height), cleaned)

    hsl = back_spec["holder_signature_label"]
    draw.text((s(hsl["x"]), s(hsl["y"])), hsl["text"], fill=primary, font=_load_font(s(hsl["size"]), True), anchor="rt")

    fb = back_spec["footer_bar"]
    draw.rectangle((0, s(fb["y"]), cw - 1, ch - 1), fill=primary)
    for fl in back_spec["footer_lines"]:
        draw.text((cw // 2, s(fl["y"])), fl["text"], fill="white", font=_load_font(s(fl["size"]), True), anchor="mt")

    return _apply_safe_margin_raster(image)


def render_sheet(
    front: Image.Image,
    back: Image.Image,
    record: dict[str, str],
    branch: str = "north",
    dpi: int = DPI,
) -> Image.Image:
    """Side-by-side duplex verification/print sheet (57 × 87 mm @ 300 or 600 DPI)."""
    safe_dpi = _normalize_dpi(dpi)
    scale = safe_dpi / float(DPI)
    s = lambda v: round(v * scale)

    fw, fh = front.size
    pad_x, header_h, gap, footer_h = s(72), s(96), s(64), s(68)
    sheet_w = pad_x * 2 + fw * 2 + gap
    sheet_h = header_h + fh + footer_h
    sheet = Image.new("RGB", (sheet_w, sheet_h), "#f8faf9")
    draw = ImageDraw.Draw(sheet)

    title_font = _load_font(s(28), True)
    sub_font = _load_font(s(20), False)
    lbl_font = _load_font(s(18), True)

    branch_label = BRANCHES.get(branch, BRANCHES["north"])["label"]
    draw.text((pad_x, s(26)), f"{record.get('name', 'EMPLOYEE').upper()}   ·   ECPF {record.get('ecpf_no', '—')}", fill="#14201a", font=title_font)
    draw.text((pad_x, s(60)), f"TNCSC {branch_label}  |  {record.get('designation', '').upper()}", fill="#506259", font=sub_font)

    front_x = pad_x
    back_x = pad_x + fw + gap
    sheet.paste(front, (front_x, header_h))
    sheet.paste(back, (back_x, header_h))

    outline_w = max(1, s(1))
    draw.rectangle((front_x - outline_w, header_h - outline_w, front_x + fw, header_h + fh), outline="#9aa8a0", width=outline_w)
    draw.rectangle((back_x - outline_w, header_h - outline_w, back_x + fw, header_h + fh), outline="#9aa8a0", width=outline_w)

    draw.text((front_x + fw // 2, header_h + fh + s(22)), "FRONT  (57 × 87 mm)", fill="#506259", font=lbl_font, anchor="mt")
    draw.text((back_x + fw // 2, header_h + fh + s(22)), "BACK  (57 × 87 mm)", fill="#506259", font=lbl_font, anchor="mt")
    return sheet


def _front_inner_svg(
    record: dict[str, str],
    media_dir: Path,
    primary: str,
    branch_key: str,
    custom_assets_dir: Path | None,
) -> str:
    esc = html.escape
    font = "Arial, sans-serif"
    branch_cfg = BRANCHES[branch_key]
    f = CARD_SPEC["front"]
    fallback_logo = ASSETS_DIR / "logo.png"
    if not fallback_logo.is_file():
        fallback_logo = ASSETS_DIR / "tncsc_logo.png"

    el = f["emblem_left"]
    er = f["emblem_right"]
    lcx, lcy = el["x"] + el["width"] / 2, el["y"] + el["height"] / 2
    lr = float(el.get("badge_radius") or max(el["width"], el["height"]) * 0.54)
    left_uri = _path_to_data_uri(_emblem_path(el["asset"], fallback_logo))
    right_uri = _path_to_data_uri(_emblem_path(er["asset"], fallback_logo))

    ph = f["photo"]
    photo = _safe_asset(record["photo_path"], media_dir)
    photo_uri = _image_to_data_uri(photo.convert("RGB")) if photo else ""

    sig_uri = _path_to_data_uri(_resolve_authority_signature(branch_key, custom_assets_dir), clean_sig=True)

    issuer_parts = []
    for line in f["issuer_lines"]:
        text = branch_cfg["region_line"] if line.get("is_branch_line") else line["text"]
        issuer_parts.append(
            f'<text x="{WIDTH / 2}" y="{line["y"]}" text-anchor="middle" dominant-baseline="hanging" '
            f'fill="#ffffff" font-family="{font}" font-size="{line["size"]}" font-weight="700">{esc(text)}</text>'
        )

    desig_lines = _split_designation_lines(record["designation"].upper())
    ecpf = f"ECPF No. : {record['ecpf_no']}" if record["ecpf_no"] else "ECPF No. : —"
    if len(desig_lines) > 1:
        desig_svg = "".join(
            f'<text x="{WIDTH / 2}" y="{f["designation_wrap_y"] + i * f["designation_wrap_gap"]}" '
            f'text-anchor="middle" dominant-baseline="hanging" fill="{primary}" '
            f'font-family="{font}" font-size="{f["designation_wrap_size"]}" font-weight="700">{esc(ln)}</text>'
            for i, ln in enumerate(desig_lines)
        )
        ecpf_y = f["ecpf_wrap_y"]
    else:
        desig_svg = (
            f'<text x="{WIDTH / 2}" y="{f["designation_y"]}" text-anchor="middle" dominant-baseline="hanging" '
            f'fill="{primary}" font-family="{font}" font-size="{f["designation_size"]}" font-weight="700">{esc(desig_lines[0])}</text>'
        )
        ecpf_y = f["ecpf_y"]

    bar = f["authority_bar"]
    auth_lines = branch_cfg["authority"]
    if len(auth_lines) == 1:
        s_cfg = f["authority_single"]
        auth_svg = (
            f'<text x="{s_cfg["center_x"]}" y="{s_cfg["y"]}" text-anchor="middle" dominant-baseline="hanging" '
            f'fill="{primary}" font-family="{font}" font-size="{s_cfg["size"]}" font-weight="700">{esc(auth_lines[0])}</text>'
        )
    else:
        m_cfg = f["authority_multi"]
        auth_svg = "".join(
            f'<text x="{m_cfg["center_x"]}" y="{m_cfg["start_y"] + i * m_cfg["line_gap"]}" '
            f'text-anchor="middle" dominant-baseline="hanging" fill="{primary}" '
            f'font-family="{font}" font-size="{m_cfg["size"]}" font-weight="700">{esc(ln)}</text>'
            for i, ln in enumerate(auth_lines)
        )

    sg = f["authority_signature"]
    inner = (
        f'<defs><clipPath id="tncsc-front-photo-clip">'
        f'<rect x="{ph["x"]}" y="{ph["y"]}" width="{ph["width"]}" height="{ph["height"]}" rx="{ph["radius"]}"/>'
        f'</clipPath></defs>'
        f'<rect x="0" y="0" width="{WIDTH}" height="{f["header_height"]}" fill="{primary}"/>'
        f'<circle cx="{lcx}" cy="{lcy}" r="{lr:.1f}" fill="#ffffff"/>'
        f'<rect x="{er["x"] - 6}" y="{er["y"] - 6}" width="{er["width"] + 12}" height="{er["height"] + 12}" rx="10" fill="#ffffff"/>'
        + _svg_image(left_uri, el["x"] + 3, el["y"] + 4, el["width"] - 6, el["height"] - 8, 'preserveAspectRatio="xMidYMid meet"')
        + _svg_image(right_uri, er["x"] + 2, er["y"] + 2, er["width"] - 4, er["height"] - 4, 'preserveAspectRatio="xMidYMid meet"')
        + "".join(issuer_parts)
        + _svg_image(
            photo_uri,
            ph["x"],
            ph["y"],
            ph["width"],
            ph["height"],
            'preserveAspectRatio="xMidYMid slice" clip-path="url(#tncsc-front-photo-clip)"',
        )
        + f'<rect x="{ph["x"] - 2}" y="{ph["y"] - 2}" width="{ph["width"] + 4}" height="{ph["height"] + 4}" rx="{ph["radius"] + 2}" fill="none" stroke="{primary}" stroke-width="{ph["stroke_width"]}"/>'
        + f'<text x="{WIDTH / 2}" y="{f["name_y"]}" text-anchor="middle" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{f["name_size"]}" font-weight="700">{esc(record["name"] or "EMPLOYEE NAME")}</text>'
        + desig_svg
        + f'<text x="{WIDTH / 2}" y="{ecpf_y}" text-anchor="middle" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{f["ecpf_size"]}" font-weight="700">{esc(ecpf)}</text>'
        + _svg_image(sig_uri, sg["x"], sg["y"], sg["width"], sg["height"], 'preserveAspectRatio="xMaxYMax meet"')
        + f'<rect x="0" y="{bar["y"]}" width="{WIDTH}" height="{bar["height"]}" fill="{primary}"/>'
        + f'<text x="{bar["right_x"]}" y="{bar["y"] + bar["height"] / 2}" text-anchor="end" dominant-baseline="middle" fill="#ffffff" font-family="{font}" font-size="{bar["size"]}" font-weight="700">{esc(bar["label"])}</text>'
        + auth_svg
    )
    return _wrap_safe_margin_svg(inner, primary, [(0, f["header_height"]), (bar["y"], bar["height"])])


def _back_inner_svg(record: dict[str, str], media_dir: Path, primary: str) -> str:
    esc = html.escape
    font = "Arial, sans-serif"
    b = CARD_SPEC["back"]
    fs = b["font_size"]
    addr_lines = _build_address_lines(record)
    pitch = b["address_line_pitch_compact"] if len(addr_lines) > 6 else b["address_line_pitch"]
    contacts = [c for c in (record["contact_no1"].strip(), record["contact_no2"].strip()) if c][:2]

    rows_svg = []
    for row in b["rows"]:
        rows_svg.append(
            f'<text x="{b["label_x"]}" y="{row["y"]}" dominant-baseline="hanging" fill="#333233" font-family="{font}" font-size="{fs}">{esc(row["label"])}</text>'
            f'<text x="{b["colon_x"]}" y="{row["y"]}" dominant-baseline="hanging" fill="#414041" font-family="{font}" font-size="{fs}">:</text>'
        )

    if addr_lines:
        for i, ln in enumerate(addr_lines):
            rows_svg.append(
                f'<text x="{b["value_x"]}" y="{152 + i * pitch}" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">{esc(ln)}</text>'
            )
    else:
        rows_svg.append(f'<text x="{b["value_x"]}" y="152" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">—</text>')

    if contacts:
        for i, num in enumerate(contacts):
            rows_svg.append(
                f'<text x="{b["value_x"]}" y="{408 + i * 34}" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">{esc(num)}</text>'
            )
    else:
        rows_svg.append(f'<text x="{b["value_x"]}" y="408" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">—</text>')

    blood = _fmt_blood(record["blood_group"]) if record["blood_group"] else "—"
    dob = record["dob"] or "—"
    aadhaar = _fmt_aadhaar(record["aadhaar_no"]) if record["aadhaar_no"] else "—"
    rows_svg.append(f'<text x="{b["value_x"]}" y="504" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">{esc(blood)}</text>')
    rows_svg.append(f'<text x="{b["value_x"]}" y="574" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">{esc(dob)}</text>')
    rows_svg.append(f'<text x="{b["value_x"]}" y="644" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{fs}">{esc(aadhaar)}</text>')

    holder_sig = _safe_asset(record["signature_path"], media_dir)
    sig_uri = _image_to_data_uri(clean_signature(holder_sig)) if holder_sig else ""
    hs = b["holder_signature"]
    hsl = b["holder_signature_label"]
    fb = b["footer_bar"]

    inner = (
        f'<rect x="0" y="0" width="{WIDTH}" height="{b["header_height"]}" fill="{primary}"/>'
        + "".join(rows_svg)
        + _svg_image(sig_uri, hs["x"], hs["y"], hs["width"], hs["height"], 'preserveAspectRatio="xMaxYMax meet"')
        + f'<text x="{hsl["x"]}" y="{hsl["y"]}" text-anchor="end" dominant-baseline="hanging" fill="{primary}" font-family="{font}" font-size="{hsl["size"]}" font-weight="700">{esc(hsl["text"])}</text>'
        + f'<rect x="0" y="{fb["y"]}" width="{WIDTH}" height="{fb["height"]}" fill="{primary}"/>'
        + "".join(
            f'<text x="{WIDTH / 2}" y="{fl["y"]}" text-anchor="middle" dominant-baseline="hanging" fill="#ffffff" font-family="{font}" font-size="{fl["size"]}" font-weight="700">{esc(fl["text"])}</text>'
            for fl in b["footer_lines"]
        )
    )
    return _wrap_safe_margin_svg(inner, primary, [(0, b["header_height"]), (fb["y"], fb["height"])])


def build_svg(
    side: str,
    record: dict[str, str],
    media_dir: Path,
    card_color: str = "blue",
    branch: str = "north",
    custom_assets_dir: Path | None = None,
) -> bytes:
    """Build standalone 57 × 87 mm (or side-by-side duplex sheet) CorelDRAW-ready SVG."""
    record = coerce_record(record)
    branch_key = branch if branch in BRANCHES else "north"
    resolved_color = resolve_color(record["designation"], card_color)
    primary = COLORS.get(resolved_color, COLORS["blue"])

    if side == "front":
        body = _front_inner_svg(record, media_dir, primary, branch_key, custom_assets_dir)
        return _svg_root(MM_WIDTH, MM_HEIGHT, WIDTH, HEIGHT, body).encode("utf-8")

    if side == "back":
        body = _back_inner_svg(record, media_dir, primary)
        return _svg_root(MM_WIDTH, MM_HEIGHT, WIDTH, HEIGHT, body).encode("utf-8")

    # Side-by-side duplex sheet (exact mm dimensions preserved)
    gap = 64
    pad_x, header_h, footer_h = 72, 96, 68
    sheet_w = pad_x * 2 + WIDTH * 2 + gap
    sheet_h = header_h + HEIGHT + footer_h
    mm_per_px = MM_WIDTH / float(WIDTH)
    sheet_w_mm = sheet_w * mm_per_px
    sheet_h_mm = sheet_h * mm_per_px
    front_inner = _front_inner_svg(record, media_dir, primary, branch_key, custom_assets_dir)
    back_inner = _back_inner_svg(record, media_dir, primary)
    branch_label = BRANCHES[branch_key]["label"]
    esc = html.escape
    svg = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
        f'width="{sheet_w_mm:.2f}mm" height="{sheet_h_mm:.2f}mm" viewBox="0 0 {sheet_w} {sheet_h}">'
        f'<rect width="{sheet_w}" height="{sheet_h}" fill="#f8faf9"/>'
        f'<text x="{pad_x}" y="26" dominant-baseline="hanging" fill="#14201a" font-family="Arial, sans-serif" font-size="28" font-weight="700">{esc((record["name"] or "EMPLOYEE").upper())}   ·   ECPF {esc(record["ecpf_no"] or "—")}</text>'
        f'<text x="{pad_x}" y="60" dominant-baseline="hanging" fill="#506259" font-family="Arial, sans-serif" font-size="20">TNCSC {esc(branch_label)}  |  {esc(record["designation"].upper())}</text>'
        f'<g transform="translate({pad_x},{header_h})">{front_inner}</g>'
        f'<g transform="translate({pad_x + WIDTH + gap},{header_h})">{back_inner}</g>'
        f'<rect x="{pad_x - 1}" y="{header_h - 1}" width="{WIDTH + 2}" height="{HEIGHT + 2}" fill="none" stroke="#9aa8a0" stroke-width="1"/>'
        f'<rect x="{pad_x + WIDTH + gap - 1}" y="{header_h - 1}" width="{WIDTH + 2}" height="{HEIGHT + 2}" fill="none" stroke="#9aa8a0" stroke-width="1"/>'
        f'<text x="{pad_x + WIDTH / 2}" y="{header_h + HEIGHT + 22}" text-anchor="middle" dominant-baseline="hanging" fill="#506259" font-family="Arial, sans-serif" font-size="18" font-weight="700">FRONT  (57 × 87 mm)</text>'
        f'<text x="{pad_x + WIDTH + gap + WIDTH / 2}" y="{header_h + HEIGHT + 22}" text-anchor="middle" dominant-baseline="hanging" fill="#506259" font-family="Arial, sans-serif" font-size="18" font-weight="700">BACK  (57 × 87 mm)</text>'
        f'</svg>'
    )
    return svg.encode("utf-8")


def png_bytes(image: Image.Image, dpi: int = DPI) -> bytes:
    safe_dpi = _normalize_dpi(dpi)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(safe_dpi, safe_dpi))
    return buffer.getvalue()


def jpeg_bytes(image: Image.Image, quality: int = 95, dpi: int = DPI) -> bytes:
    safe_dpi = _normalize_dpi(dpi)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, subsampling=0, dpi=(safe_dpi, safe_dpi))
    return buffer.getvalue()
