from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _default_data_dir() -> Path:
    env_dir = os.environ.get("DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if Path("/data").is_dir():
        return Path("/data")
    return Path.cwd() / "data"


@dataclass(frozen=True)
class Settings:
    admin_password: str
    github_token: str
    site_repo_url: str
    site_repo_branch: str
    data_dir: Path
    site_repo_dir: Path
    state_file: Path
    session_secret_file: Path
    git_author_name: str
    git_author_email: str
    session_ttl_seconds: int = 30 * 24 * 3600
    rate_limit_max_attempts: int = 5
    rate_limit_window_seconds: int = 15 * 60
    rate_limit_lockout_seconds: int = 15 * 60
    cookie_secure_override: bool | None = None
    skip_git_sync: bool = False


def load_settings() -> Settings:
    data_dir = _default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    cookie_override_raw = os.environ.get("COOKIE_SECURE", "").strip().lower()
    cookie_override: bool | None = None
    if cookie_override_raw in {"1", "true", "yes"}:
        cookie_override = True
    elif cookie_override_raw in {"0", "false", "no"}:
        cookie_override = False

    return Settings(
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
        github_token=os.environ.get("GITHUB_TOKEN", ""),
        site_repo_url=os.environ.get(
            "SITE_REPO_URL",
            "https://github.com/leonkanadec37-jpg/leonkanadec37-jpg.github.io.git",
        ),
        site_repo_branch=os.environ.get("SITE_REPO_BRANCH", "main"),
        data_dir=data_dir,
        site_repo_dir=Path(os.environ.get("SITE_REPO_DIR", str(data_dir / "site-repo"))),
        state_file=data_dir / "admin_state.json",
        session_secret_file=data_dir / ".session_secret",
        git_author_name=os.environ.get("GIT_AUTHOR_NAME", "Livi Jewelry Admin"),
        git_author_email=os.environ.get("GIT_AUTHOR_EMAIL", "admin@livijewelry.kz"),
        cookie_secure_override=cookie_override,
        skip_git_sync=os.environ.get("SKIP_GIT_SYNC", "").strip().lower() in {"1", "true", "yes"},
    )
