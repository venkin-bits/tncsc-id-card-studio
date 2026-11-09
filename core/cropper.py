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


def deskew(image: Image.Image, limit: float = 7, step: float = .5) -> Image.Image:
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
    # Keep page coordinates stable; OCR crops are deskewed individually.
    return ImageOps.autocontrast(image.convert("RGB"), cutoff=.15, preserve_tone=True)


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
    return gray < min(155, float(np.percentile(gray, 15)) - 20)


def prepare_handwriting(image: Image.Image) -> Image.Image:
    mask = ink_mask(image)
    ys, xs = np.nonzero(mask)
    if xs.size < 8:
        return image.convert("RGB")
    bounds = (max(0, int(xs.min()) - 4), max(0, int(ys.min()) - 4),
              min(image.width, int(xs.max()) + 5), min(image.height, int(ys.max()) + 5))
    gray = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8)).crop(bounds).convert("RGB")
    return deskew(ImageOps.expand(gray, border=8, fill="white"), limit=12, step=1)


def save_photo(image: Image.Image, box, target: Path) -> None:
    photo = ImageOps.fit(crop_fraction(image, box), (600, 750), method=Image.Resampling.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    photo.save(target, format="PNG", dpi=(300, 300))


def save_signature(image: Image.Image, box, target: Path) -> None:
    crop = crop_fraction(image, box).convert("RGB")
    rgb = np.asarray(crop)
    mask = ink_mask(crop)
    # Suppress isolated scanner specks, preserving connected thin strokes.
    padded = np.pad(mask.astype(np.uint8), 1)
    counts = np.lib.stride_tricks.sliding_window_view(padded, (3, 3)).sum(axis=(-1, -2))
    mask &= counts >= 2
    result = Image.fromarray(np.dstack((rgb, mask.astype(np.uint8) * 255)))
    bounds = result.getbbox()
    if not bounds:
        raise ValueError("No signature ink in the selected crop")
    target.parent.mkdir(parents=True, exist_ok=True)
    result.crop(bounds).save(target, format="PNG", dpi=(300, 300))
