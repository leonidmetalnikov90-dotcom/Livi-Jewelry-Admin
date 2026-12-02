from __future__ import annotations

import io
from pathlib import Path

import pillow_heif
from PIL import Image

from app.images import (
    compute_diff,
    get_image_fingerprint_bytes,
    get_image_fingerprint_file,
    render_preview_webp,
    save_product_webp_variants,
)

pillow_heif.register_heif_opener()


def _make_sample_image(width: int, height: int, color: tuple[int, int, int]) -> Image.Image:
    im = Image.new("RGB", (width, height), color)
    # Add diagonal stripe so fingerprint distinguishes orientations/patterns
    for i in range(min(width, height)):
        im.putpixel((i, i), (255 - color[0], 255 - color[1], 255 - color[2]))
    return im


def test_exif_transpose_and_webp_mobile_variants(tmp_path: Path) -> None:
    # Create landscape 1600x1200 image with EXIF Orientation=6 (Rotate 90 CW -> 1200x1600 portrait)
    im = _make_sample_image(1600, 1200, (190, 150, 110))
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    im.save(buf, format="JPEG", exif=exif.tobytes())
    raw = buf.getvalue()

    dst = tmp_path / "assets" / "test-item.webp"
    w, h = save_product_webp_variants(raw, dst)
    assert (w, h) == (1200, 1600)
    assert dst.exists()
    assert (tmp_path / "assets" / "test-item-400w.webp").exists()
    assert (tmp_path / "assets" / "test-item-750w.webp").exists()

    with Image.open(tmp_path / "assets" / "test-item-400w.webp") as m400:
        assert m400.format == "WEBP"
        assert m400.size[0] == 400
    with Image.open(tmp_path / "assets" / "test-item-750w.webp") as m750:
        assert m750.format == "WEBP"
        assert m750.size[0] == 750


def test_heic_roundtrip_and_preview(tmp_path: Path) -> None:
    im = _make_sample_image(800, 1000, (120, 180, 140))
    heif_file = pillow_heif.from_pillow(im)
    heic_buf = io.BytesIO()
    heif_file.save(heic_buf, format="HEIF")
    heic_bytes = heic_buf.getvalue()

    dst = tmp_path / "assets" / "iphone-photo.webp"
    w, h = save_product_webp_variants(heic_bytes, dst)
    assert (w, h) == (800, 1000)
    assert dst.exists()

    preview_bytes = render_preview_webp(heic_bytes)
    with Image.open(io.BytesIO(preview_bytes)) as prev:
        assert prev.format == "WEBP"
        assert max(prev.size) <= 640


def test_perceptual_fingerprint_similarity(tmp_path: Path) -> None:
    im1 = _make_sample_image(600, 800, (200, 170, 130))
    buf1 = io.BytesIO()
    im1.save(buf1, format="JPEG", quality=92)
    raw1 = buf1.getvalue()

    dst = tmp_path / "existing.webp"
    save_product_webp_variants(raw1, dst)

    fp_saved = get_image_fingerprint_file(dst)
    fp_upload = get_image_fingerprint_bytes(raw1)
    assert compute_diff(fp_saved, fp_upload) < 12.0

    # Visually different image
    im2 = Image.new("RGB", (600, 800), (20, 25, 35))
    buf2 = io.BytesIO()
    im2.save(buf2, format="JPEG")
    fp_other = get_image_fingerprint_bytes(buf2.getvalue())
    assert compute_diff(fp_saved, fp_other) >= 12.0
