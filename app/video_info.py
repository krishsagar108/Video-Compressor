"""
video_info.py

Thin layer on top of app.ffmpeg's probing that:
  - formats VideoInfo for display in the GUI
  - decides which resolution options make sense for a given source video
    (item 3 in the spec: "if the source is already low resolution, don't
    reduce it further unless the user chooses to")
"""

from dataclasses import dataclass
from typing import List

from .ffmpeg import FFmpegConfig, VideoInfo, probe_video
from .utils import format_size


@dataclass
class DisplayVideoInfo:
    duration_str: str
    resolution_str: str
    fps_str: str
    video_codec: str
    audio_codec: str
    size_str: str
    bitrate_str: str
    raw: VideoInfo


def get_video_info(config: FFmpegConfig, path: str) -> DisplayVideoInfo:
    info = probe_video(config, path)

    total_seconds = int(info.duration_sec)
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    duration_str = f"{h:02d}:{m:02d}:{s:02d}"

    resolution_str = f"{info.width}x{info.height}" if info.width and info.height else "Unknown"
    fps_str = f"{info.fps:.2f} fps" if info.fps else "Unknown"
    bitrate_str = f"{info.bitrate_kbps} kbps" if info.bitrate_kbps else "Unknown"

    return DisplayVideoInfo(
        duration_str=duration_str,
        resolution_str=resolution_str,
        fps_str=fps_str,
        video_codec=info.video_codec,
        audio_codec=info.audio_codec,
        size_str=format_size(info.file_size_bytes),
        bitrate_str=bitrate_str,
        raw=info,
    )


def sensible_resolution_choices(info: VideoInfo) -> List[str]:
    """
    Returns the subset of resolution keys ("source", "1080", "720", "480")
    that make sense to offer for this particular source video. We never
    offer an *upscale* option — only "source" plus any downscale tiers
    that are strictly smaller than the source height. This directly
    implements: "if the source is already low resolution, don't reduce
    it further unless the user chooses to".
    """
    choices = ["source"]
    height = info.height or 0
    for tier, tier_height in (("1080", 1080), ("720", 720), ("480", 480)):
        if height > tier_height:
            choices.append(tier)
    return choices
