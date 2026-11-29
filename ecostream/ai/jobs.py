"""Background job queue for AI invoice reading (single worker thread, one instance).

Jobs run one at a time so Free Tier RPM limits hold. Status is mirrored to
``runs/<run_id>/intermediate/ai_job.json``; after a restart an unfinished job is
reported as failed and can be retried (finished files come from the AI cache).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

logger = logging.getLogger("ecostream.ai.jobs")


@dataclass
class Job:
    job_id: str
    run_id: str
    org_id: str
    status: str = "queued"  # queued | running | done | failed
    total: int = 0
    done: int = 0
    message: str = "Đang chờ xử lý"
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    status_path: Optional[str] = None

    def public(self) -> dict:
        data = asdict(self)
        data.pop("status_path", None)
        return data


class JobManager:
    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._fns: dict[str, Callable[[Job], None]] = {}
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, name="ecostream-ai-worker", daemon=True)
                self._worker.start()

    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            job, fn = self._jobs.get(job_id), self._fns.get(job_id)
            if job is None or fn is None:
                continue
            job.status, job.message = "running", "AI đang đọc chứng từ"
            self.persist(job)
            try:
                fn(job)
                job.status = "done"
                if not job.message or job.message == "AI đang đọc chứng từ":
                    job.message = "Hoàn tất"
            except Exception as exc:  # job must never kill the worker
                logger.exception("AI job %s failed", job_id)
                job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"[:300]
                job.message = "AI gặp lỗi; có thể bấm Thử lại hoặc nhập tay"
            job.finished_at = time.time()
            self.persist(job)

    def persist(self, job: Job) -> None:
        if not job.status_path:
            return
        try:
            os.makedirs(os.path.dirname(job.status_path), exist_ok=True)
            tmp = job.status_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as stream:
                json.dump(job.public(), stream, ensure_ascii=False)
            os.replace(tmp, job.status_path)
        except OSError:
            pass

    def submit(self, run_id: str, org_id: str, total: int, fn: Callable[[Job], None],
               status_path: Optional[str] = None) -> Job:
        job = Job(job_id="aijob_" + secrets.token_hex(8), run_id=run_id, org_id=org_id, total=total,
                  status_path=status_path)
        self._jobs[job.job_id], self._fns[job.job_id] = job, fn
        self.persist(job)
        self._ensure_worker()
        self._queue.put(job.job_id)
        return job

    def get(self, job_id: str, status_path: Optional[str] = None) -> Optional[Job]:
        job = self._jobs.get(job_id)
        if job is not None:
            return job
        if status_path and os.path.isfile(status_path):
            try:
                with open(status_path, encoding="utf-8") as stream:
                    data = json.load(stream)
            except (OSError, json.JSONDecodeError):
                return None
            if data.get("job_id") != job_id:
                return None
            job = Job(**{k: v for k, v in data.items() if k in Job.__dataclass_fields__})
            if job.status in ("queued", "running"):
                job.status, job.message = "failed", "Máy chủ đã khởi động lại khi đang xử lý; bấm Thử lại"
            return job
        return None

    def wait(self, job_id: str, timeout: float = 30.0) -> Optional[Job]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self._jobs.get(job_id)
            if job and job.status in ("done", "failed"):
                return job
            time.sleep(0.05)
        return self._jobs.get(job_id)


job_manager = JobManager()
