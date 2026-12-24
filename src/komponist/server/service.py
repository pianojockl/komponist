"""Asynchronous, content-cached LilyPond render jobs."""
from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from ..core.render import render_text
from .bundle import extract_bundle, hash_bundle
from .config import ServerSettings

logger = logging.getLogger(__name__)
_LOG_LIMIT = 32_000


class ServerBusy(Exception):
    """Too many render jobs are queued or running."""


@dataclass
class Job:
    id: str
    main: str
    status: str = "queued"
    created: float = field(default_factory=time.time)
    error: str | None = None
    log: str | None = None
    pdf_path: Path | None = None
    workdir: Path | None = None
    project: Path | None = None
    cache_path: Path | None = None

    def to_dict(self) -> dict[str, str | None]:
        done = self.status == "done" and self.pdf_path is not None
        return {
            "id": self.id,
            "status": self.status,
            "main": self.main,
            "error": self.error,
            "log": self.log,
            "pdf_url": f"/v1/jobs/{self.id}/pdf" if done else None,
        }


class RenderService:
    def __init__(self, settings: ServerSettings) -> None:
        self.settings = settings
        self.cache_dir = settings.data_dir / "cache"
        self.temp_root = settings.data_dir / "tmp"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=settings.workers,
            thread_name_prefix="komponist-render",
        )

    def _active_locked(self) -> int:
        return sum(1 for job in self._jobs.values() if job.status in ("queued", "running"))

    def _trim_locked(self) -> None:
        if len(self._jobs) <= self.settings.keep_jobs:
            return
        finished = sorted(
            (job for job in self._jobs.values() if job.status in ("done", "error")),
            key=lambda job: job.created,
        )
        for job in finished:
            if len(self._jobs) <= self.settings.keep_jobs:
                break
            self._jobs.pop(job.id, None)

    def submit(self, data: bytes, main: str) -> Job:
        job = Job(id=uuid.uuid4().hex, main=main)
        with self._lock:
            if self._active_locked() >= self.settings.max_active_jobs:
                raise ServerBusy(
                    "the render queue is full; wait for a job to finish and retry"
                )
            self._jobs[job.id] = job
            self._trim_locked()

        workdir = Path(tempfile.mkdtemp(prefix="bundle-", dir=self.temp_root))
        project = workdir / "project"
        try:
            main_name = extract_bundle(data, main, project, self.settings)
            job.main = main_name
            tree_hash = hash_bundle(project)
            key = hashlib.sha256(
                (tree_hash + "\0" + main_name).encode("utf-8")
            ).hexdigest()
            cache_path = self.cache_dir / f"{key}.pdf"
            if cache_path.is_file():
                with self._lock:
                    job.status = "done"
                    job.pdf_path = cache_path
                shutil.rmtree(workdir, ignore_errors=True)
                return job
            with self._lock:
                job.project = project
                job.cache_path = cache_path
                job.workdir = workdir
            self._executor.submit(self._render, job)
            return job
        except Exception:
            shutil.rmtree(workdir, ignore_errors=True)
            with self._lock:
                self._jobs.pop(job.id, None)
            raise

    def _render(self, job: Job) -> None:
        assert job.project is not None and job.cache_path is not None
        with self._lock:
            job.status = "running"
        source = job.project.joinpath(*job.main.split("/"))
        outdir = Path(tempfile.mkdtemp(prefix="out-", dir=self.temp_root))
        error: str | None = None
        try:
            text = source.read_text(encoding="utf-8")
            produced = render_text(
                source,
                text,
                output_dir=outdir,
                timeout=self.settings.render_timeout,
            )
            staging = job.cache_path.with_name(f".{job.cache_path.name}.tmp")
            shutil.copy2(produced, staging)
            staging.replace(job.cache_path)
            with self._lock:
                job.pdf_path = job.cache_path
                job.status = "done"
        except Exception as exc:  # noqa: BLE001 - every failure must reach the client
            error = str(exc) or exc.__class__.__name__
            if len(error) > _LOG_LIMIT:
                error = error[:_LOG_LIMIT] + "\n[truncated]"
            logger.warning("render job %s failed: %s", job.id, error)
            with self._lock:
                job.error = error
                job.log = error
                job.status = "error"
        finally:
            shutil.rmtree(outdir, ignore_errors=True)
            if job.workdir is not None:
                shutil.rmtree(job.workdir, ignore_errors=True)
            with self._lock:
                job.workdir = None
                job.project = None
            if error is None:
                logger.info("render job %s finished", job.id)

    def get_job(self, job_id: str) -> dict[str, str | None] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job is not None else None

    def get_pdf(self, job_id: str) -> Path | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status == "done" and job.pdf_path is not None and job.pdf_path.is_file():
                return job.pdf_path
            return None

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)
