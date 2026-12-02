from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import LoginRateLimiter, SessionManager
from app.config import Settings
from app.main import create_app


def _make_settings(tmp_path: Path, password: str = "Sup3r!Secret99") -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        admin_password=password,
        github_token="",
        site_repo_url="",
        site_repo_branch="main",
        data_dir=data_dir,
        site_repo_dir=data_dir / "site-repo",
        state_file=data_dir / "admin_state.json",
        session_secret_file=data_dir / ".session_secret",
        git_author_name="Test",
        git_author_email="test@example.com",
        skip_git_sync=True,
    )


def test_session_manager_token_lifecycle(tmp_path: Path) -> None:
    mgr = SessionManager("MySecret#123", tmp_path / ".secret", ttl_seconds=3600)
    token = mgr.create_token(now=1000)
    assert mgr.verify_token(token, now=1500) is True
    assert mgr.verify_token(token, now=5000) is False
    assert mgr.verify_token(token + "x", now=1500) is False
    assert mgr.verify_token("invalid", now=1500) is False

    # Rotating ADMIN_PASSWORD invalidates previous session tokens
    mgr_rotated = SessionManager("NewSecret#456", tmp_path / ".secret", ttl_seconds=3600)
    assert mgr_rotated.verify_token(token, now=1500) is False


def test_rate_limiter_lockout_and_reset() -> None:
    rl = LoginRateLimiter(max_attempts=5, window_seconds=900, lockout_seconds=900)
    assert rl.check_allowed("1.2.3.4", now=100) == 0
    for i in range(4):
        assert rl.record_failure("1.2.3.4", now=100 + i) == 0
    lockout = rl.record_failure("1.2.3.4", now=105)
    assert lockout == 900
    assert rl.check_allowed("1.2.3.4", now=200) > 0
    # Other IP is unaffected
    assert rl.check_allowed("5.6.7.8", now=200) == 0
    # Expires after lockout
    assert rl.check_allowed("1.2.3.4", now=105 + 901) == 0
    # Reset clears failures
    rl.record_failure("9.9.9.9", now=200)
    rl.reset("9.9.9.9")
    assert rl.remaining_attempts("9.9.9.9", now=200) == 5


def test_auth_endpoints_and_cookie_flags(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    (settings.site_repo_dir / "assets").mkdir(parents=True, exist_ok=True)
    (settings.site_repo_dir / "products.json").write_text("[]", encoding="utf-8")
    app = create_app(settings)

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/products").status_code == 401
        assert client.get("/api/me").json()["authenticated"] is False

        # Wrong password x5 triggers 429 lockout
        for i in range(4):
            r = client.post(
                "/api/login",
                json={"password": "wrong"},
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            assert r.status_code == 401
        r5 = client.post(
            "/api/login",
            json={"password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r5.status_code == 429
        assert "Retry-After" in r5.headers

        # Different IP can still log in and receives HttpOnly + Secure cookie over HTTPS
        with TestClient(app, base_url="https://testserver") as https_client:
            ok = https_client.post(
                "/api/login",
                json={"password": settings.admin_password},
                headers={"X-Forwarded-For": "203.0.113.20"},
            )
            assert ok.status_code == 200
            set_cookie = ok.headers.get("set-cookie", "")
            assert "HttpOnly" in set_cookie
            assert "SameSite=lax" in set_cookie or "SameSite=Lax" in set_cookie
            assert "Secure" in set_cookie

            assert https_client.get("/api/me").json()["authenticated"] is True
            assert https_client.get("/api/products").status_code == 200

            out = https_client.post("/api/logout")
            assert out.status_code == 200
            assert https_client.get("/api/products").status_code == 401
