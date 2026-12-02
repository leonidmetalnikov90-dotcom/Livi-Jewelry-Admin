from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:  # pragma: no cover
    HEIF_SUPPORTED = False

FINGERPRINT_SIZE = (32, 32)
DUPLICATE_DIFF_THRESHOLD = 12.0


def open_image_bytes(raw_bytes: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(raw_bytes))
    im.load()
    im = ImageOps.exif_transpose(im)
    return im


def get_image_fingerprint_from_pil(im: Image.Image) -> list[int]:
    gray = ImageOps.exif_transpose(im).convert("L").resize(
        FINGERPRINT_SIZE, Image.Resampling.LANCZOS
    )
    getter = getattr(gray, "get_flattened_data", gray.getdata)
    return [int(v) for v in getter()]


def get_image_fingerprint_bytes(raw_bytes: bytes) -> Optional[list[int]]:
    try:
        with open_image_bytes(raw_bytes) as im:
            return get_image_fingerprint_from_pil(im)
    except Exception:
        return None


def get_image_fingerprint_file(path: Path) -> Optional[list[int]]:
    try:
        with Image.open(path) as im:
            return get_image_fingerprint_from_pil(im)
    except Exception:
        return None


def compute_diff(fp1: Optional[list[int]], fp2: Optional[list[int]]) -> float:
    if not fp1 or not fp2 or len(fp1) != len(fp2):
        return 999.0
    return sum(abs(a - b) for a, b in zip(fp1, fp2)) / len(fp1)


def _prepare_color_image(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        return im.convert("RGBA")
    return im.convert("RGB")


def save_product_webp_variants(
    raw_bytes: bytes,
    dst_path: Path,
    max_w: int = 1440,
    max_h: int = 1920,
    quality: int = 82,
) -> tuple[int, int]:
    """
    Converts uploaded image (JPG, PNG, WebP, HEIC/HEIF) to EXIF-oriented WebP
    plus mobile 400w and 750w WebP variants matching scripts/generate_mobile_images.py.
    Returns (width, height) of the main saved WebP image.
    """
    with open_image_bytes(raw_bytes) as im:
        im_color = _prepare_color_image(im)
        w, h = im_color.size
        if w > max_w or h > max_h:
            im_color.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        im_color.save(dst_path, "WEBP", quality=quality, method=6)
        main_w, main_h = im_color.size

        stem = dst_path.with_suffix("")
        for target_w, mob_q, suffix in ((400, 78, "-400w.webp"), (750, 82, "-750w.webp")):
            out_mob = Path(f"{stem}{suffix}")
            if main_w > target_w:
                new_h = max(1, int(main_h * (target_w / main_w)))
                resized = im_color.resize((target_w, new_h), Image.Resampling.LANCZOS)
                resized.save(out_mob, "WEBP", quality=mob_q, method=6)
            else:
                im_color.save(out_mob, "WEBP", quality=mob_q, method=6)

        return main_w, main_h


def render_preview_webp(raw_bytes: bytes, max_dim: int = 640, quality: int = 78) -> bytes:
    """Converts any supported image (including HEIC/HEIF) to a lightweight WebP thumbnail."""
    with open_image_bytes(raw_bytes) as im:
        im_color = _prepare_color_image(im)
        im_color.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im_color.save(buf, "WEBP", quality=quality, method=4)
        return buf.getvalue()
