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


@dataclass
class JobState:
    job_id: str
    kind: str
    status: str = "queued"  # queued | running | done | error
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
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="dp3-job")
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
                    if old.status in ("done", "error"):
                        self._jobs.pop(old.job_id, None)

        def runner() -> None:
            job.status = "running"
            job.emit("status", {"status": "running", "message": "Iniciando...", "progress": 0})
            try:
                res = fn(job)
                with job.lock:
                    job.result = res
                    job.status = "done"
                    job.progress = 100.0
                    job.finished_at = time.time()
                job.emit("complete", {"status": "done", "progress": 100.0, "result": res, "message": "Completado"})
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

    async def stream_events(self, job_id: str):
        job = self.get(job_id)
        if not job:
            yield {"type": "error", "error": "Trabajo no encontrado"}
            return

        sub_q: queue.Queue = queue.Queue()
        with job.lock:
            history = list(job.events_history)
            already_done = job.status in ("done", "error")
            if not already_done:
                job.subscribers.append(sub_q)

        try:
            for ev in history:
                yield ev
                if ev.get("type") in ("complete", "error"):
                    return

            if already_done:
                snap = job.snapshot()
                yield {"type": "complete" if job.status == "done" else "error", **snap}
                return

            loop = asyncio.get_running_loop()
            while True:
                try:
                    ev = await loop.run_in_executor(None, sub_q.get, True, 15.0)
                    yield ev
                    if ev.get("type") in ("complete", "error"):
                        break
                except queue.Empty:
                    yield {"type": "ping", "progress": job.progress, "message": job.message}
                    if job.status in ("done", "error"):
                        snap = job.snapshot()
                        yield {"type": "complete" if job.status == "done" else "error", **snap}
                        break
        finally:
            with job.lock:
                if sub_q in job.subscribers:
                    job.subscribers.remove(sub_q)
