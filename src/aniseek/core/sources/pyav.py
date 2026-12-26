from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from enum import StrEnum
from pathlib import Path

import av
import av.video.frame
import numpy as np
from numpy import ndarray

from aniseek.core.interfaces.source import IFrameSource
from aniseek.core.keyframes import extract_keyframe_indices
from aniseek.core.media_info import MediaInfo, resolve_media_path


class PyAVFormat(StrEnum):
    """Supported color formats for PyAV frame decoding."""

    BGR = "bgr"
    RGB = "rgb"
    GRAY = "gray"
    BGRA = "bgra"
    RGBA = "rgba"

    @property
    def channels(self) -> int:
        """Number of color channels in the format."""
        return {
            PyAVFormat.GRAY: 1,
            PyAVFormat.BGR: 3,
            PyAVFormat.RGB: 3,
            PyAVFormat.BGRA: 4,
            PyAVFormat.RGBA: 4,
        }[self]

    @property
    def has_alpha(self) -> bool:
        """Whether the format contains an alpha transparency channel."""
        return self in (PyAVFormat.BGRA, PyAVFormat.RGBA)

    def to_pix_fmt(self, dtype: np.dtype | type = np.uint8) -> str:
        """Resolve the PyAV/FFmpeg pixel format string for the given NumPy dtype.

        Args:
            dtype (np.dtype | type): Desired data type (uint8, uint16, float32).

        Returns:
            str: PyAV compatible pixel format string.

        Raises:
            ValueError: If the combination of format and dtype is not supported.
        """
        resolved_dtype = np.dtype(dtype)

        if self == PyAVFormat.GRAY:
            if resolved_dtype == np.uint8:
                return "gray"
            if resolved_dtype == np.uint16:
                return "gray16le"
            if resolved_dtype == np.float32:
                return "grayf32le"

        elif self == PyAVFormat.BGR:
            if resolved_dtype == np.uint8:
                return "bgr24"
            if resolved_dtype == np.uint16:
                return "bgr48le"

        elif self == PyAVFormat.RGB:
            if resolved_dtype == np.uint8:
                return "rgb24"
            if resolved_dtype == np.uint16:
                return "rgb48le"
            if resolved_dtype == np.float32:
                return "rgbf32le"

        elif self == PyAVFormat.BGRA:
            if resolved_dtype == np.uint8:
                return "bgra"
            if resolved_dtype == np.uint16:
                return "bgra64le"

        elif self == PyAVFormat.RGBA:
            if resolved_dtype == np.uint8:
                return "rgba"
            if resolved_dtype == np.uint16:
                return "rgba64le"
            if resolved_dtype == np.float32:
                return "rgbaf32le"

        raise ValueError(
            f"Unsupported combination for PyAVFormat.{self.name}: dtype={resolved_dtype}"
        )


def _resolve_pix_fmt(
    format_spec: PyAVFormat | str,
    dtype: np.dtype | type,
) -> tuple[str, np.dtype]:
    """Resolve format specification and dtype to a PyAV pixel format string and dtype."""
    resolved_dtype = np.dtype(dtype)

    if isinstance(format_spec, PyAVFormat):
        return format_spec.to_pix_fmt(resolved_dtype), resolved_dtype

    format_str = str(format_spec).strip()
    try:
        enum_val = PyAVFormat(format_str.lower())
        return enum_val.to_pix_fmt(resolved_dtype), resolved_dtype
    except ValueError:
        pass

    if format_str in av.video.frame.supported_np_pix_fmts:
        return format_str, resolved_dtype

    raise ValueError(
        f"Unknown or unsupported video format: '{format_spec}' with dtype {resolved_dtype}"
    )


class PyAVBuffer:
    """Low-level decoding buffer managing PyAV streams and cached VideoFrames."""

    def __init__(
        self,
        container: av.container.InputContainer,
        stream: av.video.stream.VideoStream,
        fps: float,
        max_size: int = 60,
    ) -> None:
        self.container = container
        self.stream = stream
        self.fps = fps
        self.time_base = float(stream.time_base)
        self.start_offset = stream.start_time or 0
        self.max_size = max(1, max_size)

        self.cache: OrderedDict[int, av.VideoFrame] = OrderedDict()
        self._iterator: Iterator[av.VideoFrame] | None = None
        self._last_fid: int | None = None

    def _frame_id_of(self, frame: av.VideoFrame) -> int | None:
        """Convert frame PTS to 0-based frame index."""
        if frame.pts is None:
            return None
        return int(round((frame.pts - self.start_offset) * self.time_base * self.fps))

    def _ensure_iterator(self) -> Iterator[av.VideoFrame]:
        if self._iterator is None:
            self._iterator = self.container.decode(self.stream)
        return self._iterator

    def _store_frame(self, frame_id: int, frame: av.VideoFrame) -> None:
        self.cache[frame_id] = frame
        if len(self.cache) > self.max_size:
            self.cache.popitem(last=False)

    def seek(self, frame_id: int) -> None:
        """Position container at nearest preceding keyframe if frame_id not cached."""
        if frame_id in self.cache:
            return

        target_pts = self.start_offset + int(
            round(frame_id / (self.fps * self.time_base))
        )
        self.container.seek(target_pts, stream=self.stream, backward=True)
        self._iterator = self.container.decode(self.stream)
        self.cache.clear()
        self._last_fid = None

    def decode(self, frame_id: int) -> av.VideoFrame | None:
        """Retrieve decoded frame from cache or advance decoding until found."""
        if frame_id in self.cache:
            return self.cache[frame_id]

        if self._last_fid is not None and frame_id <= self._last_fid:
            self.seek(frame_id)

        iterator = self._ensure_iterator()
        while True:
            try:
                frame = next(iterator)
            except (StopIteration, av.FFmpegError):
                break

            fid = self._frame_id_of(frame)
            if fid is None:
                continue

            self._last_fid = fid
            self._store_frame(fid, frame)

            if fid == frame_id:
                return frame
            if fid > frame_id:
                return None

        return None

    def probe(self, frame_id: int) -> bool:
        """Check if frame_id can be reached and decoded."""
        if frame_id in self.cache:
            return True
        self.seek(frame_id)
        return self.decode(frame_id) is not None

    def release(self) -> None:
        """Clear cached frames and reset iterator."""
        self.cache.clear()
        self._iterator = None
        self._last_fid = None


class PyAVVideoSource(IFrameSource):
    """Frame source implementation backed by PyAV (FFmpeg/libdav1d)."""

    def __init__(
        self,
        path: str | Path | MediaInfo,
        *,
        target_size: tuple[int, int] | None = None,
        interpolation: str = "FAST_BILINEAR",
        format: PyAVFormat | str = PyAVFormat.BGR,
        dtype: np.dtype | type = np.uint8,
        readonly: bool = False,
        buffersize: int = 30,
        fps: float | None = None,
        thread_type: str = "AUTO",
        thread_count: int = 0,
        skip_loop_filter: str | None = None,
        skip_frame: str | None = None,
        cache_size: int | None = None,
    ) -> None:
        self.path, self.media_info = resolve_media_path(path)
        if self.media_info is not None:
            self.media_info.sync_file_state()
        if not self.path.exists():
            raise RuntimeError(f"Could not open video file: {self.path}")
        if self.path.is_dir():
            raise RuntimeError(f"Path is a directory, not a video file: {self.path}")

        self.target_size = (
            (int(target_size[0]), int(target_size[1]))
            if target_size is not None
            else None
        )
        self.interpolation = interpolation

        self._pix_fmt, self._dtype = _resolve_pix_fmt(format, dtype)
        self.readonly = readonly

        try:
            self._container: av.container.InputContainer | None = av.open(
                str(self.path), mode="r"
            )
        except Exception as exc:
            raise RuntimeError(f"Could not open video file: {self.path}") from exc

        video_streams = self._container.streams.video
        if not video_streams:
            self.release()
            raise RuntimeError(f"No video streams found in {self.path}")

        self._stream: av.video.stream.VideoStream = video_streams[0]

        if thread_type:
            try:
                self._stream.codec_context.thread_type = thread_type
            except (AttributeError, ValueError):
                pass
        if thread_count > 0:
            try:
                self._stream.codec_context.thread_count = thread_count
            except (AttributeError, ValueError):
                pass
        if skip_frame:
            try:
                self._stream.codec_context.skip_frame = str(skip_frame).upper()
            except (AttributeError, ValueError):
                pass
        if skip_loop_filter:
            try:
                opts = dict(self._stream.codec_context.options or {})
                opts["skip_loop_filter"] = str(skip_loop_filter).lower()
                self._stream.codec_context.options = opts
            except (AttributeError, ValueError):
                pass

        detected_fps = float(
            self._stream.average_rate or self._stream.guessed_rate or 0.0
        )
        self._fps = float(fps) if fps is not None and fps > 0.0 else detected_fps

        if self._stream.frames > 0:
            nominal_count = self._stream.frames
        elif self._container.duration is not None and self._container.duration > 0:
            nominal_count = int(
                round((self._container.duration / 1_000_000.0) * self._fps)
            )
        elif self._stream.duration is not None and self._stream.duration > 0:
            nominal_count = int(
                round(float(self._stream.duration * self._stream.time_base) * self._fps)
            )
        else:
            nominal_count = 0

        width = int(self._stream.width or 0)
        height = int(self._stream.height or 0)
        self._size = self.target_size if self.target_size is not None else (width, height)

        if self.media_info is not None:
            self._frame_count = (
                self.media_info.true_frame_count
                if self.media_info.true_frame_count is not None
                else nominal_count
            )
            self.media_info.update(
                nominal_frame_count=nominal_count,
                fps=detected_fps if detected_fps > 0.0 else None,
                size=(width, height),
            )
        else:
            self._frame_count = nominal_count

        self.buffersize = max(1, buffersize)
        self._cursor = 0
        buffer_max_size = (
            max(1, cache_size)
            if cache_size is not None
            else max(60, self.buffersize * 2)
        )
        self._buffer = PyAVBuffer(
            self._container,
            self._stream,
            self._fps,
            max_size=buffer_max_size,
        )

        self._keyframe_indices: list[int] | None = None
        self._callback: Callable[[int, int], None] = lambda old, new: None

    def on_frame_count_changed(self, old_count: int, new_count: int) -> None:
        """Hook called when the decodable frame count is adjusted."""
        self._callback(old_count, new_count)

    def get_keyframes(self) -> list[int] | None:
        """Get or lazily extract keyframe indices for the underlying video file.

        Returns:
            list[int] | None: Sorted list of keyframe frame indices if available.
        """
        if self._keyframe_indices is None:
            if self.media_info is not None:
                cached = self.media_info.get_keyframes()
                if cached is not None:
                    self._keyframe_indices = cached
                    return self._keyframe_indices
            self._keyframe_indices = extract_keyframe_indices(self.path, self._fps)
            if self.media_info is not None and self._keyframe_indices is not None:
                self.media_info.update(keyframes=self._keyframe_indices)
        return self._keyframe_indices

    @property
    def frame_count(self) -> int:
        """Total number of frames available in the video."""
        return self._frame_count

    @property
    def fps(self) -> float:
        """Frames per second of the video."""
        return self._fps

    @property
    def size(self) -> tuple[int, int]:
        """Video frame dimensions as (width, height) in pixels."""
        return self._size

    def seek(self, frame_id: int) -> None:
        """Position the cursor at the specified frame ID.

        Args:
            frame_id (int): Target frame index (0-based).
        """
        if self._container is None:
            return

        if self._frame_count > 0 and frame_id >= self._frame_count:
            frame_id = max(0, self._frame_count - 1)
        if frame_id < 0:
            frame_id = 0

        self._cursor = frame_id
        self._buffer.seek(frame_id)

    def read(self) -> tuple[bool, ndarray | None]:
        """Read and decode the next frame.

        Returns:
            tuple[bool, ndarray | None]: (success, frame).
        """
        if not self.is_opened():
            return False, None

        frame = self._buffer.decode(self._cursor)
        if frame is not None:
            self._cursor += 1
            if self.target_size is not None:
                w, h = self.target_size
                arr = frame.to_ndarray(
                    format=self._pix_fmt,
                    width=w,
                    height=h,
                    interpolation=self.interpolation,
                )
            else:
                arr = frame.to_ndarray(format=self._pix_fmt)
            if self.readonly:
                arr.flags.writeable = False
            return True, arr

        self._handle_read_failure(self._cursor)
        return False, None

    def grab(self) -> bool:
        """Advance cursor without decoding the frame.

        Returns:
            bool: True if next frame could be grabbed, False otherwise.
        """
        if not self.is_opened():
            return False

        frame = self._buffer.decode(self._cursor)
        if frame is not None:
            self._cursor += 1
            return True

        self._handle_read_failure(self._cursor)
        return False

    def probe(self, frame_id: int) -> bool:
        """Test if frame_id can be positioned and grabbed without failure."""
        if not self.is_opened() or frame_id < 0:
            return False
        return self._buffer.probe(frame_id)

    def is_opened(self) -> bool:
        """Check if the video source is currently open.

        Returns:
            bool: True if open, False otherwise.
        """
        return self._container is not None

    def release(self) -> None:
        """Release underlying video capture and decoding resources."""
        self._callback = lambda old, new: None
        if self._buffer is not None:
            self._buffer.release()
        if self._container is not None:
            self._container.close()
            self._container = None

    def __enter__(self) -> PyAVVideoSource:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.release()
