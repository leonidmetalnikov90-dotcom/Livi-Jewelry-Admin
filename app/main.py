from __future__ import annotations

import json
import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.auth import LoginRateLimiter, SessionManager, get_client_ip
from app.catalog import (
    ProductNotFoundError,
    add_product,
    delete_product,
    find_duplicate_candidate,
    load_products,
    serialize_product_summary,
    set_product_stock,
    update_product_images,
    update_product_price,
)
from app.config import Settings, load_settings
from app.images import open_image_bytes, render_preview_webp
from app.parsing import CATEGORY_LABELS_RU, VALID_CATEGORIES, parse_single_line
from app.site_sync import PublishCoordinator

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=512)


class ParseLineRequest(BaseModel):
    text: str = ""


class StockUpdateRequest(BaseModel):
    in_stock: bool


class PriceUpdateRequest(BaseModel):
    price: int = Field(..., gt=0, le=100_000_000)


async def _read_and_validate_images(files: list[UploadFile]) -> list[bytes]:
    image_bytes_list: list[bytes] = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        try:
            with open_image_bytes(raw) as _:
                pass
        except Exception:
            raise HTTPException(
                status_code=400,
                detail=f"Файл «{f.filename or 'photo'}» не является корректным изображением (JPG, PNG, WebP, HEIC).",
            )
        image_bytes_list.append(raw)
    return image_bytes_list


def create_app(custom_settings: Optional[Settings] = None) -> FastAPI:
    settings = custom_settings or load_settings()
    session_mgr = SessionManager(
        admin_password=settings.admin_password,
        secret_file=settings.session_secret_file,
        ttl_seconds=settings.session_ttl_seconds,
    )
    rate_limiter = LoginRateLimiter(
        max_attempts=settings.rate_limit_max_attempts,
        window_seconds=settings.rate_limit_window_seconds,
        lockout_seconds=settings.rate_limit_lockout_seconds,
    )
    coordinator = PublishCoordinator(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if not settings.skip_git_sync and settings.site_repo_url:
            try:
                coordinator.ensure_ready_for_read()
            except Exception:
                # Non-fatal on startup; endpoints will retry or surface clear error
                pass
        yield
        coordinator.shutdown()

    app = FastAPI(title="Livi Jewelry Admin", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_mgr = session_mgr
    app.state.rate_limiter = rate_limiter
    app.state.coordinator = coordinator

    def require_auth(request: Request) -> None:
        session_mgr.require_auth(request)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/api/me")
    def me(request: Request) -> dict[str, Any]:
        token = request.cookies.get("livi_admin_session")
        authenticated = session_mgr.verify_token(token)
        return {
            "authenticated": authenticated,
            "categories": [
                {"id": cat, "label": CATEGORY_LABELS_RU.get(cat, cat)}
                for cat in VALID_CATEGORIES
            ],
        }

    @app.post("/api/login")
    def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if not settings.admin_password:
            raise HTTPException(
                status_code=503,
                detail="ADMIN_PASSWORD не настроен на сервере.",
            )
        ip = get_client_ip(request)
        blocked_for = rate_limiter.check_allowed(ip)
        if blocked_for > 0:
            mins = max(1, (blocked_for + 59) // 60)
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(blocked_for)},
                content={
                    "detail": f"Слишком много неверных попыток. Повторите через {mins} мин.",
                    "retry_after": blocked_for,
                },
            )

        if not session_mgr.verify_password(payload.password):
            lockout = rate_limiter.record_failure(ip)
            if lockout > 0:
                mins = max(1, (lockout + 59) // 60)
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(lockout)},
                    content={
                        "detail": f"Превышен лимит попыток. Вход заблокирован на {mins} мин.",
                        "retry_after": lockout,
                    },
                )
            rem = rate_limiter.remaining_attempts(ip)
            raise HTTPException(
                status_code=401,
                detail=f"Неверный пароль. Осталось попыток: {rem}",
            )

        rate_limiter.reset(ip)
        session_mgr.set_session_cookie(response, request, settings.cookie_secure_override)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response) -> dict[str, Any]:
        session_mgr.clear_session_cookie(response, request, settings.cookie_secure_override)
        return {"ok": True}

    @app.get("/api/publish-status", dependencies=[Depends(require_auth)])
    def publish_status() -> dict[str, Any]:
        return coordinator.get_status()

    @app.post("/api/sync", dependencies=[Depends(require_auth)])
    def sync_catalog() -> dict[str, Any]:
        coordinator.sync_read_only()
        products = load_products(settings.site_repo_dir)
        return _format_products_response(products, coordinator.get_status())

    @app.get("/api/products", dependencies=[Depends(require_auth)])
    def list_products(
        q: str = "",
        status: str = "all",
        category: str = "all",
        sync: bool = False,
    ) -> dict[str, Any]:
        if sync:
            coordinator.sync_read_only()
        else:
            coordinator.ensure_ready_for_read()
        all_products = load_products(settings.site_repo_dir)
        return _format_products_response(
            all_products,
            coordinator.get_status(),
            q=q,
            status_filter=status,
            category_filter=category,
        )

    @app.post("/api/parse-line", dependencies=[Depends(require_auth)])
    def parse_line_endpoint(payload: ParseLineRequest) -> dict[str, Any]:
        try:
            parsed = parse_single_line(payload.text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {
            "title": parsed.title,
            "category": parsed.category,
            "category_ru": CATEGORY_LABELS_RU.get(parsed.category, parsed.category),
            "price": parsed.price,
            "preorder": parsed.preorder,
            "materials": parsed.materials,
            "elements": [{"name": n, "price": p} for n, p in parsed.elements],
        }

    @app.post("/api/preview-image", dependencies=[Depends(require_auth)])
    async def preview_image(file: UploadFile = File(...)) -> Response:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Пустой файл изображения")
        try:
            webp_bytes = render_preview_webp(raw)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Не удалось распознать изображение. Поддерживаются JPG, PNG, WebP и HEIC/HEIF.",
            )
        return Response(content=webp_bytes, media_type="image/webp")

    @app.post("/api/products", status_code=202, dependencies=[Depends(require_auth)])
    async def create_product(
        files: list[UploadFile] = File(...),
        mode: str = Form("line"),
        quick_line: str = Form(""),
        title: str = Form(""),
        price: Optional[int] = Form(None),
        category: str = Form("Necklaces"),
        preorder: bool = Form(False),
        materials: str = Form(""),
        description: str = Form(""),
        bundle_items_json: str = Form(""),
        featured: bool = Form(False),
        force: bool = Form(False),
    ) -> JSONResponse:
        if not files:
            raise HTTPException(status_code=400, detail="Добавьте хотя бы одну фотографию.")

        image_bytes_list = await _read_and_validate_images(files)

        if not image_bytes_list:
            raise HTTPException(status_code=400, detail="Добавьте хотя бы одну фотографию.")

        elements: list[tuple[str, int]] = []
        mats_list = [m.strip() for m in materials.split(",") if m.strip()] if materials else []

        if mode == "line":
            try:
                parsed = parse_single_line(quick_line)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            eff_title = parsed.title
            eff_price = parsed.price
            eff_category = parsed.category
            eff_preorder = parsed.preorder or preorder
            elements = parsed.elements
            if not mats_list:
                mats_list = parsed.materials
        else:
            eff_title = title.strip()
            if not eff_title:
                raise HTTPException(status_code=400, detail="Введите название товара.")
            if category not in VALID_CATEGORIES:
                raise HTTPException(status_code=400, detail="Выберите корректную категорию.")
            eff_category = category
            eff_preorder = bool(preorder)
            if bundle_items_json.strip():
                try:
                    raw_items = json.loads(bundle_items_json)
                    if isinstance(raw_items, list):
                        for item in raw_items:
                            n = str(item.get("name", "")).strip()
                            p = int(item.get("price") or 0)
                            if n and p > 0:
                                elements.append((n, p))
                except Exception:
                    raise HTTPException(status_code=400, detail="Некорректный формат состава комплекта.")
            if len(elements) > 1:
                eff_price = sum(p for _, p in elements)
                eff_category = "Sets"
            else:
                elements = []
                if price is None or int(price) <= 0:
                    raise HTTPException(status_code=400, detail="Укажите цену больше нуля.")
                eff_price = int(price)

        coordinator.ensure_ready_for_read()
        with coordinator.repo_lock:
            existing_products = load_products(settings.site_repo_dir)
            if not force:
                dup = find_duplicate_candidate(
                    existing_products,
                    settings.site_repo_dir,
                    title=eff_title,
                    price=eff_price,
                    primary_image_bytes=image_bytes_list[0],
                )
                if dup:
                    return JSONResponse(
                        status_code=409,
                        content={
                            "detail": dup["message"],
                            "reason": dup["reason"],
                            "diff": dup["diff"],
                            "existing_product": serialize_product_summary(dup["product"]),
                        },
                    )

        def _mutate(repo_dir: Path) -> str:
            created = add_product(
                repo_dir,
                image_files=image_bytes_list,
                title=eff_title,
                category=eff_category,
                price=eff_price,
                preorder=eff_preorder,
                materials=mats_list or None,
                description=description,
                elements=elements or None,
                featured=featured,
                force=force,
            )
            return f"Добавлен товар: {created['title']} ({created['price']} тг)"

        pub_status = coordinator.enqueue_mutation(f"добавление «{eff_title}»", _mutate)
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "publish": pub_status,
                "queued_title": eff_title,
                "queued_price": eff_price,
            },
        )

    @app.post("/api/products/{product_id}/stock", status_code=202, dependencies=[Depends(require_auth)])
    def toggle_product_stock(product_id: str, payload: StockUpdateRequest) -> dict[str, Any]:
        coordinator.ensure_ready_for_read()
        with coordinator.repo_lock:
            products = load_products(settings.site_repo_dir)
            target = next((p for p in products if p.get("id") == product_id), None)
            if not target:
                raise HTTPException(status_code=404, detail="Товар не найден")
            title = target.get("title", product_id)

        action = "возврат в наличие" if payload.in_stock else "отметка «Продано»"

        def _mutate(repo_dir: Path) -> str:
            updated = set_product_stock(repo_dir, product_id, payload.in_stock)
            verb = "В наличии" if payload.in_stock else "Продано"
            return f"{verb}: {updated.get('title', product_id)}"

        pub_status = coordinator.enqueue_mutation(f"{action} «{title}»", _mutate)
        return {"ok": True, "publish": pub_status}

    @app.patch("/api/products/{product_id}/price", status_code=202, dependencies=[Depends(require_auth)])
    def change_product_price(product_id: str, payload: PriceUpdateRequest) -> dict[str, Any]:
        coordinator.ensure_ready_for_read()
        with coordinator.repo_lock:
            products = load_products(settings.site_repo_dir)
            target = next((p for p in products if p.get("id") == product_id), None)
            if not target:
                raise HTTPException(status_code=404, detail="Товар не найден")
            title = target.get("title", product_id)

        def _mutate(repo_dir: Path) -> str:
            updated = update_product_price(repo_dir, product_id, payload.price)
            return f"Обновлена цена: {updated.get('title', product_id)} -> {payload.price} тг"

        pub_status = coordinator.enqueue_mutation(f"цена «{title}»", _mutate)
        return {"ok": True, "publish": pub_status}

    @app.patch("/api/products/{product_id}/images", status_code=202, dependencies=[Depends(require_auth)])
    async def change_product_images(
        product_id: str,
        layout_json: str = Form(""),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        new_image_bytes = await _read_and_validate_images(files)
        layout: list[str] = []
        if layout_json.strip():
            try:
                raw_layout = json.loads(layout_json)
                if not isinstance(raw_layout, list) or not all(isinstance(x, str) for x in raw_layout):
                    raise ValueError("invalid layout")
                layout = raw_layout
            except Exception:
                raise HTTPException(status_code=400, detail="Некорректный формат списка фотографий.")

        if not layout and not new_image_bytes:
            raise HTTPException(status_code=400, detail="Выберите хотя бы одну фотографию.")

        coordinator.ensure_ready_for_read()
        with coordinator.repo_lock:
            products = load_products(settings.site_repo_dir)
            target = next((p for p in products if p.get("id") == product_id), None)
            if not target:
                raise HTTPException(status_code=404, detail="Товар не найден")
            title = target.get("title", product_id)
            if layout:
                existing_set = set()
                if target.get("image"):
                    existing_set.add(str(target["image"]).strip().lstrip("/"))
                for ex in target.get("images") or []:
                    if ex:
                        existing_set.add(str(ex).strip().lstrip("/"))
                has_valid = any(
                    (tok.startswith("existing:") and tok[len("existing:"):].strip().lstrip("/") in existing_set)
                    or (tok.startswith("new:") and tok[len("new:"):].strip().isdigit() and 0 <= int(tok[len("new:"):].strip()) < len(new_image_bytes))
                    for tok in layout
                )
                if not has_valid:
                    raise HTTPException(status_code=400, detail="У товара должна остаться хотя бы одна фотография.")

        def _mutate(repo_dir: Path) -> str:
            updated = update_product_images(repo_dir, product_id, layout, new_image_bytes)
            count = len(updated.get("images") or ([updated["image"]] if updated.get("image") else []))
            return f"Обновлены фото ({count} шт.): {updated.get('title', product_id)}"

        pub_status = coordinator.enqueue_mutation(f"фото «{title}»", _mutate)
        return {"ok": True, "publish": pub_status}

    @app.delete("/api/products/{product_id}", status_code=202, dependencies=[Depends(require_auth)])
    def remove_product(product_id: str) -> dict[str, Any]:
        coordinator.ensure_ready_for_read()
        with coordinator.repo_lock:
            products = load_products(settings.site_repo_dir)
            target = next((p for p in products if p.get("id") == product_id), None)
            if not target:
                raise HTTPException(status_code=404, detail="Товар не найден")
            title = target.get("title", product_id)

        def _mutate(repo_dir: Path) -> str:
            removed = delete_product(repo_dir, product_id)
            return f"Удален товар: {removed.get('title', product_id)}"

        pub_status = coordinator.enqueue_mutation(f"удаление «{title}»", _mutate)
        return {"ok": True, "publish": pub_status}

    @app.get("/site-assets/{asset_path:path}", dependencies=[Depends(require_auth)])
    def serve_site_asset(asset_path: str) -> FileResponse:
        assets_root = (settings.site_repo_dir / "assets").resolve()
        clean_rel = asset_path.lstrip("/")
        if clean_rel.startswith("assets/"):
            clean_rel = clean_rel[len("assets/") :]
        candidate = (assets_root / clean_rel).resolve()
        if not str(candidate).startswith(str(assets_root) + os.sep) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Файл не найден")
        return FileResponse(candidate, headers={"Cache-Control": "private, max-age=3600"})

    if STATIC_DIR.is_dir():
        @app.get("/")
        def serve_index() -> FileResponse:
            return FileResponse(
                STATIC_DIR / "index.html",
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                    "Pragma": "no-cache",
                },
            )

        @app.middleware("http")
        async def _static_no_cache_middleware(request: Request, call_next):
            response = await call_next(request)
            if request.url.path.startswith("/static/"):
                response.headers["Cache-Control"] = "no-cache, must-revalidate"
            return response

        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app


def _format_products_response(
    all_products: list[dict[str, Any]],
    publish_status: dict[str, Any],
    q: str = "",
    status_filter: str = "all",
    category_filter: str = "all",
) -> dict[str, Any]:
    in_stock_count = sum(1 for p in all_products if p.get("inStock", True))
    sold_count = len(all_products) - in_stock_count

    q_low = q.strip().lower()
    filtered = []
    # Reverse order so newest added products appear first at the top for mobile management
    for p in reversed(all_products):
        is_in_stock = bool(p.get("inStock", True))
        if status_filter == "in_stock" and not is_in_stock:
            continue
        if status_filter == "sold" and is_in_stock:
            continue
        if category_filter and category_filter != "all" and p.get("category") != category_filter:
            continue
        if q_low:
            haystack = " ".join(
                [
                    str(p.get("title", "")),
                    str(p.get("sku", "")),
                    str(p.get("id", "")),
                    " ".join(p.get("materials") or []),
                ]
            ).lower()
            if q_low not in haystack:
                continue
        filtered.append(serialize_product_summary(p))

    return {
        "products": filtered,
        "counts": {
            "all": len(all_products),
            "in_stock": in_stock_count,
            "sold": sold_count,
        },
        "publish": publish_status,
    }


app = create_app()
