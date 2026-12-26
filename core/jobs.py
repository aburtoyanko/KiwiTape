"""Gestor de trabajos asíncronos con cola de eventos SSE en memoria."""

from __future__ import annotations

import asyncio
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


class JobCancelledError(Exception):
    """Excepción controlada cuando el usuario cancela o reinicia una tarea activa."""


@dataclass
class JobState:
    job_id: str
    kind: str
    status: str = "queued"  # queued | running | done | error | cancelled
    progress: float = 0.0
    current: int = 0
    total: int = 0
    message: str = "En cola..."
    result: Any = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    events_history: List[Dict[str, Any]] = field(default_factory=list)
    subscribers: List[queue.Queue] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def cancel(self) -> None:
        self.cancel_event.set()

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelledError("Operación cancelada por el usuario.")

    def emit(self, event_type: str, payload: Dict[str, Any]) -> None:
        event = {"type": event_type, "timestamp": time.time(), **payload}
        with self.lock:
            if "progress" in payload and payload["progress"] is not None:
                self.progress = float(payload["progress"])
            if "current" in payload and payload["current"] is not None:
                self.current = int(payload["current"])
            if "total" in payload and payload["total"] is not None:
                self.total = int(payload["total"])
            if "message" in payload and payload["message"] is not None:
                self.message = str(payload["message"])
            self.events_history.append(event)
            # Evitar crecimiento ilimitado en memoria para descargas muy largas
            if len(self.events_history) > 500:
                self.events_history = self.events_history[-300:]
            for sub in list(self.subscribers):
                try:
                    sub.put_nowait(event)
                except Exception:
                    pass

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "job_id": self.job_id,
                "kind": self.kind,
                "status": self.status,
                "progress": round(self.progress, 1),
                "current": self.current,
                "total": self.total,
                "message": self.message,
                "result": self.result,
                "error": self.error,
                "created_at": self.created_at,
                "finished_at": self.finished_at,
            }


class JobManager:
    def __init__(self, max_workers: int = 3) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="kiwitape-job")
        self._jobs: Dict[str, JobState] = {}
        self._lock = threading.Lock()

    def create_and_run(self, kind: str, fn: Callable[[JobState], Any]) -> JobState:
        job_id = uuid.uuid4().hex[:12]
        job = JobState(job_id=job_id, kind=kind)
        with self._lock:
            self._jobs[job_id] = job
            # Limpieza básica de jobs antiguos si superan 40
            if len(self._jobs) > 40:
                oldest = sorted(self._jobs.values(), key=lambda j: j.created_at)[:-25]
                for old in oldest:
                    if old.status in ("done", "error", "cancelled"):
                        self._jobs.pop(old.job_id, None)

        def runner() -> None:
            job.status = "running"
            job.emit("status", {"status": "running", "message": "Iniciando...", "progress": 0})
            try:
                job.check_cancelled()
                res = fn(job)
                if job.is_cancelled():
                    raise JobCancelledError("Operación cancelada por el usuario.")
                with job.lock:
                    job.result = res
                    job.status = "done"
                    job.progress = 100.0
                    job.finished_at = time.time()
                job.emit("complete", {"status": "done", "progress": 100.0, "result": res, "message": "Completado"})
            except JobCancelledError as exc:
                with job.lock:
                    job.error = str(exc)
                    job.status = "cancelled"
                    job.finished_at = time.time()
                job.emit("cancelled", {"status": "cancelled", "message": str(exc)})
            except Exception as exc:
                with job.lock:
                    job.error = str(exc)
                    job.status = "error"
                    job.finished_at = time.time()
                job.emit("error", {"status": "error", "error": str(exc), "message": f"Error: {exc}"})

        self._executor.submit(runner)
        return job

    def get(self, job_id: str) -> Optional[JobState]:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        job = self.get(job_id)
        if not job:
            return False
        job.cancel()
        if job.status in ("queued", "running"):
            job.emit("cancelled", {"status": "cancelled", "message": "Operación cancelada por el usuario."})
        return True

    def reset_all(self) -> int:
        """Cancela todos los trabajos activos y limpia el historial en memoria."""
        cancelled_count = 0
        with self._lock:
            current_jobs = list(self._jobs.values())
            for j in current_jobs:
                if j.status in ("queued", "running"):
                    j.cancel()
                    cancelled_count += 1
                    j.emit("cancelled", {"status": "cancelled", "message": "Sesión reiniciada por el usuario."})
            self._jobs.clear()
        return cancelled_count

    async def stream_events(self, job_id: str):
        job = self.get(job_id)
        if not job:
            yield {"type": "error", "error": "Trabajo no encontrado"}
            return

        sub_q: queue.Queue = queue.Queue()
        with job.lock:
            history = list(job.events_history)
            already_done = job.status in ("done", "error", "cancelled")
            if not already_done:
                job.subscribers.append(sub_q)

        try:
            for ev in history:
                yield ev
                if ev.get("type") in ("complete", "error", "cancelled"):
                    return

            if already_done:
                snap = job.snapshot()
                ev_type = "complete" if job.status == "done" else ("cancelled" if job.status == "cancelled" else "error")
                yield {"type": ev_type, **snap}
                return

            loop = asyncio.get_running_loop()
            while True:
                try:
                    ev = await loop.run_in_executor(None, sub_q.get, True, 15.0)
                    yield ev
                    if ev.get("type") in ("complete", "error", "cancelled"):
                        break
                except queue.Empty:
                    yield {"type": "ping", "progress": job.progress, "message": job.message}
                    if job.status in ("done", "error", "cancelled"):
                        snap = job.snapshot()
                        ev_type = "complete" if job.status == "done" else ("cancelled" if job.status == "cancelled" else "error")
                        yield {"type": ev_type, **snap}
                        break
        finally:
            with job.lock:
                if sub_q in job.subscribers:
                    job.subscribers.remove(sub_q)
