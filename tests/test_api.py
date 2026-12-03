from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import pillow_heif
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings
from app.main import create_app

pillow_heif.register_heif_opener()


def _make_heic_bytes(bg: tuple[int, int, int], fg: tuple[int, int, int]) -> bytes:
    im = Image.new("RGB", (600, 800), bg)
    draw = ImageDraw.Draw(im)
    draw.rectangle((140, 180, 460, 620), fill=fg)
    buf = io.BytesIO()
    pillow_heif.from_pillow(im).save(buf, format="HEIF")
    return buf.getvalue()


def _setup_bare_site_remote(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)], check=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True)
    subprocess.run(["git", "config", "user.name", "Seed"], cwd=seed, check=True)
    subprocess.run(["git", "config", "user.email", "seed@example.com"], cwd=seed, check=True)

    (seed / "assets").mkdir()
    (seed / "scripts").mkdir()
    (seed / "products.json").write_text("[]", encoding="utf-8")
    (seed / "build_all.py").write_text(
        'STEPS = [("scripts/mock_gen.py", "Mock generator")]\n',
        encoding="utf-8",
    )
    (seed / "scripts" / "mock_gen.py").write_text(
        """import json
from pathlib import Path

prods = json.loads(Path("products.json").read_text(encoding="utf-8"))
Path("sitemap.xml").write_text(
    "\\n".join(f"<url>{p['id']}:{p['price']}:{p['inStock']}</url>" for p in prods),
    encoding="utf-8",
)
""",
        encoding="utf-8",
    )

    subprocess.run(["git", "add", "-A"], cwd=seed, check=True)
    subprocess.run(["git", "commit", "-m", "init site"], cwd=seed, check=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=seed, check=True)
    return bare


def test_end_to_end_api_with_git_remote_and_generators(tmp_path: Path) -> None:
    bare_remote = _setup_bare_site_remote(tmp_path)
    data_dir = tmp_path / "data"
    secret_token = "ghp_TEST_SECRET_TOKEN_12345"

    settings = Settings(
        admin_password="TestPassword#2026",
        github_token=secret_token,
        site_repo_url=str(bare_remote),
        site_repo_branch="main",
        data_dir=data_dir,
        site_repo_dir=data_dir / "site-repo",
        state_file=data_dir / "admin_state.json",
        session_secret_file=data_dir / ".session_secret",
        git_author_name="Livi Test",
        git_author_email="test@livijewelry.kz",
        skip_git_sync=False,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        login_res = client.post("/api/login", json={"password": "TestPassword#2026"})
        assert login_res.status_code == 200

        heic_bytes = _make_heic_bytes((235, 225, 210), (140, 80, 50))

        # 1. HEIC preview endpoint works
        prev = client.post(
            "/api/preview-image",
            files={"file": ("IMG_001.heic", heic_bytes, "image/heic")},
        )
        assert prev.status_code == 200
        assert prev.headers["content-type"] == "image/webp"

        # 2. Single-line parse endpoint works
        parsed = client.post(
            "/api/parse-line",
            json={"text": "Колье из агата 35.000 тг (под заказ)"},
        )
        assert parsed.status_code == 200
        assert parsed.json()["price"] == 35000
        assert parsed.json()["preorder"] is True

        # 3. Create product from HEIC photo + single line
        create1 = client.post(
            "/api/products",
            data={
                "mode": "line",
                "quick_line": "Колье из агата 35.000 тг",
                "preorder": "false",
                "force": "false",
            },
            files=[("files", ("IMG_001.HEIC", heic_bytes, "image/heic"))],
        )
        assert create1.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)
        pub = client.get("/api/publish-status").json()
        assert pub["state"] == "published"

        # Verify remote git received the commit and generated sitemap.xml
        verify_clone = tmp_path / "verify_remote"
        subprocess.run(["git", "clone", str(bare_remote), str(verify_clone)], check=True)
        remote_products = json.loads((verify_clone / "products.json").read_text(encoding="utf-8"))
        assert len(remote_products) == 1
        pid = remote_products[0]["id"]
        assert remote_products[0]["price"] == 35000
        assert "<url>prod_01:35000:True</url>" in (verify_clone / "sitemap.xml").read_text(encoding="utf-8")

        # Verify GITHUB_TOKEN is never stored in .git/config or admin_state.json
        git_cfg = (settings.site_repo_dir / ".git" / "config").read_text(encoding="utf-8")
        assert secret_token not in git_cfg
        assert secret_token not in settings.state_file.read_text(encoding="utf-8")

        # 4. Uploading same HEIC photo triggers 409 duplicate warning, then force=true succeeds
        dup = client.post(
            "/api/products",
            data={"mode": "line", "quick_line": "Колье из агата дубль 40.000 тг", "force": "false"},
            files=[("files", ("IMG_001.HEIC", heic_bytes, "image/heic"))],
        )
        assert dup.status_code == 409
        assert dup.json()["existing_product"]["id"] == pid

        forced = client.post(
            "/api/products",
            data={"mode": "line", "quick_line": "Колье из агата дубль 40.000 тг", "force": "true"},
            files=[("files", ("IMG_001.HEIC", heic_bytes, "image/heic"))],
        )
        assert forced.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)

        # 5. Mark sold, update price, update images, and delete
        sold_res = client.post(f"/api/products/{pid}/stock", json={"in_stock": False})
        assert sold_res.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)

        price_res = client.patch(f"/api/products/{pid}/price", json={"price": 39000})
        assert price_res.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)

        # Add a second photo via PATCH /api/products/{pid}/images and promote it to primary
        second_heic = _make_heic_bytes((200, 220, 240), (30, 60, 120))
        cur_list = client.get("/api/products").json()
        cur_prod = next(item for item in cur_list["products"] if item["id"] == pid)
        old_img = cur_prod["image"]

        bad_img_res = client.patch(
            f"/api/products/{pid}/images",
            data={"layout_json": json.dumps([])},
        )
        assert bad_img_res.status_code == 400

        img_res = client.patch(
            f"/api/products/{pid}/images",
            data={"layout_json": json.dumps(["new:0", f"existing:{old_img}"])},
            files=[("files", ("IMG_002.HEIC", second_heic, "image/heic"))],
        )
        assert img_res.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)

        updated_list = client.get("/api/products").json()
        updated_prod = next(item for item in updated_list["products"] if item["id"] == pid)
        assert len(updated_prod["images"]) == 2
        assert updated_prod["image"] == updated_prod["images"][0]
        assert updated_prod["images"][1] == old_img

        # Reorder existing photos back without uploading new files
        reorder_res = client.patch(
            f"/api/products/{pid}/images",
            data={"layout_json": json.dumps([f"existing:{old_img}", f"existing:{updated_prod['image']}"])},
        )
        assert reorder_res.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)
        reordered_prod = next(
            item for item in client.get("/api/products").json()["products"] if item["id"] == pid
        )
        assert reordered_prod["image"] == old_img
        assert len(reordered_prod["images"]) == 2

        # Verify cache headers on index and static JS
        idx_res = client.get("/")
        assert idx_res.status_code == 200
        assert "no-store" in idx_res.headers.get("cache-control", "")
        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert "no-cache" in js_res.headers.get("cache-control", "")

        # Filter check
        sold_list = client.get("/api/products?status=sold").json()
        assert len(sold_list["products"]) == 1
        assert sold_list["products"][0]["price"] == 39000

        del_res = client.delete(f"/api/products/{pid}")
        assert del_res.status_code == 202
        assert app.state.coordinator.wait_until_idle(timeout=30)

        final_list = client.get("/api/products").json()
        assert final_list["counts"]["all"] == 1
