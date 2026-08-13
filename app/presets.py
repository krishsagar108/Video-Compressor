"""
presets.py

Defines the compression presets used by Lecture Compressor.

Each preset controls:
  - CRF (Constant Rate Factor) per codec  -> quality/size tradeoff
  - encoder "preset" speed (x264/x265)    -> encoding speed vs efficiency
  - audio bitrate
  - a human readable description shown in the GUI

Presets are intentionally conservative about resolution: none of the
built-in presets downscale the video. Lecture material (slide text,
handwriting, code) becomes hard to read if resolution is reduced, so
resolution changes are only ever applied if the user explicitly picks
a target resolution in the Advanced Settings panel.
"""

from dataclasses import dataclass, field
from typing import Dict


@dataclass
class Preset:
    key: str
    label: str
    description: str
    crf_h264: int
    crf_h265: int
    encode_speed: str          # x264/x265 "-preset" value
    audio_bitrate_kbps: int
    downscale: bool = False    # built-in presets never downscale


# CRF guide (lower = higher quality, bigger file):
#   x264 "visually lossless" ~ 16-18, "very good" ~ 20-23, "acceptable" ~ 26-30
#   x265 achieves similar perceptual quality at roughly CRF+2 to CRF+4 vs x264
PRESETS: Dict[str, Preset] = {
    "very_high": Preset(
        key="very_high",
        label="Very High Quality",
        description=(
            "Minimal compression. Excellent quality, close to source. "
            "Best when disk space isn't a concern or the lecture has fine "
            "detail (dense equations, small code text)."
        ),
        crf_h264=18,
        crf_h265=20,
        encode_speed="slow",
        audio_bitrate_kbps=192,
    ),
    "high": Preset(
        key="high",
        label="High Quality",
        description=(
            "Light compression with very little visible quality loss. "
            "Good middle ground if you want extra safety margin on text "
            "sharpness."
        ),
        crf_h264=21,
        crf_h265=23,
        encode_speed="medium",
        audio_bitrate_kbps=160,
    ),
    "balanced": Preset(
        key="balanced",
        label="Balanced",
        description=(
            "Recommended for most lectures. Substantial size reduction "
            "while keeping slide text, whiteboard writing and speech "
            "clear. This is the default."
        ),
        crf_h264=23,
        crf_h265=26,
        encode_speed="medium",
        audio_bitrate_kbps=128,
    ),
    "small": Preset(
        key="small",
        label="Small Size",
        description=(
            "Noticeably smaller files with a small, usually acceptable "
            "drop in quality. Fine for talking-head or low-motion "
            "screen-capture lectures."
        ),
        crf_h264=27,
        crf_h265=30,
        encode_speed="medium",
        audio_bitrate_kbps=112,
    ),
    "very_small": Preset(
        key="very_small",
        label="Very Small",
        description=(
            "Maximum storage savings. Some blockiness / softness may "
            "appear on fast motion or busy slides. Use when storage is "
            "tight and content is mostly static screen capture."
        ),
        crf_h264=31,
        crf_h265=34,
        encode_speed="fast",
        audio_bitrate_kbps=96,
    ),
}

DEFAULT_PRESET_KEY = "balanced"

# Order to display presets in the GUI dropdown.
PRESET_ORDER = ["very_high", "high", "balanced", "small", "very_small"]


def get_preset(key: str) -> Preset:
    return PRESETS.get(key, PRESETS[DEFAULT_PRESET_KEY])


# Codec choices offered in the UI.
CODEC_CHOICES = {
    "h264": "H.264 (best compatibility)",
    "h265": "H.265 / HEVC (smaller files, slightly slower)",
}

# Encoder speed choices (applies to both software and most HW encoders
# that expose a similar knob).
SPEED_CHOICES = ["ultrafast", "superfast", "veryfast", "faster", "fast",
                  "medium", "slow", "slower", "veryslow"]

# Resolution choices for the optional downscale control. "source" means
# "keep the original resolution", which is the default and recommended
# choice for lectures.
RESOLUTION_CHOICES = {
    "source": "Keep original resolution",
    "1080": "1080p (1920x1080 max)",
    "720": "720p (1280x720 max)",
    "480": "480p (854x480 max)",
}
