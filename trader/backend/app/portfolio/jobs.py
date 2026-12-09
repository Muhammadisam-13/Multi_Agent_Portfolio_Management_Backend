"""Background jobs for suggestions (Prompt 8, D38). A suggestion can take minutes (a real debate is 2 to 3 minutes), so POST /suggest returns a job id at
once and the work runs in ONE worker thread (one job at a time; later jobs wait in the queue). Jobs live in memory: a restart forgets them (the
suggestions they built are in the database).

A job ends `done` (suggestion built), or `failed` with a readable `error`: the model's quota ran out or it could not be reached (then `resets_at` when
known, and `suggestion_id` of the suggestion that was still built from the stored runs and the debates that did finish), bad input, or a bug.
"""

import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Literal

from pydantic import BaseModel

JobStatus = Literal["queued", "running", "done", "failed"]


class Job(BaseModel):
    job_id: str
    kind: str = "suggest"
    status: JobStatus = "queued"
    stage: str = "queued"
    progress: str = "waiting for the worker"
    step: int = 0
    total: int = 0
    error: str | None = None
    error_kind: str | None = None
    resets_at: str | None = None
    suggestion_id: str | None = None
    created_at: datetime
    updated_at: datetime


class JobFailed(Exception):
    """Raised by a job function to end the job as failed while still naming the suggestion it built."""

    def __init__(self, message: str, kind: str, suggestion_id: str | None = None, resets_at: str | None = None):
        super().__init__(message)
        self.kind, self.suggestion_id, self.resets_at = kind, suggestion_id, resets_at


class Reporter:
    def __init__(self, manager: "JobManager", job_id: str):
        self.m, self.id = manager, job_id

    def __call__(self, stage: str, text: str, step: int = 0, total: int = 0) -> None:
        self.m._update(self.id, stage=stage, progress=text, step=step, total=total)


class JobManager:
    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="suggest-job")
        self._jobs: dict[str, Job] = {}
        self._keys: dict[str, str] = {}                              # idempotency key -> job id of the newest job with it
        self._lock = threading.Lock()

    def _update(self, job_id: str, **kw) -> None:
        with self._lock:
            j = self._jobs[job_id]
            self._jobs[job_id] = j.model_copy(update={**kw, "updated_at": datetime.now(timezone.utc)})

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def submit(self, fn: Callable[[Reporter], str], kind: str = "suggest", key: str | None = None) -> Job:
        return self.submit_once(fn, kind, key)[0]

    def submit_once(self, fn: Callable[[Reporter], str], kind: str = "suggest", key: str | None = None) -> tuple[Job, bool]:
        """Starts the job, unless one with the same `key` is still queued or running: then that job is returned and nothing starts. (job, reused)."""
        now = datetime.now(timezone.utc)
        job = Job(job_id=uuid.uuid4().hex, kind=kind, created_at=now, updated_at=now)
        with self._lock:
            old = self._jobs.get(self._keys.get(key, "")) if key else None
            if old is not None and old.status in ("queued", "running"):
                return old, True
            self._jobs[job.job_id] = job
            if key:
                self._keys[key] = job.job_id
        self._pool.submit(self._run, job.job_id, fn)
        return job, False

    def submit_done(self, suggestion_id: str, kind: str = "suggest") -> Job:
        """A job that is already done: the answer was stored earlier, so the same poll-and-open flow works without new work."""
        now = datetime.now(timezone.utc)
        job = Job(job_id=uuid.uuid4().hex, kind=kind, status="done", stage="done", progress="this suggestion was already stored", suggestion_id=suggestion_id,
                  created_at=now, updated_at=now)
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def _run(self, job_id: str, fn: Callable[[Reporter], str]) -> None:
        self._update(job_id, status="running", stage="starting", progress="starting")
        try:
            sid = fn(Reporter(self, job_id))
            done = "suggestion built" if self.get(job_id).kind == "suggest" else f"{self.get(job_id).kind} advice built"
            self._update(job_id, status="done", stage="done", progress=done, suggestion_id=sid)
        except JobFailed as exc:
            self._update(job_id, status="failed", stage="failed", progress="stopped", error=str(exc), error_kind=exc.kind,
                         suggestion_id=exc.suggestion_id, resets_at=exc.resets_at)
        except ValueError as exc:
            self._update(job_id, status="failed", stage="failed", progress="stopped", error=str(exc), error_kind="bad_input")
        except Exception as exc:                                    # noqa: BLE001 - a bug ends the job with its message, never kills the worker
            self._update(job_id, status="failed", stage="failed", progress="stopped", error=f"internal error: {type(exc).__name__}: {exc}",
                         error_kind="internal_error")
            traceback.print_exc()

    def wait(self, job_id: str, timeout: float = 30.0) -> Job:
        """For tests and the CLI: block until the job ends."""
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            j = self.get(job_id)
            if j is not None and j.status in ("done", "failed"):
                return j
            time.sleep(0.02)
        raise TimeoutError(f"job {job_id} did not finish within {timeout} s")
