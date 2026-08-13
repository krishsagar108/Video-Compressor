"""
utils.py

Small, dependency-free helper functions shared across the app:
size/time formatting, safe output-path generation, disk space checks,
and video-file detection.
"""

import os
import shutil
import time

# Extensions we treat as "video files" when browsing / drag-and-dropping.
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm",
    ".m4v", ".mpg", ".mpeg", ".ts", ".3gp",
}


def is_video_file(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in VIDEO_EXTENSIONS


def format_size(num_bytes) -> str:
    """Human readable file size, e.g. 1234567 -> '1.18 GB'."""
    if num_bytes is None:
        return "—"
    try:
        num_bytes = float(num_bytes)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num_bytes < 1024.0:
            return f"{num_bytes:.2f} {unit}" if unit != "B" else f"{int(num_bytes)} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.2f} PB"


def format_time(seconds) -> str:
    """Human readable duration, e.g. 125 -> '2m 05s'."""
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def format_percent(value) -> str:
    if value is None:
        return "—"
    return f"{value:.0f}%"


def compression_ratio(original: int, compressed: int):
    """Percent reduction. Returns None if inputs are invalid."""
    if not original or original <= 0:
        return None
    if compressed is None:
        return None
    return max(0.0, (1 - (compressed / original)) * 100.0)


def unique_output_path(output_dir: str, source_path: str, suffix: str = "_compressed",
                        ext: str = ".mp4") -> str:
    """
    Build a safe output path such as:
        <output_dir>/<source_name>_compressed.mp4
    If a file with that name already exists, append (1), (2), etc.
    This guarantees the original file is never overwritten.
    """
    base_name = os.path.splitext(os.path.basename(source_path))[0]
    candidate = os.path.join(output_dir, f"{base_name}{suffix}{ext}")
    if not os.path.exists(candidate):
        return candidate

    counter = 1
    while True:
        candidate = os.path.join(output_dir, f"{base_name}{suffix} ({counter}){ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def free_disk_space_bytes(path: str) -> int:
    """Free space on the drive that `path` lives (or will live) on."""
    check_path = path if os.path.exists(path) else os.path.dirname(path) or "."
    try:
        usage = shutil.disk_usage(check_path)
        return usage.free
    except OSError:
        return -1


def has_enough_disk_space(output_dir: str, source_size_bytes: int,
                           safety_margin: float = 1.1) -> bool:
    """
    Rough pre-flight check. We don't know the exact compressed size ahead
    of time, so we conservatively require free space >= a fraction of the
    source size plus a small safety margin. This mainly guards against
    starting a job that will obviously fail with "no space left".
    """
    free = free_disk_space_bytes(output_dir)
    if free < 0:
        return True  # couldn't determine — don't block the user
    required = max(source_size_bytes * 0.05, 50 * 1024 * 1024) * safety_margin
    return free > required


def timestamp() -> float:
    return time.time()


def quote_path(path: str) -> str:
    """
    Return a path suitable for embedding into a single shell-style string
    for logging/display purposes. Actual subprocess calls in this project
    always pass argument lists (never shell=True), so real quoting for
    execution is not needed — this is purely for readable log/preview text.
    """
    if " " in path or '"' in path:
        return f'"{path}"'
    return path
