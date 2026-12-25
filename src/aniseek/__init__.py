from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("aniseek")
except PackageNotFoundError:
    __version__ = "0.3.0a5"

from aniseek.config import config
from aniseek.core.media_info import MediaInfo
from aniseek.core.reader_pool import ReaderPool
from aniseek.core.sources.pyav import PyAVFormat, PyAVVideoSource
from aniseek.core.video_reader import (
    BaseVideoReader,
    Direction,
    ForwardReader,
    ReverseReader,
    VideoReader,
)
from aniseek.time_utils import (
    frame_to_seconds,
    frame_to_timestamp,
    resolve_frame_range,
    seconds_to_timestamp,
    time_to_frame,
    timestamp_to_seconds,
)

__all__ = [
    "BaseVideoReader",
    "Direction",
    "ForwardReader",
    "MediaInfo",
    "PyAVFormat",
    "PyAVVideoSource",
    "ReaderPool",
    "ReverseReader",
    "VideoReader",
    "__version__",
    "config",
    "frame_to_seconds",
    "frame_to_timestamp",
    "resolve_frame_range",
    "seconds_to_timestamp",
    "time_to_frame",
    "timestamp_to_seconds",
]
