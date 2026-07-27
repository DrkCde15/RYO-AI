from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)


class WorkflowScheduler:
    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._running = False
        self._thread: threading.Thread | None = None

    def schedule(self, job_id: str, interval_seconds: int,
                 callback: Callable[[], None],
                 name: str = "") -> None:
        self._jobs[job_id] = {
            "interval": interval_seconds,
            "callback": callback,
            "name": name or job_id,
            "last_run": 0.0,
        }
        logger.info("Scheduled job %s every %ds", name or job_id, interval_seconds)

    def remove(self, job_id: str) -> None:
        self._jobs.pop(job_id, None)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("Workflow scheduler started with %d job(s)", len(self._jobs))

    def stop(self) -> None:
        self._running = False

    def _loop(self) -> None:
        while self._running:
            now = time.monotonic()
            for job_id, job in list(self._jobs.items()):
                if now - job["last_run"] >= job["interval"]:
                    try:
                        job["callback"]()
                        job["last_run"] = now
                    except Exception as e:
                        logger.error("Scheduled job %s failed: %s", job["name"], e)
            time.sleep(1)

    def list_jobs(self) -> list[dict[str, Any]]:
        return [
            {"id": jid, "name": j["name"], "interval": j["interval"]}
            for jid, j in self._jobs.items()
        ]
