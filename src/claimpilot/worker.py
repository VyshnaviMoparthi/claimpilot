"""Claim-processing worker. Run one or many:  python -m claimpilot.worker

Each worker takes queued jobs (safely, with SKIP LOCKED), runs the agent graph, and records the result.
Scale by starting more processes. Stops cleanly on SIGTERM/SIGINT (finishes the current claim first).
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import threading
import time
from pathlib import Path

from . import jobs
from .config import settings
from .runner import ClaimBusy, run_claim

log = logging.getLogger("claimpilot.worker")
HEARTBEAT = Path(os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/claimpilot-worker.heartbeat"))


def _heartbeat(stop: threading.Event) -> None:
    """Liveness for Docker/Kubernetes: the healthcheck fails if this file goes stale."""
    while not stop.is_set():
        HEARTBEAT.write_text(str(time.time()))
        stop.wait(10)


class Worker:
    def __init__(self, worker_id: str | None = None):
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.stopping = False

    def stop(self, *_):
        log.info("worker %s stopping after current job", self.worker_id)
        self.stopping = True

    def run_once(self) -> dict | None:
        """Process at most one job. Returns the job (with outcome) or None if the queue is empty."""
        job = jobs.take_next(self.worker_id)
        if not job:
            return None
        log.info("job %s: processing %s (attempt %s)", job["job_id"], job["claim_id"], job["attempts"])
        try:
            state = run_claim(job["claim_id"])
            result = state.get("status") or "completed"
            jobs.complete(job["job_id"], result)
            return job | {"outcome": result}
        except ClaimBusy as e:                      # not a transient error: don't retry
            jobs.fail(job, str(e), retryable=False)
            return job | {"outcome": "failed", "error": str(e)}
        except Exception as e:  # noqa: BLE001 - LLM outages, DB blips: retry with backoff
            log.exception("job %s failed", job["job_id"])
            status = jobs.fail(job, f"{type(e).__name__}: {e}")
            return job | {"outcome": status, "error": str(e)}

    def run_forever(self, install_signals: bool = True) -> None:
        if install_signals:            # only possible in the main thread (not when embedded in the API)
            signal.signal(signal.SIGTERM, self.stop)
            signal.signal(signal.SIGINT, self.stop)
        log.info("worker %s started", self.worker_id)
        beat_stop = threading.Event()
        threading.Thread(target=_heartbeat, args=(beat_stop,), daemon=True).start()
        last_reap = 0.0
        while not self.stopping:
            if time.monotonic() - last_reap > 60:
                if n := jobs.requeue_stuck():
                    log.warning("re-queued %s stuck jobs", n)
                last_reap = time.monotonic()
            if self.run_once() is None:
                time.sleep(settings.worker_poll_seconds)
        beat_stop.set()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="process the queue until empty, then exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    w = Worker()
    if a.once:
        while w.run_once():
            pass
    else:
        w.run_forever()


if __name__ == "__main__":
    main()
