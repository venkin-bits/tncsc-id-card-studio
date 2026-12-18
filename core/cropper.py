"""Offline scan preparation and media crops using only Pillow and NumPy."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter, ImageOps

DEFAULT_PHOTO = (0.004, 0.013, 0.16, 0.15)
DEFAULT_SIGNATURE = (0.53, 0.86, 0.31, 0.07)
MAX_PIXELS = 35_000_000


def load_scan(data: bytes, filename: str) -> Image.Image:
    if not data or len(data) > 25 * 1024 * 1024:
        raise ValueError("Import a nonempty scan smaller than 25 MB")
    if filename.lower().endswith(".pdf") or data.startswith(b"%PDF-"):
        try:
            with pdfium.PdfDocument(data) as document:
                if len(document) != 1:
                    raise ValueError("Import a single-page PDF")
                page = document[0]
                try:
                    width, height = page.get_size()
                    scale = 300 / 72
                    if width * height * scale * scale > MAX_PIXELS:
                        raise ValueError("PDF page exceeds the 35 MP rendering limit")
                    bitmap = page.render(scale=scale)
                    try:
                        image = bitmap.to_pil().convert("RGB").copy()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Cannot read this PDF; check that it is unencrypted and undamaged") from exc
    else:
        try:
            with Image.open(io.BytesIO(data)) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise ValueError("Scan exceeds the 35 MP limit")
                image = ImageOps.exif_transpose(source).convert("RGB")
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Unsupported or damaged image") from exc
    if min(image.size) < 500 or image.width * image.height > MAX_PIXELS:
        raise ValueError("Scan resolution must be at least 500 px and at most 35 MP")
    return image


def deskew(image: Image.Image, limit: float = 7, step: float = 1.0) -> Image.Image:
    """Estimate baseline angle by maximizing horizontal projection contrast."""
    small = image.convert("L")
    small.thumbnail((700, 700), Image.Resampling.BILINEAR)
    if image.height > image.width:
        small = small.crop((int(small.width * .19), int(small.height * .1),
                            int(small.width * .97), int(small.height * .95)))
    scores = []
    angles = np.arange(-limit, limit + step / 2, step)
    for angle in angles:
        arr = np.asarray(small.rotate(float(angle), resample=Image.Resampling.BILINEAR,
                                      fillcolor=255))
        projection = (arr < 155).sum(axis=1).astype(np.float32)
        scores.append(float(np.square(np.diff(projection)).sum()))
    best = int(np.argmax(scores))
    zero = int(np.argmin(np.abs(angles)))
    if abs(angles[best]) < step or scores[best] < scores[zero] * 1.12:
        return image
    return image.rotate(float(angles[best]), resample=Image.Resampling.BICUBIC,
                        expand=False, fillcolor="white")


def normalize_scan(image: Image.Image) -> Image.Image:
    # Preserve natural photo skin tones with gentle contrast; straighten noticeably tilted scans.
    normalized = ImageOps.autocontrast(image.convert("RGB"), cutoff=.02, preserve_tone=True)
    return deskew(normalized, limit=4, step=1.0)


def crop_fraction(image: Image.Image, box) -> Image.Image:
    if len(box) != 4 or not all(np.isfinite(n) and 0 <= n <= 1 for n in box):
        raise ValueError("Crop must contain four fractions between 0 and 1")
    x, y, w, h = box
    if w <= 0 or h <= 0 or x + w > 1.001 or y + h > 1.001:
        raise ValueError("Crop must stay inside the scan")
    left, top = round(x * image.width), round(y * image.height)
    right, bottom = round((x + w) * image.width), round((y + h) * image.height)
    if right - left < 12 or bottom - top < 12:
        raise ValueError("Crop is too small")
    return image.crop((left, top, min(right, image.width), min(bottom, image.height)))


def ink_mask(image: Image.Image, prefer_blue: bool = True) -> np.ndarray:
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    r, g, b = rgb.transpose(2, 0, 1)
    blue = (b - r > 14) & (b - g > 7) & (r < 220)
    if prefer_blue and np.count_nonzero(blue) >= 20:
        return blue
    gray = r * .299 + g * .587 + b * .114
    # Anchor to bright paper (80th percentile) so dense tight crops do not drop faint strokes.
    return gray < min(175.0, float(np.percentile(gray, 80)) - 28.0)


def prepare_handwriting(image: Image.Image) -> Image.Image:
    mask = ink_mask(image)
    ys, xs = np.nonzero(mask)
    if xs.size < 8:
        return image.convert("RGB")
    bounds = (max(0, int(xs.min()) - 4), max(0, int(ys.min()) - 4),
              min(image.width, int(xs.max()) + 5), min(image.height, int(ys.max()) + 5))
    gray = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8)).crop(bounds).convert("RGB")
    return deskew(ImageOps.expand(gray, border=8, fill="white"), limit=12, step=2.0)


def detect_photo_crop(image: Image.Image) -> tuple[float, float, float, float]:
    """Locate a pasted passport photo in the upper portion of the scan."""
    small = image.copy()
    small.thumbnail((240, 340), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32)
    h, w = arr.shape[:2]
    top = arr[:int(h * 0.36)]
    sat = top.max(axis=2) - top.min(axis=2)
    gray = top.mean(axis=2)
    score_map = (sat > 12).astype(np.float32) * 1.5 + (gray < 190).astype(np.float32)
    ww, wh = max(10, round(w * 0.165)), max(10, round(h * 0.155))
    if ww >= w or wh >= top.shape[0]:
        return DEFAULT_PHOTO
    cs = np.pad(score_map, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    sums = cs[wh:, ww:] - cs[:-wh, ww:] - cs[wh:, :-ww] + cs[:-wh, :-ww]
    best_y, best_x = np.unravel_index(np.argmax(sums), sums.shape)
    if float(sums[best_y, best_x]) / (ww * wh) < 0.20:
        return DEFAULT_PHOTO
    mx, my = max(2, round(w * 0.02)), max(2, round(h * 0.02))
    rx1, ry1 = max(0, int(best_x) - mx), max(0, int(best_y) - my)
    rx2, ry2 = min(w, int(best_x) + ww + mx), min(top.shape[0], int(best_y) + wh + my)
    fg = (sat[ry1:ry2, rx1:rx2] > 10) | (gray[ry1:ry2, rx1:rx2] < 238)
    xs = np.flatnonzero(fg.mean(axis=0) > 0.28)
    ys = np.flatnonzero(fg.mean(axis=1) > 0.28)
    if xs.size >= 10 and ys.size >= 10:
        x1, x2 = rx1 + int(xs[0]), rx1 + int(xs[-1]) + 1
        y1, y2 = ry1 + int(ys[0]), ry1 + int(ys[-1]) + 1
    else:
        x1, y1, x2, y2 = int(best_x), int(best_y), int(best_x) + ww, int(best_y) + wh
    bx = max(0.0, (x1 + 1) / w)
    by = max(0.0, (y1 + 1) / h)
    bw = (x2 - x1 - 2) / w
    bh = (y2 - y1 - 2) / h
    # Keep full passport width/height if a white shirt under-cropped the sides.
    if bw < 0.14:
        cx = bx + bw / 2
        bw = 0.16
        bx = max(0.0, min(1.0 - bw, cx - bw / 2))
    if bh < 0.13:
        cy = by + bh / 2
        bh = 0.15
        by = max(0.0, min(1.0 - bh, cy - bh / 2))
    return (round(float(bx), 4), round(float(by), 4),
            round(float(min(bw, 1.0 - bx)), 4), round(float(min(bh, 1.0 - by)), 4))


def detect_signature_crop(image: Image.Image, label_box: tuple[int, int, int, int] | None = None,
                          south_layout: bool = False) -> tuple[float, float, float, float]:
    """Locate handwritten signature ink while excluding printed labels and lower stamps."""
    W, H = image.size
    if south_layout:
        rx1, ry1, rx2, ry2 = round(W * 0.50), round(H * 0.80), round(W * 0.92), round(H * 0.95)
    elif label_box is not None and label_box[0] / W > 0.50:
        lx, ly, lw, lh = label_box
        rx1 = max(round(W * 0.61), lx - round(W * 0.09))
        rx2 = min(round(W * 0.96), lx + lw + round(W * 0.10))
        ry1 = max(0, ly - round(H * 0.055))
        ry2 = min(H, ly + lh + round(H * 0.085))
    else:
        rx1, ry1, rx2, ry2 = round(W * 0.61), round(H * 0.76), round(W * 0.96), round(H * 0.94)
    sub = image.crop((rx1, ry1, rx2, ry2))
    rgb = np.asarray(sub, dtype=np.float32)
    r, g, b = rgb.transpose(2, 0, 1)
    blue = (b - r > 12) & (b - g > 6) & (r < 225)
    gray = r * 0.299 + g * 0.587 + b * 0.114
    mask = blue if np.count_nonzero(blue) >= 20 else (gray < 155.0)
    if label_box is not None:
        lx, ly, lw, lh = label_box
        px1, py1 = max(0, lx - rx1 - 3), max(0, ly - ry1 - 3)
        px2, py2 = min(sub.width, lx + lw - rx1 + 3), min(sub.height, ly + lh - ry1 + 3)
        if px2 > px1 and py2 > py1:
            mask[py1:py2, px1:px2] = False
    padded = np.pad(mask.astype(np.uint8), 1)
    counts = np.lib.stride_tricks.sliding_window_view(padded, (3, 3)).sum(axis=(-1, -2))
    mask &= counts >= 2
    ys, xs = np.nonzero(mask)
    if xs.size < 12:
        return DEFAULT_SIGNATURE
    # Split vertical clusters separated by >14px so lower rubber stamps are excluded.
    row_has = mask.any(axis=1)
    runs: list[list[int]] = []
    for idx, val in enumerate(row_has):
        if val:
            if runs and idx - runs[-1][1] <= 14:
                runs[-1][1] = idx + 1
            else:
                runs.append([idx, idx + 1])
    if len(runs) > 1:
        sig_runs = [rn for rn in runs if rn[1] - rn[0] >= 8] or runs
        if label_box is not None:
            anchor_y = (label_box[1] + label_box[3] / 2) - ry1
            best = min(sig_runs, key=lambda rn: abs((rn[0] + rn[1]) / 2 - anchor_y))
        else:
            best = max(sig_runs, key=lambda rn: int(mask[rn[0]:rn[1]].sum()))
        sub_mask = np.zeros_like(mask)
        sub_mask[best[0]:best[1]] = mask[best[0]:best[1]]
        ys, xs = np.nonzero(sub_mask)
    x1 = max(0.0, (rx1 + max(0, int(xs.min()) - 6)) / W)
    y1 = max(0.0, (ry1 + max(0, int(ys.min()) - 5)) / H)
    x2 = min(1.0, (rx1 + min(sub.width, int(xs.max()) + 6)) / W)
    y2 = min(1.0, (ry1 + min(sub.height, int(ys.max()) + 5)) / H)
    return (round(float(x1), 4), round(float(y1), 4),
            round(float(max(0.06, x2 - x1)), 4), round(float(max(0.03, y2 - y1)), 4))


def save_photo(image: Image.Image, box, target: Path) -> None:
    photo = ImageOps.fit(crop_fraction(image, box), (600, 750), method=Image.Resampling.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    photo.save(target, format="PNG", dpi=(300, 300))


def save_signature(image: Image.Image, box, target: Path) -> None:
    crop = crop_fraction(image, box).convert("RGB")
    _save_signature_image(crop, target)


def _save_signature_image(image: Image.Image, target: Path) -> None:
    if image.mode in ("RGBA", "LA") and image.getchannel("A").getextrema()[0] < 250:
        rgba = image.convert("RGBA")
        bounds = rgba.getbbox()
        if not bounds:
            raise ValueError("Signature image is empty")
        target.parent.mkdir(parents=True, exist_ok=True)
        rgba.crop(bounds).save(target, format="PNG", dpi=(300, 300))
        return
    rgb_img = image.convert("RGB")
    rgb = np.asarray(rgb_img)
    mask = ink_mask(rgb_img)
    # Suppress isolated scanner specks, preserving connected thin strokes.
    padded = np.pad(mask.astype(np.uint8), 1)
    counts = np.lib.stride_tricks.sliding_window_view(padded, (3, 3)).sum(axis=(-1, -2))
    mask &= counts >= 2
    result = Image.fromarray(np.dstack((rgb, mask.astype(np.uint8) * 255)))
    bounds = result.getbbox()
    if not bounds:
        raise ValueError("No signature ink in the selected image")
    target.parent.mkdir(parents=True, exist_ok=True)
    result.crop(bounds).save(target, format="PNG", dpi=(300, 300))


def save_uploaded_media(data: bytes, kind: str, target: Path) -> None:
    if not data or len(data) > 12 * 1024 * 1024:
        raise ValueError("Choose an image smaller than 12 MB")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("Image exceeds the 35 MP limit")
            image = ImageOps.exif_transpose(source)
            if kind == "photo":
                photo = ImageOps.fit(image.convert("RGB"), (600, 750), method=Image.Resampling.LANCZOS)
                target.parent.mkdir(parents=True, exist_ok=True)
                photo.save(target, format="PNG", dpi=(300, 300))
            elif kind == "signature":
                _save_signature_image(image.copy(), target)
            else:
                raise ValueError("Unknown media kind")
    except ValueError:
        raise
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Unsupported or damaged image") from exc
