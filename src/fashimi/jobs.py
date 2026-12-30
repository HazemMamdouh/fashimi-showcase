"""A small durable job queue on Postgres.

Guarantees
----------
* A job is enqueued in the caller's transaction, so it exists exactly when its subject does.
* `FOR UPDATE SKIP LOCKED` hands each job to one worker without workers blocking each other.
* A worker holds a lease. If it dies, the lease expires and another worker takes over.
* Slow work happens outside any transaction. The handler returns a `finish` function whose writes
  commit together with the job's completion, and only while the worker still holds the lease. So
  results are applied exactly once, even if the work itself ran twice.
"""

import logging
import random
import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .ai.base import NotConfigured, Refused
from .config import get_settings
from .db import Conn, transaction

log = logging.getLogger(__name__)
LEASE_SECONDS = 420  # longer than the slowest handler: two model calls at the client timeout


class PermanentError(Exception):
    """Retrying cannot help. The message is shown to the user."""


@dataclass
class Job:
    id: int
    kind: str
    user_id: int
    subject_id: int
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    _stages: list[dict[str, Any]] = field(default_factory=list)
    _clock: float = field(default_factory=time.perf_counter)

    def stage(self, name: str, detail: str = "") -> None:
        """Records a finished step with its duration. The web app draws these live."""
        now = time.perf_counter()
        self._stages.append({"name": name, "ms": round((now - self._clock) * 1000), "detail": detail})
        self._clock = now
        with transaction() as conn:
            conn.execute("UPDATE jobs SET stages = %s WHERE id = %s", (Jsonb(self._stages), self.id))


Finish = Callable[[Conn], None]


@dataclass(frozen=True)
class Handler:
    run: Callable[[Job], Finish]
    on_failure: Callable[[Conn, Job, str], None]


HANDLERS: dict[str, Handler] = {}


def enqueue(conn: Conn, kind: str, user_id: int, subject_id: int, payload: dict[str, Any] | None = None) -> int:
    row = conn.execute(
        "INSERT INTO jobs (kind, user_id, subject_id, payload) VALUES (%s, %s, %s, %s) RETURNING id",
        (kind, user_id, subject_id, Jsonb(payload or {})),
    ).fetchone()
    assert row  # noqa: S101
    return row["id"]


def claim(worker: str) -> Job | None:
    with transaction() as conn:
        row = conn.execute(
            """
            UPDATE jobs SET status = 'running', attempts = attempts + 1, stages = '[]',
                            locked_by = %(worker)s, locked_until = now() + make_interval(secs => %(lease)s)
            WHERE id = (
                SELECT id FROM jobs
                WHERE (status = 'queued' AND run_at <= now())
                   OR (status = 'running' AND locked_until < now())
                ORDER BY run_at, id
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING id, kind, user_id, subject_id, payload, attempts, max_attempts
            """,
            {"worker": worker, "lease": LEASE_SECONDS},
        ).fetchone()
    return Job(**row) if row else None


def _still_mine(conn: Conn, job: Job, worker: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM jobs WHERE id = %s AND status = 'running' AND locked_by = %s AND attempts = %s FOR UPDATE",
            (job.id, worker, job.attempts),
        ).fetchone()
        is not None
    )


def process(job: Job, worker: str) -> None:
    handler = HANDLERS.get(job.kind)
    try:
        if handler is None:
            raise PermanentError(f"No handler for {job.kind}")
        if job.attempts > job.max_attempts:
            raise PermanentError("The worker stopped before finishing.")
        finish = handler.run(job)
        with transaction() as conn:
            if not _still_mine(conn, job, worker):
                log.warning("job %s: lease lost, result dropped", job.id)
                return
            finish(conn)
            conn.execute("UPDATE jobs SET status = 'done', finished_at = now() WHERE id = %s", (job.id,))
    except Exception as exc:
        log.warning("job %s (%s) attempt %s failed: %s", job.id, job.kind, job.attempts, exc)
        retry = job.attempts < job.max_attempts and not isinstance(exc, PermanentError | NotConfigured | Refused)
        with transaction() as conn:
            if not _still_mine(conn, job, worker):
                return
            if retry:
                delay = 2**job.attempts + random.random()
                conn.execute(
                    "UPDATE jobs SET status = 'queued', run_at = now() + make_interval(secs => %s), error = %s "
                    "WHERE id = %s",
                    (delay, repr(exc)[:500], job.id),
                )
                return
            # Provider errors can carry request details, so users only see messages written for them.
            message = str(exc) if isinstance(exc, PermanentError) else "The render failed. Try again."
            if handler:
                handler.on_failure(conn, job, message)
            conn.execute(
                "UPDATE jobs SET status = 'failed', finished_at = now(), error = %s WHERE id = %s",
                (repr(exc)[:500], job.id),
            )


class Worker:
    """Runs jobs in threads. Embedded in the API locally, its own process (`fashimi worker`) when split."""

    def __init__(self, threads: int) -> None:
        self.name = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
        self._stop = threading.Event()
        self._wake = threading.Semaphore(0)
        self._threads = [threading.Thread(target=self._listen, daemon=True)] + [
            threading.Thread(target=self._loop, args=(f"{self.name}-{i}",), daemon=True) for i in range(threads)
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        for _ in self._threads:
            self._wake.release()
        for thread in self._threads:
            thread.join(timeout=5)

    def _listen(self) -> None:
        """NOTIFY makes pickup instant. The 2-second poll below only covers retries and lost connections."""
        while not self._stop.is_set():
            try:
                with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
                    conn.execute("LISTEN jobs")
                    while not self._stop.is_set():
                        for _ in conn.notifies(timeout=1, stop_after=1):
                            self._wake.release()
            except psycopg.Error:
                self._stop.wait(2)

    def _loop(self, worker: str) -> None:
        while not self._stop.is_set():
            try:
                job = claim(worker)
                if job:
                    process(job, worker)
                    continue
            except Exception:
                log.exception("worker loop error")
                self._stop.wait(1)
            self._wake.acquire(timeout=2)
