from __future__ import annotations

import ast
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.config import Settings

DEFAULT_GENERATOR_STEPS = [
    "scripts/catalog_pricing.py",
    "scripts/generate_mobile_images.py",
    "scripts/patch_static_pages.py",
    "scripts/generate_product_pages.py",
    "scripts/generate_seo_hubs.py",
    "scripts/generate_kz_pages.py",
    "scripts/generate_uz_pages.py",
    "scripts/generate_cart_pages.py",
    "scripts/generate_feed.py",
    "scripts/generate_kaspi_feed.py",
    "scripts/generate_2gis_catalog.py",
    "scripts/generate_pinterest_assets.py",
    "scripts/generate_sitemap.py",
]


def redact_secret(text: str, secret: str) -> str:
    if not text or not secret:
        return text
    return text.replace(secret, "***REDACTED***")


@dataclass
class PublishStatus:
    state: str = "idle"  # idle | updating | published | error
    step: str = ""
    message: str = "Готово к работе"
    job_id: str = ""
    commit_sha: str = ""
    updated_at: str = ""
    error: str = ""
    pending_count: int = 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SiteRepositoryManager:
    """Manages git sync, built-in site generators, commit, and push for livijewelry.kz."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.askpass_path = Path(__file__).resolve().parent / "git_askpass.py"
        try:
            mode = self.askpass_path.stat().st_mode
            self.askpass_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass

    def _git_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_ASKPASS"] = str(self.askpass_path)
        env["PYTHONIOENCODING"] = "utf-8"
        if self.settings.github_token:
            env["GITHUB_TOKEN"] = self.settings.github_token
        return env

    def _run_cmd(
        self,
        args: list[str],
        cwd: Optional[Path] = None,
        timeout: int = 300,
    ) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            env=self._git_env(),
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        if res.returncode != 0:
            stderr = redact_secret(res.stderr or "", self.settings.github_token)
            stdout = redact_secret(res.stdout or "", self.settings.github_token)
            raise RuntimeError(
                f"Command {' '.join(args)} failed (code {res.returncode}): {(stderr or stdout).strip()[:500]}"
            )
        return res

    def _configure_git_identity(self) -> None:
        repo = self.settings.site_repo_dir
        self._run_cmd(["git", "config", "user.name", self.settings.git_author_name], cwd=repo)
        self._run_cmd(["git", "config", "user.email", self.settings.git_author_email], cwd=repo)

    def ensure_cloned(self) -> None:
        repo = self.settings.site_repo_dir
        if (repo / ".git").is_dir():
            return
        if repo.exists():
            shutil.rmtree(repo)
        repo.parent.mkdir(parents=True, exist_ok=True)
        self._run_cmd(
            [
                "git",
                "clone",
                "--branch",
                self.settings.site_repo_branch,
                "--single-branch",
                self.settings.site_repo_url,
                str(repo),
            ],
            timeout=300,
        )
        self._configure_git_identity()

    def pull_latest_main(self) -> None:
        self.ensure_cloned()
        if self.settings.skip_git_sync:
            return
        repo = self.settings.site_repo_dir
        branch = self.settings.site_repo_branch
        self._configure_git_identity()
        self._run_cmd(["git", "fetch", "origin", branch], cwd=repo, timeout=180)
        self._run_cmd(["git", "checkout", branch], cwd=repo, timeout=60)
        self._run_cmd(["git", "reset", "--hard", f"origin/{branch}"], cwd=repo, timeout=60)
        self._run_cmd(["git", "clean", "-fd"], cwd=repo, timeout=60)

    def discover_generator_steps(self) -> list[str]:
        """Reads generator STEPS from the site repo's build_all.py (skipping verify_audit.py)."""
        build_all = self.settings.site_repo_dir / "build_all.py"
        if not build_all.exists():
            return list(DEFAULT_GENERATOR_STEPS)
        try:
            tree = ast.parse(build_all.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "STEPS":
                            val = ast.literal_eval(node.value)
                            steps = []
                            for item in val:
                                script = item[0] if isinstance(item, (list, tuple)) else str(item)
                                if script.endswith("verify_audit.py"):
                                    continue
                                if (self.settings.site_repo_dir / script).exists():
                                    steps.append(script)
                            if steps:
                                return steps
        except Exception:
            pass
        return [s for s in DEFAULT_GENERATOR_STEPS if (self.settings.site_repo_dir / s).exists()]

    def run_site_generators(self) -> None:
        repo = self.settings.site_repo_dir
        steps = self.discover_generator_steps()
        env = self._git_env()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        for script in steps:
            res = subprocess.run(
                [sys.executable, script],
                cwd=str(repo),
                env=env,
                text=True,
                capture_output=True,
                timeout=300,
            )
            if res.returncode != 0:
                err = redact_secret(res.stderr or res.stdout or "", self.settings.github_token)
                raise RuntimeError(f"Генератор {script} завершился ошибкой: {err.strip()[:400]}")

    def commit_and_push(self, commit_message: str) -> str:
        repo = self.settings.site_repo_dir
        self._configure_git_identity()
        status_res = self._run_cmd(["git", "status", "--porcelain"], cwd=repo)
        if not status_res.stdout.strip():
            head = self._run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo)
            return head.stdout.strip()

        self._run_cmd(["git", "add", "-A"], cwd=repo)
        self._run_cmd(["git", "commit", "-m", commit_message], cwd=repo)
        if not self.settings.skip_git_sync:
            if not self.settings.github_token:
                raise RuntimeError("GITHUB_TOKEN не задан в переменных окружения Railway.")
            self._run_cmd(
                ["git", "push", "origin", self.settings.site_repo_branch],
                cwd=repo,
                timeout=180,
            )
        head = self._run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo)
        return head.stdout.strip()


class PublishCoordinator:
    """Serializes catalog mutations and site rebuild/push jobs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.repo_mgr = SiteRepositoryManager(settings)
        self.repo_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._queue: queue.Queue[Optional[tuple[str, str, Callable[[Path], str]]]] = queue.Queue()
        self._status = self._load_initial_status()
        self._idle_event = threading.Event()
        self._idle_event.set()
        self._worker = threading.Thread(target=self._run_worker, daemon=True, name="publish-worker")
        self._worker.start()

    def _load_initial_status(self) -> PublishStatus:
        if self.settings.state_file.exists():
            try:
                data = json.loads(self.settings.state_file.read_text(encoding="utf-8"))
                st = PublishStatus(**{k: v for k, v in data.items() if k in PublishStatus.__dataclass_fields__})
                if st.state == "updating":
                    st.state = "idle"
                    st.message = "Готово к работе"
                st.pending_count = 0
                return st
            except Exception:
                pass
        return PublishStatus()

    def _save_status(self) -> None:
        try:
            self.settings.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.settings.state_file.write_text(
                json.dumps(asdict(self._status), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _update_status(self, **kwargs: Any) -> None:
        with self._status_lock:
            for k, v in kwargs.items():
                setattr(self._status, k, v)
            self._status.updated_at = _now_iso()
            self._save_status()

    def get_status(self) -> dict[str, Any]:
        with self._status_lock:
            return asdict(self._status)

    def ensure_ready_for_read(self) -> None:
        with self.repo_lock:
            if self.settings.skip_git_sync:
                return
            if not (self.settings.site_repo_dir / ".git").is_dir():
                self.repo_mgr.ensure_cloned()

    def sync_read_only(self) -> None:
        with self.repo_lock:
            self.repo_mgr.pull_latest_main()

    def enqueue_mutation(
        self,
        action_label: str,
        mutate_fn: Callable[[Path], str],
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:10]
        self._idle_event.clear()
        with self._status_lock:
            self._status.state = "updating"
            self._status.step = "queue"
            self._status.message = f"Обновляется на сайте: {action_label}..."
            self._status.job_id = job_id
            self._status.error = ""
            self._status.pending_count += 1
            self._status.updated_at = _now_iso()
            self._save_status()
            snapshot = asdict(self._status)

        self._queue.put((job_id, action_label, mutate_fn))
        return snapshot

    def wait_until_idle(self, timeout: float = 120.0) -> bool:
        return self._idle_event.wait(timeout=timeout)

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            job_id, action_label, mutate_fn = item
            try:
                with self.repo_lock:
                    self._update_status(
                        state="updating",
                        step="pull",
                        message="Обновляется на сайте: синхронизация с GitHub...",
                        job_id=job_id,
                        error="",
                    )
                    self.repo_mgr.pull_latest_main()

                    self._update_status(
                        step="mutate",
                        message=f"Обновляется на сайте: {action_label}...",
                    )
                    commit_message = mutate_fn(self.settings.site_repo_dir)

                    self._update_status(
                        step="build",
                        message="Обновляется на сайте: сборка страниц, фидов и sitemap...",
                    )
                    self.repo_mgr.run_site_generators()

                    self._update_status(
                        step="push",
                        message="Обновляется на сайте: отправка изменений на GitHub...",
                    )
                    sha = self.repo_mgr.commit_and_push(commit_message)

                with self._status_lock:
                    self._status.pending_count = max(0, self._status.pending_count - 1)
                    if self._status.pending_count == 0:
                        self._status.state = "published"
                        self._status.step = "done"
                        self._status.message = "Опубликовано на сайте"
                        self._status.commit_sha = sha
                        self._status.error = ""
                        self._idle_event.set()
                    self._status.updated_at = _now_iso()
                    self._save_status()
            except Exception as exc:
                safe_err = redact_secret(str(exc), self.settings.github_token)
                with self._status_lock:
                    self._status.pending_count = max(0, self._status.pending_count - 1)
                    self._status.state = "error"
                    self._status.step = "error"
                    self._status.message = "Ошибка публикации"
                    self._status.error = safe_err
                    self._status.updated_at = _now_iso()
                    self._save_status()
                    if self._status.pending_count == 0:
                        self._idle_event.set()
            finally:
                self._queue.task_done()

    def shutdown(self) -> None:
        self._queue.put(None)
        self._worker.join(timeout=5)
