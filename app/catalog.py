from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Optional

from app.images import (
    DUPLICATE_DIFF_THRESHOLD,
    compute_diff,
    get_image_fingerprint_bytes,
    get_image_fingerprint_file,
    save_product_webp_variants,
)
from app.parsing import (
    CATEGORY_LABELS_RU,
    VALID_CATEGORIES,
    detect_materials,
    format_num,
    normalize_title,
    slugify,
)

PLACEHOLDER_OPTION_NAMES = (
    "Основное украшение комплекта",
    "Дополнительный элемент сета",
)


class DuplicateProductError(Exception):
    def __init__(self, reason: str, existing_product: dict[str, Any], diff: Optional[float] = None):
        self.reason = reason
        self.existing_product = existing_product
        self.diff = diff
        super().__init__(f"Duplicate detected ({reason}): {existing_product.get('id')}")


class ProductNotFoundError(Exception):
    pass


def load_products(repo_dir: Path) -> list[dict[str, Any]]:
    products_path = repo_dir / "products.json"
    if not products_path.exists():
        return []
    return json.loads(products_path.read_text(encoding="utf-8"))


def save_products(repo_dir: Path, products: list[dict[str, Any]]) -> None:
    products_path = repo_dir / "products.json"
    products_path.write_text(
        json.dumps(products, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _generate_default_sku(pid: str) -> str:
    num_match = re.search(r"\d+", str(pid))
    num = int(num_match.group(0)) if num_match else 1
    return f"LIVI-{num:02d}"


def _generate_default_keywords(title: str, category: str, materials: list[str]) -> list[str]:
    t_clean = re.sub(r"\(под заказ\)", "", title, flags=re.IGNORECASE).strip()
    t_clean = re.sub(r"^(?:комплект|сет|гарнитур)\s*:\s*", "", t_clean, flags=re.IGNORECASE).strip()
    stones = [
        m for m in materials if not any(w in m.lower() for w in ("сплав", "позолот", "фурнитур"))
    ]
    kws = [
        f"{t_clean.lower()} купить",
        f"{t_clean.lower()} Астана",
        f"{t_clean.lower()} Алматы",
        "украшения ручной работы Казахстан",
        "авторские украшения из натуральных камней",
    ]
    if stones:
        kws.append(f"украшения из {stones[0].lower()} купить Казахстан")
    if category == "Sets":
        kws.append("ювелирный комплект с натуральными камнями купить")
        kws.append("авторский комплект украшений ручной работы Астана")
    elif category == "Bracelets":
        kws.append("браслет из натуральных камней купить Алматы")
    elif category == "Chains":
        kws.append("цепь с барочным жемчугом купить Казахстан")
    elif category == "Lariats":
        kws.append("сотуар из натуральных камней ручной работы")
    elif category == "Earrings":
        kws.append("серьги ручной работы купить Казахстан")
        kws.append("дизайнерские серьги из натуральных камней")
    elif category == "Rings":
        kws.append("кольцо с натуральными камнями купить")
        kws.append("авторское кольцо ручной работы Астана")
    else:
        kws.append("авторское колье с натуральным жемчугом Астана")
    return list(dict.fromkeys(kws))


def _generate_default_specs(title: str, category: str, materials: list[str]) -> dict[str, str]:
    mats = materials or ["Натуральный жемчуг", "Ювелирный сплав"]
    mats_str = ", ".join(mats)

    if category == "Sets":
        type_ru = "Комплект украшений ручной работы"
        length_size = "Размеры уточняйте у мастера в WhatsApp"
        clasp = "Надежные ювелирные карабины и гипоаллергенные замки"
    elif category == "Bracelets":
        type_ru = "Многорядный браслет из натуральных камней"
        length_size = "16–19 см (регулируемая застежка)"
        clasp = "Ювелирный карабин с удлинительной цепочкой"
    elif category == "Chains":
        type_ru = "Фактурная цепь с авторской подвеской"
        length_size = "42–48 см (регулируемая удлинительная цепочка)"
        clasp = "Ювелирный замок-тогл или карабин"
    elif category == "Lariats":
        type_ru = "Украшение-сотуар ручной работы"
        length_size = "80–90 см (трансформер, можно носить в 1 или 2 оборота)"
        clasp = "Разъемный замок-карабин трансформер"
    elif category == "Earrings":
        if "пусет" in title.lower():
            type_ru = "Серьги-пусеты ручной работы"
            length_size = "Миниатюрный размер (аккуратная посадка на мочке уха)"
            clasp = "Гипоаллергенные пусеты-заглушки (надежная фиксация)"
        else:
            type_ru = "Дизайнерские серьги ручной работы"
            length_size = "Комфортная длина 2.5–4.5 см (легкая удобная посадка на мочке уха)"
            clasp = "Гипоаллергенный ювелирный замок / швензы со стойким покрытием"
    elif category == "Rings":
        type_ru = "Дизайнерское кольцо ручной работы"
        length_size = "Универсальный регулируемый размер (16–19) / комфортная посадка"
        clasp = "Анатомическая открытая или замкнутая шинка"
    else:
        type_ru = "Дизайнерское колье ручной работы"
        length_size = "40–45 см (регулируемая удлинительная цепочка)"
        clasp = "Ювелирный карабин с удлинителем"

    return {
        "type_ru": type_ru,
        "stones_detail": f"Отборные природные минералы ({mats_str}), авторская селекция камней",
        "hardware": "Гипоаллергенный ювелирный сплав со стойким покрытием (родий / позолота)",
        "length_size": length_size,
        "clasp": clasp,
        "packaging": "Фирменная подарочная шкатулка и бархатный мешочек Livi Jewelry",
    }


def _generate_rich_description(
    title: str,
    category: str,
    price: int,
    elements: Optional[list[tuple[str, int]]] = None,
    custom_desc: str = "",
) -> str:
    custom_clean = (custom_desc or "").strip()
    if len(custom_clean) >= 180 and not custom_clean.startswith(f"{title} —"):
        return custom_clean

    note = " (под заказ)" if "под заказ" in title.lower() else ""
    is_set = category == "Sets" or (elements is not None and len(elements) > 1)
    clean_title = re.sub(r"\(под заказ\)", "", title, flags=re.IGNORECASE).strip()

    if is_set and elements and len(elements) > 1:
        desc_parts = [f"{name} — {format_num(p)} тг" for name, p in elements]
        items_str = ", ".join(desc_parts)
        total_p = sum(p for _, p in elements)
        prefix = f"{custom_clean} " if custom_clean else ""
        return (
            f"{prefix}В комплекте: {items_str}. Полная стоимость комплекта — {format_num(total_p)} тг{note}. "
            f"Каждое изделие можно приобрести по отдельности или полным сетом. "
            f"Изысканный авторский комплект ручной работы из отборных натуральных камней. "
            f"Стойкая гипоаллергенная фурнитура комфортна для чувствительной кожи и не темнеет. "
            f"Фирменная подарочная упаковка Livi Jewelry."
        )
    if is_set:
        prefix = f"{custom_clean} " if custom_clean else ""
        return (
            f"{prefix}Эксклюзивный авторский сет: {clean_title}. Полная стоимость — {format_num(price)} тг{note}. "
            f"Каждое изделие сета можно приобрести по отдельности или полным комплектом. "
            f"Украшения выполнены из отборных натуральных минералов и жемчуга с выразительным природным блеском. "
            f"Гипоаллергенная фурнитура со стойким родированием или позолотой не вызывает раздражения. "
            f"Подарочная шкатулка Livi Jewelry."
        )
    if category == "Earrings":
        prefix = f"{custom_clean} " if custom_clean else ""
        return (
            f"{prefix}Дизайнерские серьги ручной работы: {clean_title}. Выполнены из отборных натуральных минералов "
            f"высокого качества селекции с природным сиянием и неповторимой текстурой. "
            f"Гипоаллергенные ювелирные швензы со стойким защитным покрытием не темнеют и комфортны для чувствительной кожи. "
            f"Комфортный легкий вес для ежедневной носки и быстрая бережная доставка по Казахстану. "
            f"Фирменная подарочная шкатулка и бархатный мешочек Livi Jewelry."
        )
    if category == "Rings":
        prefix = f"{custom_clean} " if custom_clean else ""
        return (
            f"{prefix}Дизайнерское кольцо ручной работы: {clean_title}. Выполнено из отборных натуральных минералов "
            f"высокого качества селекции с природным сиянием и неповторимой текстурой. "
            f"Гипоаллергенный ювелирный сплав со стойким защитным покрытием не темнеет и комфортен для чувствительной кожи. "
            f"Удобная посадка на пальце и быстрая бережная доставка по Казахстану. "
            f"Фирменная подарочная шкатулка и бархатный мешочек Livi Jewelry."
        )
    prefix = f"{custom_clean} " if custom_clean else ""
    return (
        f"{prefix}Авторское украшение ручной работы: {clean_title}. Выполнено из отборных натуральных минералов "
        f"высокого качества селекции с природным сиянием и неповторимой текстурой. "
        f"Гипоаллергенная ювелирная фурнитура со стойким защитным покрытием не темнеет и безопасна для чувствительной кожи. "
        f"Быстрая бережная доставка по Казахстану. "
        f"Фирменная подарочная шкатулка и бархатный мешочек Livi Jewelry."
    )


def _generate_bundle_options(
    title: str,
    price: int,
    elements: Optional[list[tuple[str, int]]] = None,
) -> list[dict[str, Any]]:
    clean_title = re.sub(r"\(под заказ\)", "", title, flags=re.IGNORECASE).strip()
    clean_title = re.sub(r"^(?:комплект|сет|гарнитур)\s*:\s*", "", clean_title, flags=re.IGNORECASE).strip()
    if elements and len(elements) > 1:
        elem_names = [e[0] for e in elements]
        total_p = sum(p for _, p in elements)
        opts: list[dict[str, Any]] = [
            {"name": f"Полный комплект ({' + '.join(elem_names)})", "price": total_p, "is_full": True}
        ]
        for name, p in elements:
            opts.append({"name": name, "price": p, "is_full": False})
        return opts

    main_price = int(price * 0.7)
    sec_price = price - main_price
    return [
        {"name": f"Полный комплект ({clean_title})", "price": price, "is_full": True},
        {"name": PLACEHOLDER_OPTION_NAMES[0], "price": main_price, "is_full": False},
        {"name": PLACEHOLDER_OPTION_NAMES[1], "price": sec_price, "is_full": False},
    ]


def find_duplicate_candidate(
    products: list[dict[str, Any]],
    repo_dir: Path,
    title: str = "",
    price: int = 0,
    primary_image_bytes: Optional[bytes] = None,
) -> Optional[dict[str, Any]]:
    # 1. Photo similarity check (perceptual 32x32 grayscale fingerprint)
    if primary_image_bytes:
        cand_fp = get_image_fingerprint_bytes(primary_image_bytes)
        if cand_fp:
            best_diff = DUPLICATE_DIFF_THRESHOLD
            best_product: Optional[dict[str, Any]] = None
            for p in products:
                img_candidates = []
                if p.get("image"):
                    img_candidates.append(p["image"])
                for extra in p.get("images") or []:
                    if extra and extra not in img_candidates:
                        img_candidates.append(extra)
                for rel in img_candidates:
                    abs_path = repo_dir / rel.lstrip("/")
                    if abs_path.exists():
                        efp = get_image_fingerprint_file(abs_path)
                        diff = compute_diff(cand_fp, efp)
                        if diff < best_diff:
                            best_diff = diff
                            best_product = p
            if best_product is not None:
                return {
                    "reason": "photo",
                    "message": "Загруженное фото очень похоже на уже существующий товар.",
                    "diff": round(best_diff, 2),
                    "product": best_product,
                }

    # 2. Title + price duplicate check
    norm_t = normalize_title(title) if title else ""
    if norm_t and price > 0:
        for p in products:
            if normalize_title(p.get("title", "")) == norm_t and int(p.get("price", 0)) == int(price):
                return {
                    "reason": "title_price",
                    "message": "В каталоге уже есть товар с таким же названием и ценой.",
                    "diff": None,
                    "product": p,
                }

    return None


def _save_unique_product_image(
    assets_dir: Path,
    slug: str,
    price: int,
    suffix_index: int,
    raw_img: bytes,
) -> str:
    suffix = "" if suffix_index == 0 else f"-{suffix_index + 1}"
    candidate_name = f"{slug}-{price}{suffix}.webp"
    dst_path = assets_dir / candidate_name
    counter = 1
    while dst_path.exists():
        candidate_name = f"{slug}-{price}{suffix}-{counter}.webp"
        dst_path = assets_dir / candidate_name
        counter += 1
    save_product_webp_variants(raw_img, dst_path)
    return f"assets/{candidate_name}"


def _get_product_image_list(p: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    primary = str(p.get("image") or "").strip().lstrip("/")
    if primary:
        seen.append(primary)
    for extra in p.get("images") or []:
        rel = str(extra or "").strip().lstrip("/")
        if rel and rel not in seen:
            seen.append(rel)
    return seen


def _cleanup_unused_assets(
    repo_dir: Path,
    candidate_assets: list[str],
    remaining_products: list[dict[str, Any]],
) -> None:
    used_assets: set[str] = set()
    for prod in remaining_products:
        for rel in _get_product_image_list(prod):
            used_assets.add(rel)

    for rel in candidate_assets:
        clean_rel = rel.lstrip("/")
        if clean_rel and clean_rel not in used_assets:
            for deriv in _asset_derivatives(clean_rel):
                fpath = repo_dir / deriv
                if fpath.exists():
                    fpath.unlink()


def add_product(
    repo_dir: Path,
    *,
    image_files: list[bytes],
    title: str,
    category: str,
    price: int,
    preorder: bool = False,
    materials: Optional[list[str]] = None,
    description: str = "",
    elements: Optional[list[tuple[str, int]]] = None,
    featured: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    if not image_files:
        raise ValueError("Нужно загрузить хотя бы одно фото товара.")
    if category not in VALID_CATEGORIES:
        raise ValueError(f"Неизвестная категория: {category}")

    clean_title = re.sub(r"^(?:комплект|сет|гарнитур)\s*:\s*", "", title.strip(), flags=re.IGNORECASE).strip()
    clean_title = re.sub(r"\s+", " ", clean_title)
    if not clean_title:
        raise ValueError("Укажите название товара.")

    if preorder and "под заказ" not in clean_title.lower():
        clean_title = f"{clean_title} (под заказ)"

    if elements and len(elements) > 1:
        effective_price = sum(int(p) for _, p in elements)
        effective_category = "Sets"
    else:
        effective_price = int(price)
        effective_category = category

    if effective_price <= 0:
        raise ValueError("Цена должна быть больше нуля.")

    products = load_products(repo_dir)

    if not force:
        dup = find_duplicate_candidate(
            products,
            repo_dir,
            title=clean_title,
            price=effective_price,
            primary_image_bytes=image_files[0],
        )
        if dup:
            raise DuplicateProductError(
                dup["reason"],
                dup["product"],
                diff=dup.get("diff"),
            )

    existing_ids = [int(re.sub(r"\D", "", str(p.get("id", "0"))) or 0) for p in products]
    next_num = max(existing_ids, default=0) + 1
    new_id = f"prod_{next_num:02d}"
    sku = _generate_default_sku(new_id)
    slug = slugify(clean_title)

    assets_dir = repo_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    saved_rel_paths: list[str] = []
    for idx, raw_img in enumerate(image_files):
        saved_rel_paths.append(
            _save_unique_product_image(assets_dir, slug, effective_price, idx, raw_img)
        )

    mats = [m.strip() for m in (materials or []) if m.strip()]
    if not mats:
        mats = detect_materials(clean_title, description)

    rich_desc = _generate_rich_description(
        clean_title,
        effective_category,
        effective_price,
        elements=elements,
        custom_desc=description,
    )

    new_product: dict[str, Any] = {
        "id": new_id,
        "sku": sku,
        "title": clean_title,
        "seo_slug": slug,
        "category": effective_category,
        "price": effective_price,
        "image": saved_rel_paths[0],
        "materials": mats,
        "description": rich_desc,
        "search_keywords": _generate_default_keywords(clean_title, effective_category, mats),
        "specs": _generate_default_specs(clean_title, effective_category, mats),
        "inStock": True,
        "featured": bool(featured),
    }
    if len(saved_rel_paths) > 1:
        new_product["images"] = saved_rel_paths

    is_set = (
        effective_category == "Sets"
        or "комплект" in clean_title.lower()
        or bool(re.search(r"\bсет\b", clean_title, re.IGNORECASE))
    )
    if is_set:
        new_product["bundle_options"] = _generate_bundle_options(
            clean_title, effective_price, elements=elements
        )

    products.append(new_product)
    save_products(repo_dir, products)
    return new_product


def set_product_stock(repo_dir: Path, product_id: str, in_stock: bool) -> dict[str, Any]:
    products = load_products(repo_dir)
    for p in products:
        if p.get("id") == product_id:
            p["inStock"] = bool(in_stock)
            if in_stock:
                p.pop("archived", None)
                p.pop("archived_at", None)
            else:
                p["archived"] = True
                p["archived_at"] = date.today().isoformat()
            save_products(repo_dir, products)
            return p
    raise ProductNotFoundError(f"Товар {product_id} не найден")


def update_product_price(repo_dir: Path, product_id: str, new_price: int) -> dict[str, Any]:
    new_price = int(new_price)
    if new_price <= 0:
        raise ValueError("Цена должна быть больше нуля.")

    products = load_products(repo_dir)
    for p in products:
        if p.get("id") == product_id:
            old_price = int(p.get("price") or 0)
            p["price"] = new_price

            b_opts = p.get("bundle_options")
            if isinstance(b_opts, list) and b_opts:
                non_full = [o for o in b_opts if not o.get("is_full")]
                full_opts = [o for o in b_opts if o.get("is_full")]
                for fo in full_opts:
                    fo["price"] = new_price

                if non_full and old_price > 0:
                    ratio = new_price / old_price
                    scaled = [max(500, int(round((int(o.get("price") or 0) * ratio) / 100.0) * 100)) for o in non_full]
                    diff = new_price - sum(scaled)
                    if scaled:
                        max_idx = max(range(len(scaled)), key=lambda i: scaled[i])
                        scaled[max_idx] = max(500, scaled[max_idx] + diff)
                    for opt, sp in zip(non_full, scaled):
                        opt["price"] = sp

            save_products(repo_dir, products)
            return p
    raise ProductNotFoundError(f"Товар {product_id} не найден")


def update_product_images(
    repo_dir: Path,
    product_id: str,
    layout: list[str],
    new_image_files: list[bytes],
) -> dict[str, Any]:
    products = load_products(repo_dir)
    target: Optional[dict[str, Any]] = None
    for p in products:
        if p.get("id") == product_id:
            target = p
            break
    if target is None:
        raise ProductNotFoundError(f"Товар {product_id} не найден")

    old_images = _get_product_image_list(target)
    old_set = set(old_images)

    effective_layout = list(layout)
    if not effective_layout:
        effective_layout = [f"existing:{rel}" for rel in old_images] + [
            f"new:{idx}" for idx in range(len(new_image_files))
        ]

    slug = str(target.get("seo_slug") or slugify(str(target.get("title") or product_id)))
    price = max(1, int(target.get("price") or 1000))
    assets_dir = repo_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    final_images: list[str] = []
    saved_new_cache: dict[int, str] = {}
    next_suffix_idx = len(old_images)

    for token in effective_layout:
        if token.startswith("existing:"):
            rel = token[len("existing:") :].strip().lstrip("/")
            if rel in old_set and (repo_dir / rel).exists() and rel not in final_images:
                final_images.append(rel)
        elif token.startswith("new:"):
            idx_str = token[len("new:") :].strip()
            if not idx_str.isdigit():
                continue
            idx = int(idx_str)
            if idx < 0 or idx >= len(new_image_files):
                continue
            if idx not in saved_new_cache:
                saved_new_cache[idx] = _save_unique_product_image(
                    assets_dir, slug, price, next_suffix_idx, new_image_files[idx]
                )
                next_suffix_idx += 1
            rel = saved_new_cache[idx]
            if rel not in final_images:
                final_images.append(rel)

    if not final_images:
        raise ValueError("У товара должна остаться хотя бы одна фотография.")

    target["image"] = final_images[0]
    if len(final_images) > 1:
        target["images"] = final_images
    else:
        target.pop("images", None)

    save_products(repo_dir, products)

    removed_candidates = [rel for rel in old_images if rel not in final_images]
    if removed_candidates:
        _cleanup_unused_assets(repo_dir, removed_candidates, products)

    return target


def _asset_derivatives(rel_path: str) -> list[str]:
    clean = rel_path.lstrip("/")
    p = Path(clean)
    stem = str(p.with_suffix(""))
    return [clean, f"{stem}-400w.webp", f"{stem}-750w.webp", f"{stem}-1080w.webp"]


def delete_product(repo_dir: Path, product_id: str) -> dict[str, Any]:
    products = load_products(repo_dir)
    target: Optional[dict[str, Any]] = None
    remaining: list[dict[str, Any]] = []
    for p in products:
        if p.get("id") == product_id and target is None:
            target = p
        else:
            remaining.append(p)

    if target is None:
        raise ProductNotFoundError(f"Товар {product_id} не найден")

    save_products(repo_dir, remaining)

    # Record drive_id in excluded_products.json so sync_drive.py never re-adds it
    drive_id = target.get("drive_id")
    if drive_id:
        excl_path = repo_dir / "excluded_products.json"
        excl_data: dict[str, Any] = {
            "_comment": "Товары, намеренно удаленные с сайта. sync_drive.py не будет добавлять их повторно из Google Диска.",
            "title_keywords": [],
            "drive_ids": [],
            "removed": [],
        }
        if excl_path.exists():
            try:
                excl_data = json.loads(excl_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        drive_ids = list(excl_data.get("drive_ids") or [])
        if drive_id not in drive_ids:
            drive_ids.append(drive_id)
        excl_data["drive_ids"] = drive_ids
        removed = list(excl_data.get("removed") or [])
        removed.append(
            {
                "id": target.get("id"),
                "title": target.get("title"),
                "drive_id": drive_id,
                "removed_at": date.today().isoformat(),
            }
        )
        excl_data["removed"] = removed
        excl_path.write_text(json.dumps(excl_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Remove generated HTML files for this product
    for html_rel in (
        f"product/{product_id}.html",
        f"kz/product/{product_id}.html",
        f"uz/product/{product_id}.html",
    ):
        html_path = repo_dir / html_rel
        if html_path.exists():
            html_path.unlink()

    # Remove unused image files belonging to the deleted product
    candidate_assets = _get_product_image_list(target)
    _cleanup_unused_assets(repo_dir, candidate_assets, remaining)

    return target


def serialize_product_summary(p: dict[str, Any]) -> dict[str, Any]:
    cat = p.get("category", "Necklaces")
    return {
        "id": p.get("id"),
        "sku": p.get("sku"),
        "title": p.get("title"),
        "category": cat,
        "category_ru": CATEGORY_LABELS_RU.get(cat, cat),
        "price": int(p.get("price") or 0),
        "image": p.get("image", ""),
        "images": p.get("images") or ([p["image"]] if p.get("image") else []),
        "inStock": bool(p.get("inStock", True)),
        "archived": bool(p.get("archived", False)),
        "archived_at": p.get("archived_at"),
        "preorder": "под заказ" in (p.get("title", "") + " " + p.get("description", "")).lower(),
        "materials": p.get("materials") or [],
        "bundle_options": p.get("bundle_options") or [],
    }
