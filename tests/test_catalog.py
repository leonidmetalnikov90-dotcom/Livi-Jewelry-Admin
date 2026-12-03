from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.catalog import (
    DuplicateProductError,
    add_product,
    delete_product,
    load_products,
    set_product_stock,
    update_product_images,
    update_product_price,
)


def _img_bytes(bg: tuple[int, int, int], accent: tuple[int, int, int]) -> bytes:
    im = Image.new("RGB", (500, 650), bg)
    draw = ImageDraw.Draw(im)
    draw.ellipse((120, 150, 380, 480), fill=accent)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "site-repo"
    (repo / "assets").mkdir(parents=True)
    (repo / "product").mkdir(parents=True)
    (repo / "kz" / "product").mkdir(parents=True)
    (repo / "uz" / "product").mkdir(parents=True)
    (repo / "products.json").write_text("[]", encoding="utf-8")
    return repo


def test_add_multi_photo_and_duplicate_protection(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    img_a = _img_bytes((240, 230, 220), (140, 90, 40))
    img_a_2 = _img_bytes((230, 220, 210), (120, 70, 30))
    img_b = _img_bytes((20, 30, 45), (220, 220, 240))

    created = add_product(
        repo,
        image_files=[img_a, img_a_2],
        title="Колье из агата",
        category="Necklaces",
        price=35000,
    )
    assert created["id"] == "prod_01"
    assert created["sku"] == "LIVI-01"
    assert created["inStock"] is True
    assert len(created["images"]) == 2
    assert len(created["description"]) >= 180
    assert (repo / created["image"]).exists()
    assert (repo / created["image"].replace(".webp", "-400w.webp")).exists()
    assert (repo / created["image"].replace(".webp", "-750w.webp")).exists()

    # Duplicate photo blocked unless force=True
    with pytest.raises(DuplicateProductError) as exc_photo:
        add_product(
            repo,
            image_files=[img_a],
            title="Другое название",
            category="Necklaces",
            price=40000,
        )
    assert exc_photo.value.reason == "photo"

    # Duplicate title + price blocked unless force=True
    with pytest.raises(DuplicateProductError) as exc_tp:
        add_product(
            repo,
            image_files=[img_b],
            title="Колье из агата",
            category="Necklaces",
            price=35000,
        )
    assert exc_tp.value.reason == "title_price"

    # Force bypasses duplicate detection
    forced = add_product(
        repo,
        image_files=[img_a],
        title="Колье из агата",
        category="Necklaces",
        price=35000,
        force=True,
    )
    assert forced["id"] == "prod_02"


def test_stock_price_and_delete_cleanup(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    img_set = _img_bytes((250, 245, 235), (50, 110, 90))
    p = add_product(
        repo,
        image_files=[img_set],
        title="Колье из малахита и серьги",
        category="Sets",
        price=40000,
        elements=[("Колье из малахита", 28000), ("Серьги", 12000)],
        preorder=True,
    )
    assert "(под заказ)" in p["title"]
    assert len(p["bundle_options"]) == 3

    # Mark sold & restore
    sold = set_product_stock(repo, p["id"], False)
    assert sold["inStock"] is False
    assert sold["archived"] is True
    assert sold["archived_at"]

    restored = set_product_stock(repo, p["id"], True)
    assert restored["inStock"] is True
    assert "archived" not in restored

    # Update price scales bundle_options cleanly
    updated = update_product_price(repo, p["id"], 50000)
    assert updated["price"] == 50000
    full_opt = [o for o in updated["bundle_options"] if o["is_full"]][0]
    non_full_sum = sum(o["price"] for o in updated["bundle_options"] if not o["is_full"])
    assert full_opt["price"] == 50000
    assert non_full_sum == 50000

    # Create fake HTML pages & drive_id to verify cleanup on delete
    products = load_products(repo)
    products[0]["drive_id"] = "drive_abc_123"
    (repo / "products.json").write_text(json.dumps(products), encoding="utf-8")
    for rel in (f"product/{p['id']}.html", f"kz/product/{p['id']}.html", f"uz/product/{p['id']}.html"):
        (repo / rel).write_text("<html></html>", encoding="utf-8")

    img_rel = p["image"]
    delete_product(repo, p["id"])
    assert load_products(repo) == []
    assert not (repo / img_rel).exists()
    assert not (repo / img_rel.replace(".webp", "-400w.webp")).exists()
    assert not (repo / f"product/{p['id']}.html").exists()
    assert not (repo / f"kz/product/{p['id']}.html").exists()
    assert not (repo / f"uz/product/{p['id']}.html").exists()

    excl = json.loads((repo / "excluded_products.json").read_text(encoding="utf-8"))
    assert "drive_abc_123" in excl["drive_ids"]


def test_update_product_images_add_reorder_and_remove(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    img_1 = _img_bytes((240, 230, 220), (140, 90, 40))
    img_2 = _img_bytes((220, 230, 240), (40, 90, 140))
    img_3 = _img_bytes((210, 240, 210), (40, 140, 90))

    p = add_product(
        repo,
        image_files=[img_1],
        title="Браслет из жемчуга",
        category="Bracelets",
        price=25000,
    )
    first_rel = p["image"]
    assert "images" not in p

    # Add two new photos and promote new:1 to primary
    updated = update_product_images(
        repo,
        p["id"],
        layout=["new:1", f"existing:{first_rel}", "new:0"],
        new_image_files=[img_2, img_3],
    )
    assert len(updated["images"]) == 3
    assert updated["image"] == updated["images"][0]
    assert updated["images"][1] == first_rel
    for rel in updated["images"]:
        assert (repo / rel).exists()
        assert (repo / rel.replace(".webp", "-400w.webp")).exists()
        assert (repo / rel.replace(".webp", "-750w.webp")).exists()

    # Remove the original first_rel and keep only the newest primary photo
    newest_primary = updated["image"]
    kept_one = update_product_images(
        repo,
        p["id"],
        layout=[f"existing:{newest_primary}"],
        new_image_files=[],
    )
    assert kept_one["image"] == newest_primary
    assert "images" not in kept_one
    assert not (repo / first_rel).exists()
    assert not (repo / first_rel.replace(".webp", "-400w.webp")).exists()

    # Cannot delete the last remaining photo
    with pytest.raises(ValueError):
        update_product_images(repo, p["id"], layout=["existing:assets/nonexistent.webp"], new_image_files=[])
