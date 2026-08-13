"""
Lecture Compressor - application package.

Modules:
    ffmpeg.py      FFmpeg/ffprobe discovery, hardware-encoder detection,
                   command building, subprocess execution with progress.
    video_info.py  Probing + display formatting for a single video file.
    presets.py     Compression presets (Very High Quality ... Very Small).
    compressor.py  Background job queue / engine that runs ffmpeg jobs.
    gui.py         CustomTkinter desktop interface.
    utils.py       Formatting and filesystem helpers shared across modules.
"""

__version__ = "1.0.0"
