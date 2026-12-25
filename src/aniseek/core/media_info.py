from __future__ import annotations

from pathlib import Path
from threading import Lock
from typing import Any


class MediaInfo:
    """Thread-safe container holding a media path and reusable probed metadata."""

    def __init__(
        self,
        path: str | Path,
        *,
        nominal_frame_count: int | None = None,
        true_frame_count: int | None = None,
        fps: float | None = None,
        size: tuple[int, int] | None = None,
        keyframes: list[int] | None = None,
        file_size: int | None = None,
        mtime_ns: int | None = None,
    ) -> None:
        self.path = Path(path)
        self._lock = Lock()
        self.nominal_frame_count = nominal_frame_count
        self.true_frame_count = true_frame_count
        self.fps = fps
        self.size = size
        self.keyframes: list[int] | None = (
            list(keyframes) if keyframes is not None else None
        )
        self.file_size = file_size
        self.mtime_ns = mtime_ns
        if self.file_size is None and self.mtime_ns is None:
            self._capture_file_state()

    @property
    def frame_count(self) -> int | None:
        """Return true_frame_count when known, otherwise nominal_frame_count."""
        with self._lock:
            if self.true_frame_count is not None:
                return self.true_frame_count
            return self.nominal_frame_count

    def _read_stat(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
            return st.st_size, st.st_mtime_ns
        except OSError:
            return None

    def _capture_file_state(self) -> None:
        state = self._read_stat()
        if state is not None:
            self.file_size, self.mtime_ns = state

    def _reset_metadata(self) -> None:
        self.nominal_frame_count = None
        self.true_frame_count = None
        self.fps = None
        self.size = None
        self.keyframes = None

    def is_stale(self) -> bool:
        """Return True if the file on disk changed since metadata was captured."""
        current = self._read_stat()
        with self._lock:
            if current is None or self.file_size is None or self.mtime_ns is None:
                return False
            return current != (self.file_size, self.mtime_ns)

    def sync_file_state(self) -> bool:
        """Invalidate cached metadata if file size or mtime changed.

        Returns:
            bool: True if metadata was invalidated due to file modification.
        """
        current = self._read_stat()
        with self._lock:
            if current is None:
                return False
            if self.file_size is None or self.mtime_ns is None:
                self.file_size, self.mtime_ns = current
                return False
            if current != (self.file_size, self.mtime_ns):
                self._reset_metadata()
                self.file_size, self.mtime_ns = current
                return True
            return False

    def invalidate(self) -> None:
        """Clear all cached metadata and refresh the file fingerprint."""
        current = self._read_stat()
        with self._lock:
            self._reset_metadata()
            if current is not None:
                self.file_size, self.mtime_ns = current
            else:
                self.file_size = None
                self.mtime_ns = None

    def update(
        self,
        *,
        nominal_frame_count: int | None = None,
        true_frame_count: int | None = None,
        fps: float | None = None,
        size: tuple[int, int] | None = None,
        keyframes: list[int] | None = None,
    ) -> None:
        """Thread-safely update any subset of cached metadata fields."""
        with self._lock:
            if nominal_frame_count is not None:
                self.nominal_frame_count = nominal_frame_count
            if true_frame_count is not None:
                self.true_frame_count = true_frame_count
            if fps is not None:
                self.fps = fps
            if size is not None:
                self.size = (int(size[0]), int(size[1]))
            if keyframes is not None:
                self.keyframes = list(keyframes)

    def get_keyframes(self) -> list[int] | None:
        """Return a shallow copy of cached keyframe indices if available."""
        with self._lock:
            if self.keyframes is None:
                return None
            return list(self.keyframes)

    def to_dict(self) -> dict[str, Any]:
        """Serialize MediaInfo to a JSON-compatible dictionary."""
        with self._lock:
            return {
                "path": str(self.path),
                "nominal_frame_count": self.nominal_frame_count,
                "true_frame_count": self.true_frame_count,
                "fps": self.fps,
                "size": list(self.size) if self.size is not None else None,
                "keyframes": (
                    list(self.keyframes) if self.keyframes is not None else None
                ),
                "file_size": self.file_size,
                "mtime_ns": self.mtime_ns,
            }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaInfo:
        """Deserialize MediaInfo from a dictionary created by to_dict()."""
        raw_size = data.get("size")
        size = (int(raw_size[0]), int(raw_size[1])) if raw_size is not None else None
        return cls(
            data["path"],
            nominal_frame_count=data.get("nominal_frame_count"),
            true_frame_count=data.get("true_frame_count"),
            fps=data.get("fps"),
            size=size,
            keyframes=data.get("keyframes"),
            file_size=data.get("file_size"),
            mtime_ns=data.get("mtime_ns"),
        )

    def __repr__(self) -> str:
        return (
            f"MediaInfo(path={str(self.path)!r}, "
            f"frame_count={self.frame_count!r}, "
            f"fps={self.fps!r}, size={self.size!r})"
        )


def resolve_media_path(target: str | Path | MediaInfo) -> tuple[Path, MediaInfo | None]:
    """Extract filesystem path and optional MediaInfo instance from a source target."""
    if isinstance(target, MediaInfo):
        return target.path, target
    return Path(target), None
