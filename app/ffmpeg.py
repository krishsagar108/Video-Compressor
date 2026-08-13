"""
ffmpeg.py

Everything that talks to the ffmpeg / ffprobe binaries:

  - locating the executables (and letting the user override the path)
  - detecting available hardware encoders (NVENC / QSV / AMF / VideoToolbox)
  - building the actual ffmpeg argument list for a compression job
  - running ffmpeg as a subprocess and yielding progress updates parsed
    from its machine-readable `-progress pipe:1` output

No video data is ever read into Python — ffmpeg does all decoding and
encoding itself, we just launch it and read small text progress lines
from its stdout pipe.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import platform
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


# ---------------------------------------------------------------------------
# OPTIONAL: hardcode your FFmpeg location here.
#
# If you'd rather not use the "Locate FFmpeg..." dialog (or the app is
# having trouble finding it automatically), paste the full path to your
# ffmpeg executable below. Leave it as "" to use auto-detection / the
# saved config / the dialog as normal.
#
# Windows example:
#   HARDCODED_FFMPEG_PATH = r"C:\ffmpeg\bin\ffmpeg.exe"
# macOS/Linux example:
#   HARDCODED_FFMPEG_PATH = "/usr/local/bin/ffmpeg"
#
# ffprobe is assumed to sit in the SAME folder as ffmpeg (this is true
# for every standard FFmpeg build/installer).
# ---------------------------------------------------------------------------
HARDCODED_FFMPEG_PATH = r""


# On Windows, prevent console windows from popping up when we spawn
# ffmpeg/ffprobe from a GUI app.
if sys.platform == "win32":
    _CREATIONFLAGS = subprocess.CREATE_NO_WINDOW
else:
    _CREATIONFLAGS = 0


class FFmpegNotFoundError(Exception):
    pass


class FFmpegConfig:
    """
    Holds the resolved paths to ffmpeg / ffprobe. Can be overridden by the
    user from the GUI (Settings -> Locate FFmpeg) if the binaries are not
    on PATH.

    Resolution order:
        1. A copy of ffmpeg BUNDLED alongside a packaged .exe/.app (see
           _find_bundled_binary) - this is what lets you hand the app to
           someone else with zero setup on their end.
        2. HARDCODED_FFMPEG_PATH above, if set.
        3. A previously-saved manual location (see _config_file_path) -
           the user only has to use "Locate FFmpeg..." once.
        4. Auto-detection (PATH + common per-OS install locations).
    """

    def __init__(self):
        self.ffmpeg_path: Optional[str] = None
        self.ffprobe_path: Optional[str] = None

        # 1. A copy bundled next to a packaged executable (see
        # PACKAGING.md / README "Bundling FFmpeg" section).
        bundled_ffmpeg = self._find_bundled_binary("ffmpeg")
        bundled_ffprobe = self._find_bundled_binary("ffprobe")
        if self._paths_still_valid(bundled_ffmpeg, bundled_ffprobe):
            self.ffmpeg_path, self.ffprobe_path = bundled_ffmpeg, bundled_ffprobe
            return

        # 2. Hardcoded path in this file, if the user set one.
        if HARDCODED_FFMPEG_PATH:
            exe_suffix = ".exe" if sys.platform == "win32" else ""
            ffmpeg_candidate = HARDCODED_FFMPEG_PATH
            ffprobe_candidate = os.path.join(
                os.path.dirname(HARDCODED_FFMPEG_PATH), "ffprobe" + exe_suffix)
            if self._paths_still_valid(ffmpeg_candidate, ffprobe_candidate):
                self.ffmpeg_path, self.ffprobe_path = ffmpeg_candidate, ffprobe_candidate
                return
            else:
                print(f"Warning: HARDCODED_FFMPEG_PATH is set but invalid "
                      f"(checked '{ffmpeg_candidate}' and '{ffprobe_candidate}'). "
                      f"Falling back to auto-detection.")

        # 3. Try a previously-saved manual location next.
        saved = self._load_saved_paths()
        if saved and self._paths_still_valid(*saved):
            self.ffmpeg_path, self.ffprobe_path = saved
        else:
            # 4. Fall back to auto-detection (PATH + common install dirs).
            self.ffmpeg_path = self._find_binary("ffmpeg")
            self.ffprobe_path = self._find_binary("ffprobe")

    # -- persistence ----------------------------------------------------

    @staticmethod
    def _config_file_path() -> str:
        """
        Where the remembered ffmpeg location is stored. Uses the standard
        per-user config location on each OS so it survives app updates/
        reinstalls of the app itself:
            Windows: %APPDATA%\\LectureCompressor\\config.json
            macOS:   ~/Library/Application Support/LectureCompressor/config.json
            Linux:   ~/.config/LectureCompressor/config.json
        """
        if sys.platform == "win32":
            base = os.environ.get("APPDATA") or os.path.expanduser("~")
        elif sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        return os.path.join(base, "LectureCompressor", "config.json")

    @staticmethod
    def _paths_still_valid(ffmpeg_path: str, ffprobe_path: str) -> bool:
        return bool(ffmpeg_path and ffprobe_path
                     and os.path.isfile(ffmpeg_path) and os.path.isfile(ffprobe_path))

    def _load_saved_paths(self):
        path = self._config_file_path()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            ffmpeg_path = data.get("ffmpeg_path")
            ffprobe_path = data.get("ffprobe_path")
            if ffmpeg_path and ffprobe_path:
                return ffmpeg_path, ffprobe_path
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        return None

    def _save_paths(self) -> None:
        """Best-effort save; a failure here should never break the app."""
        path = self._config_file_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "ffmpeg_path": self.ffmpeg_path,
                    "ffprobe_path": self.ffprobe_path,
                }, f, indent=2)
        except OSError:
            pass

    def forget_saved_path(self) -> None:
        """Delete the remembered location, e.g. if the user wants to re-detect."""
        try:
            os.remove(self._config_file_path())
        except OSError:
            pass

    # -- resolution -------------------------------------------------------

    @staticmethod
    def _find_bundled_binary(name: str) -> Optional[str]:
        """
        Looks for a copy of ffmpeg/ffprobe shipped inside a PyInstaller-
        packaged build of this app, in a folder named 'ffmpeg_bin' (see
        the README's "Bundling FFmpeg into the .exe" section for how it
        gets there). Returns None when running as a normal .py script
        (not packaged) - in that case bundling doesn't apply and we fall
        through to the other resolution steps.

        Checks two locations, covering both PyInstaller modes:
          --onefile: files are unpacked to a temp dir at sys._MEIPASS
          --onedir:  files sit right next to the .exe/.app itself
        """
        if not getattr(sys, "frozen", False):
            return None  # not a packaged build - nothing to find here

        exe_name = name + (".exe" if sys.platform == "win32" else "")
        search_roots = []

        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            search_roots.append(meipass)

        search_roots.append(os.path.dirname(sys.executable))

        for root in search_roots:
            candidate = os.path.join(root, "ffmpeg_bin", exe_name)
            if os.path.isfile(candidate):
                return candidate
        return None

    @staticmethod
    def _find_binary(name: str) -> Optional[str]:
        # 1. Already on PATH?
        found = shutil.which(name)
        if found:
            return found

        exe_name = name + (".exe" if sys.platform == "win32" else "")

        # 2. Common install locations per OS.
        candidates = []
        if sys.platform == "win32":
            candidates += [
                os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                              "ffmpeg", "bin", exe_name),
                os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                              "ffmpeg", "bin", exe_name),
                os.path.join(r"C:\ffmpeg", "bin", exe_name),
            ]
        elif sys.platform == "darwin":
            candidates += [
                f"/opt/homebrew/bin/{name}",   # Apple Silicon Homebrew
                f"/usr/local/bin/{name}",      # Intel Homebrew
                f"/opt/local/bin/{name}",      # MacPorts
            ]
        else:
            candidates += [f"/usr/bin/{name}", f"/usr/local/bin/{name}"]

        for c in candidates:
            if os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    def is_ready(self) -> bool:
        return bool(self.ffmpeg_path and self.ffprobe_path)

    def set_manual_path(self, ffmpeg_dir_or_file: str) -> bool:
        """
        Accepts either a folder containing ffmpeg/ffprobe, or a direct path
        to the ffmpeg executable (ffprobe is assumed to sit next to it).
        Returns True if both binaries were resolved successfully.
        """
        exe_suffix = ".exe" if sys.platform == "win32" else ""
        if os.path.isdir(ffmpeg_dir_or_file):
            folder = ffmpeg_dir_or_file
            ffmpeg_candidate = os.path.join(folder, "ffmpeg" + exe_suffix)
            ffprobe_candidate = os.path.join(folder, "ffprobe" + exe_suffix)
        else:
            ffmpeg_candidate = ffmpeg_dir_or_file
            folder = os.path.dirname(ffmpeg_dir_or_file)
            ffprobe_candidate = os.path.join(folder, "ffprobe" + exe_suffix)

        if os.path.isfile(ffmpeg_candidate) and os.path.isfile(ffprobe_candidate):
            self.ffmpeg_path = ffmpeg_candidate
            self.ffprobe_path = ffprobe_candidate
            self._save_paths()
            return True
        return False

    @staticmethod
    def install_instructions() -> str:
        system = platform.system()
        if system == "Windows":
            return (
                "FFmpeg was not found on your system.\n\n"
                "Install it with winget (recommended):\n"
                "  winget install --id=Gyan.FFmpeg -e\n\n"
                "Or with Chocolatey:\n"
                "  choco install ffmpeg\n\n"
                "Or manually:\n"
                "  1. Download a build from https://www.gyan.dev/ffmpeg/builds/\n"
                "  2. Extract it, e.g. to C:\\ffmpeg\n"
                "  3. Add C:\\ffmpeg\\bin to your PATH environment variable\n"
                "  4. Restart this application\n\n"
                "Alternatively, open Settings in this app and point it "
                "directly at your ffmpeg.exe."
            )
        if system == "Darwin":
            return (
                "FFmpeg was not found on your system.\n\n"
                "Install it with Homebrew (recommended):\n"
                "  brew install ffmpeg\n\n"
                "If you don't have Homebrew: https://brew.sh\n\n"
                "Alternatively, open Settings in this app and point it "
                "directly at your ffmpeg binary."
            )
        return (
            "FFmpeg was not found on your system.\n\n"
            "Debian/Ubuntu:  sudo apt install ffmpeg\n"
            "Fedora:         sudo dnf install ffmpeg\n"
            "Arch:           sudo pacman -S ffmpeg\n\n"
            "Alternatively, open Settings in this app and point it "
            "directly at your ffmpeg binary."
        )


@dataclass
class VideoInfo:
    duration_sec: float
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str
    bitrate_kbps: Optional[int]
    file_size_bytes: int


def probe_video(config: FFmpegConfig, path: str) -> VideoInfo:
    """Run ffprobe and parse the JSON result into a VideoInfo object."""
    if not config.is_ready():
        raise FFmpegNotFoundError("ffprobe is not available.")

    cmd = [
        config.ffprobe_path,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30,
            creationflags=_CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Timed out reading video info for: {path}")
    except OSError as e:
        raise RuntimeError(f"Could not run ffprobe: {e}")

    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError(
            f"Could not read video info (invalid or unsupported file?)\n{result.stderr.strip()}"
        )

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise RuntimeError("Could not parse ffprobe output.")

    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if video_stream is None:
        raise RuntimeError("No video stream found in this file.")

    duration = float(fmt.get("duration") or video_stream.get("duration") or 0.0)

    fps = 0.0
    rate_str = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
    if rate_str and rate_str != "0/0":
        try:
            num, den = rate_str.split("/")
            den = float(den)
            fps = float(num) / den if den else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0

    bitrate = fmt.get("bit_rate")
    bitrate_kbps = int(int(bitrate) / 1000) if bitrate else None

    try:
        file_size = os.path.getsize(path)
    except OSError:
        file_size = int(fmt.get("size") or 0)

    return VideoInfo(
        duration_sec=duration,
        width=int(video_stream.get("width") or 0),
        height=int(video_stream.get("height") or 0),
        fps=round(fps, 2),
        video_codec=video_stream.get("codec_name", "unknown"),
        audio_codec=audio_stream.get("codec_name", "none") if audio_stream else "none",
        bitrate_kbps=bitrate_kbps,
        file_size_bytes=file_size,
    )


# --------------------------------------------------------------------------
# Hardware encoder detection
# --------------------------------------------------------------------------

# Maps a friendly name to the ffmpeg encoder name, per software codec family.
HW_ENCODER_CANDIDATES = {
    "h264": [
        ("NVIDIA NVENC", "h264_nvenc"),
        ("Intel Quick Sync", "h264_qsv"),
        ("AMD AMF", "h264_amf"),
        ("Apple VideoToolbox", "h264_videotoolbox"),
    ],
    "h265": [
        ("NVIDIA NVENC", "hevc_nvenc"),
        ("Intel Quick Sync", "hevc_qsv"),
        ("AMD AMF", "hevc_amf"),
        ("Apple VideoToolbox", "hevc_videotoolbox"),
    ],
}

SOFTWARE_ENCODERS = {"h264": "libx264", "h265": "libx265"}


def list_available_encoders(config: FFmpegConfig) -> List[str]:
    """Return the raw list of encoder names ffmpeg reports as available."""
    if not config.is_ready():
        return []
    try:
        result = subprocess.run(
            [config.ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=15,
            creationflags=_CREATIONFLAGS,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []

    names = []
    for line in result.stdout.splitlines():
        # Lines look like: " V..... h264_nvenc  NVIDIA NVENC H.264 encoder"
        m = re.match(r"\s*[VAS.]{6}\s+(\S+)\s+", line)
        if m:
            names.append(m.group(1))
    return names


def detect_hardware_encoders(config: FFmpegConfig) -> Dict[str, Dict[str, str]]:
    """
    Returns e.g.:
        {
          "h264": {"NVIDIA NVENC": "h264_nvenc"},
          "h265": {"NVIDIA NVENC": "hevc_nvenc"},
        }
    Only encoders that ffmpeg actually reports as compiled-in are included.
    This does not guarantee the hardware itself is present/working (a
    software fallback is always used if the encoder fails at runtime).
    """
    available = set(list_available_encoders(config))
    result: Dict[str, Dict[str, str]] = {"h264": {}, "h265": {}}
    for codec_family, candidates in HW_ENCODER_CANDIDATES.items():
        for friendly_name, encoder_name in candidates:
            if encoder_name in available:
                result[codec_family][friendly_name] = encoder_name
    return result


# --------------------------------------------------------------------------
# Command building
# --------------------------------------------------------------------------

@dataclass
class EncodeSettings:
    codec: str                     # "h264" or "h265"
    crf: int
    encode_speed: str              # "medium", "fast", ... (software encoders)
    audio_bitrate_kbps: int
    resolution: str                # "source", "1080", "720", "480"
    fps: Optional[float]           # None = keep source fps
    hw_encoder: Optional[str]      # None = software (libx264/libx265)


def _scale_filter(resolution: str) -> Optional[str]:
    if resolution == "source":
        return None
    target_h = {"1080": 1080, "720": 720, "480": 480}.get(resolution)
    if not target_h:
        return None
    # Scale down only, preserve aspect ratio, keep dimensions even
    # (required by most encoders).
    return f"scale=-2:'min({target_h},ih)'"


def build_ffmpeg_command(config: FFmpegConfig, source_path: str, output_path: str,
                          settings: EncodeSettings) -> List[str]:
    cmd = [config.ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error",
           "-i", source_path]

    filters = []
    scale = _scale_filter(settings.resolution)
    if scale:
        filters.append(scale)

    if filters:
        cmd += ["-vf", ",".join(filters)]

    if settings.fps:
        cmd += ["-r", str(settings.fps)]

    software_encoder = SOFTWARE_ENCODERS[settings.codec]

    if settings.hw_encoder:
        cmd += ["-c:v", settings.hw_encoder]
        # Hardware encoders use their own quality knobs. We approximate a
        # CRF-like target for the common vendors so presets stay meaningful.
        if "nvenc" in settings.hw_encoder:
            cmd += ["-rc", "vbr", "-cq", str(settings.crf), "-b:v", "0"]
        elif "qsv" in settings.hw_encoder:
            cmd += ["-global_quality", str(settings.crf), "-look_ahead", "1"]
        elif "amf" in settings.hw_encoder:
            cmd += ["-rc", "cqp", "-qp_i", str(settings.crf), "-qp_p", str(settings.crf)]
        elif "videotoolbox" in settings.hw_encoder:
            # VideoToolbox doesn't support CRF; approximate via bitrate cap
            # based on resolution instead (handled by -q:v where supported).
            cmd += ["-q:v", str(max(1, min(100, 100 - settings.crf * 2)))]
    else:
        cmd += ["-c:v", software_encoder]
        cmd += ["-crf", str(settings.crf)]
        cmd += ["-preset", settings.encode_speed]

    # Compatibility: keep 8-bit 4:2:0 output and a widely-supported pixel
    # format so files play everywhere (phones, browsers, media players).
    cmd += ["-pix_fmt", "yuv420p"]

    # Audio: re-encode to AAC at the requested bitrate. This is small and
    # keeps speech intelligible while saving space vs. copying lossless/
    # high-bitrate source audio.
    cmd += ["-c:a", "aac", "-b:a", f"{settings.audio_bitrate_kbps}k"]

    # Faster start for streaming/scrubbing playback.
    cmd += ["-movflags", "+faststart"]

    # Machine-readable progress on stdout, no other stats/noise.
    cmd += ["-progress", "pipe:1", "-nostats"]

    cmd += [output_path]
    return cmd


# --------------------------------------------------------------------------
# Running ffmpeg with progress
# --------------------------------------------------------------------------

@dataclass
class ProgressUpdate:
    out_time_sec: float
    speed: float                 # e.g. 1.5x
    fps: float
    frame: int
    percent: float                # 0-100, based on duration
    eta_sec: Optional[float]
    finished: bool = False


class FFmpegProcessHandle:
    """Wraps a running ffmpeg subprocess so it can be cancelled cleanly."""

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        if self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass

    @property
    def cancelled(self) -> bool:
        return self._cancelled


def run_compression(config: FFmpegConfig, source_path: str, output_path: str,
                     settings: EncodeSettings, duration_sec: float,
                     on_progress: Callable[[ProgressUpdate], None],
                     handle_container: List[Optional[FFmpegProcessHandle]]) -> None:
    """
    Runs ffmpeg for a single file, parsing `-progress pipe:1` output and
    invoking on_progress() as updates arrive. Raises RuntimeError on
    failure (non-zero exit that wasn't a user cancellation).

    `handle_container` is a 1-element list used as an out-parameter so the
    caller (running this in a worker thread) can store the process handle
    and cancel it from the GUI thread.
    """
    if not config.is_ready():
        raise FFmpegNotFoundError("ffmpeg is not available.")

    cmd = build_ffmpeg_command(config, source_path, output_path, settings)

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            creationflags=_CREATIONFLAGS,
        )
    except OSError as e:
        raise RuntimeError(f"Failed to start ffmpeg: {e}")

    handle = FFmpegProcessHandle(process)
    handle_container[0] = handle

    progress_data = {}
    start_time = None
    import time as _time
    start_time = _time.time()

    stderr_tail: List[str] = []

    def _read_stderr():
        try:
            for line in process.stderr:
                stderr_tail.append(line.strip())
                if len(stderr_tail) > 40:
                    stderr_tail.pop(0)
        except Exception:
            pass

    import threading
    stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
    stderr_thread.start()

    try:
        for raw_line in process.stdout:
            line = raw_line.strip()
            if not line or "=" not in line:
                continue
            key, _, value = line.partition("=")
            progress_data[key] = value

            if key == "progress":
                # A full status block just completed ("continue" or "end").
                out_time_us = progress_data.get("out_time_us") or progress_data.get("out_time_ms")
                try:
                    out_time_sec = float(out_time_us) / 1_000_000.0 if out_time_us else 0.0
                except ValueError:
                    out_time_sec = 0.0

                speed_str = progress_data.get("speed", "0x").rstrip("x")
                try:
                    speed = float(speed_str) if speed_str.strip() else 0.0
                except ValueError:
                    speed = 0.0

                try:
                    fps_val = float(progress_data.get("fps", 0) or 0)
                except ValueError:
                    fps_val = 0.0

                try:
                    frame_val = int(progress_data.get("frame", 0) or 0)
                except ValueError:
                    frame_val = 0

                percent = 0.0
                eta = None
                if duration_sec > 0:
                    percent = max(0.0, min(100.0, (out_time_sec / duration_sec) * 100.0))
                    if speed > 0:
                        remaining_media_sec = max(0.0, duration_sec - out_time_sec)
                        eta = remaining_media_sec / speed

                finished = value == "end"
                on_progress(ProgressUpdate(
                    out_time_sec=out_time_sec,
                    speed=speed,
                    fps=fps_val,
                    frame=frame_val,
                    percent=100.0 if finished else percent,
                    eta_sec=0.0 if finished else eta,
                    finished=finished,
                ))
                progress_data = {}

            if handle.cancelled:
                break
    finally:
        try:
            process.stdout.close()
        except Exception:
            pass
        if process.poll() is None:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # terminate() didn't do it in time (e.g. hung on a slow
                # hardware encoder) - force kill so we never hang the
                # worker thread or leak a zombie ffmpeg process.
                try:
                    process.kill()
                    process.wait(timeout=5)
                except Exception:
                    pass
        stderr_thread.join(timeout=2)

    if handle.cancelled:
        # Clean up a partially-written output file on cancel.
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except OSError:
            pass
        raise InterruptedError("Cancelled by user.")

    if process.returncode != 0:
        tail = "\n".join(stderr_tail[-15:])
        raise RuntimeError(f"ffmpeg exited with code {process.returncode}.\n{tail}")
