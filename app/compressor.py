"""
compressor.py

The compression engine: owns the job queue, runs jobs sequentially on a
background thread (so the GUI never blocks), and reports progress back
to the GUI via a callback. Also produces the final run summary.

Threading model
----------------
`CompressionEngine.start()` spawns exactly one worker thread that walks
the queue in order. All communication back to the GUI happens through
plain Python callables the GUI supplies — the GUI is responsible for
making sure those callables only touch widgets on the main thread (the
provided gui.py does this with a thread-safe queue + `after()` polling,
which is the standard safe pattern for Tkinter/CustomTkinter).
"""

import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional

from .ffmpeg import (
    EncodeSettings, FFmpegConfig, ProgressUpdate, run_compression,
    FFmpegNotFoundError,
)
from .utils import has_enough_disk_space, unique_output_path


class JobStatus(Enum):
    QUEUED = "Queued"
    PROBING = "Reading info"
    RUNNING = "Compressing"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"
    SKIPPED = "Skipped"


@dataclass
class CompressionJob:
    source_path: str
    output_dir: str
    settings: EncodeSettings
    duration_sec: float = 0.0
    output_path: str = ""
    status: JobStatus = JobStatus.QUEUED
    original_size: int = 0
    output_size: int = 0
    percent: float = 0.0
    speed: float = 0.0
    eta_sec: Optional[float] = None
    error_message: str = ""

    def display_name(self) -> str:
        return os.path.basename(self.source_path)


@dataclass
class RunSummary:
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    total_original_bytes: int = 0
    total_compressed_bytes: int = 0

    @property
    def total_saved_bytes(self) -> int:
        return max(0, self.total_original_bytes - self.total_compressed_bytes)

    @property
    def saved_percent(self) -> float:
        if self.total_original_bytes <= 0:
            return 0.0
        return (self.total_saved_bytes / self.total_original_bytes) * 100.0


class CompressionEngine:
    """
    Usage:
        engine = CompressionEngine(config)
        engine.set_callbacks(on_job_update=..., on_job_started=...,
                              on_all_done=...)
        engine.enqueue(job)
        engine.start()
        ...
        engine.cancel_current()   # cancel just the running file
        engine.cancel_all()       # stop the whole queue
    """

    def __init__(self, config: FFmpegConfig):
        self.config = config
        self.jobs: List[CompressionJob] = []
        self._thread: Optional[threading.Thread] = None
        self._stop_requested = False
        self._current_handle_container: List = [None]
        self._lock = threading.Lock()
        self._running = False

        self.on_job_update: Optional[Callable[[CompressionJob], None]] = None
        self.on_job_started: Optional[Callable[[CompressionJob], None]] = None
        self.on_all_done: Optional[Callable[[RunSummary], None]] = None
        self.on_queue_progress: Optional[Callable[[int, int], None]] = None  # (done, total)

    def set_callbacks(self, on_job_update=None, on_job_started=None,
                       on_all_done=None, on_queue_progress=None):
        if on_job_update:
            self.on_job_update = on_job_update
        if on_job_started:
            self.on_job_started = on_job_started
        if on_all_done:
            self.on_all_done = on_all_done
        if on_queue_progress:
            self.on_queue_progress = on_queue_progress

    def enqueue(self, job: CompressionJob):
        self.jobs.append(job)

    def clear_queue(self):
        if self._running:
            raise RuntimeError("Cannot clear the queue while compression is running.")
        self.jobs = []

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self):
        if self._running:
            return
        if not self.jobs:
            return
        self._stop_requested = False
        self._running = True
        self._thread = threading.Thread(target=self._run_all, daemon=True)
        self._thread.start()

    def cancel_current(self):
        """Cancel only the file currently being compressed; the queue continues."""
        handle = self._current_handle_container[0]
        if handle:
            handle.cancel()

    def cancel_all(self):
        """Stop after the current file finishes cancelling; skip the rest."""
        self._stop_requested = True
        self.cancel_current()

    # -- internal -----------------------------------------------------

    def _run_all(self):
        summary = RunSummary()
        total = len(self.jobs)

        for index, job in enumerate(self.jobs):
            if self._stop_requested:
                job.status = JobStatus.SKIPPED
                self._emit_job_update(job)
                continue

            self._current_handle_container = [None]
            self._run_single_job(job)

            if job.status == JobStatus.DONE:
                summary.succeeded += 1
                summary.total_original_bytes += job.original_size
                summary.total_compressed_bytes += job.output_size
            elif job.status == JobStatus.CANCELLED:
                summary.cancelled += 1
                if self._stop_requested:
                    # user cancelled the whole queue: mark remaining as skipped
                    pass
            elif job.status == JobStatus.FAILED:
                summary.failed += 1

            if self.on_queue_progress:
                self.on_queue_progress(index + 1, total)

        self._running = False
        if self.on_all_done:
            self.on_all_done(summary)

    def _run_single_job(self, job: CompressionJob):
        try:
            job.status = JobStatus.PROBING
            self._emit_job_update(job)

            if not self.config.is_ready():
                raise FFmpegNotFoundError("ffmpeg is not available.")

            job.original_size = os.path.getsize(job.source_path)

            os.makedirs(job.output_dir, exist_ok=True)
            if not job.output_path:
                job.output_path = unique_output_path(job.output_dir, job.source_path)

            if not has_enough_disk_space(job.output_dir, job.original_size):
                raise RuntimeError(
                    "Not enough free disk space in the selected output folder."
                )

            job.status = JobStatus.RUNNING
            self._emit_job_update(job)
            if self.on_job_started:
                self.on_job_started(job)

            def _progress_cb(update: ProgressUpdate):
                job.percent = update.percent
                job.speed = update.speed
                job.eta_sec = update.eta_sec
                # Best-effort live size read; ffmpeg flushes periodically.
                try:
                    job.output_size = os.path.getsize(job.output_path)
                except OSError:
                    pass
                self._emit_job_update(job)

            run_compression(
                self.config, job.source_path, job.output_path, job.settings,
                job.duration_sec, _progress_cb, self._current_handle_container,
            )

            job.output_size = os.path.getsize(job.output_path) if os.path.exists(job.output_path) else 0
            job.percent = 100.0
            job.status = JobStatus.DONE
            self._emit_job_update(job)

        except InterruptedError:
            job.status = JobStatus.CANCELLED
            job.error_message = "Cancelled by user."
            self._emit_job_update(job)
        except FFmpegNotFoundError as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            self._emit_job_update(job)
        except PermissionError as e:
            job.status = JobStatus.FAILED
            job.error_message = f"Permission denied: {e}"
            self._emit_job_update(job)
        except Exception as e:  # noqa: BLE001 - surface any failure, keep queue alive
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            self._emit_job_update(job)

    def _emit_job_update(self, job: CompressionJob):
        if self.on_job_update:
            self.on_job_update(job)
