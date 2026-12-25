from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path
from threading import Semaphore
from typing import TYPE_CHECKING, Iterator, Self

from numpy import ndarray

from aniseek.config import config
from aniseek.core.buffer_left import VideoBufferLeft
from aniseek.core.buffer_right import VideoBufferRight
from aniseek.core.frame_mapper import FrameMapper
from aniseek.core.interfaces.buffer import IVideoBuffer
from aniseek.core.interfaces.source import IFrameSource
from aniseek.core.sources.registry import source_registry
from aniseek.time_utils import resolve_frame_range

if TYPE_CHECKING:
    from aniseek.core.media_info import MediaInfo


class Direction(str, Enum):
    """Direção inicial de leitura do vídeo."""

    FORWARD = "forward"
    REVERSE = "reverse"


class BaseVideoReader(ABC):
    """Classe base abstrata para leitura e amostragem de frames de vídeo."""

    def __init__(
        self,
        source: IFrameSource,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        buffersize: int = 30,
        lazy: bool = False,
    ) -> None:
        if not isinstance(source, IFrameSource):
            raise TypeError("source must be an instance of IFrameSource")
        self.source = source
        self.total_frames = self.source.frame_count
        self.fps = self.source.fps

        if frames is not None:
            self.frame_ids = sorted(frames)
        else:
            _start, _end = resolve_frame_range(self.total_frames, start, end, self.fps)
            _step = 1 if step is None or step < 1 else step
            self.frame_ids = list(range(_start, _end, _step))

        self.mapping = FrameMapper(self.frame_ids, self.total_frames)
        self.semaphore = Semaphore()
        self.buffersize = buffersize
        self.lazy = lazy
        self.source._callback = self._on_source_frame_count_changed

    def _on_source_frame_count_changed(self, old_count: int, new_count: int) -> None:
        self.total_frames = new_count
        self.frame_ids = [f for f in self.frame_ids if f < new_count]
        self.mapping.set_mapping(self.frame_ids, self.total_frames, [])

    def __len__(self) -> int:
        return len(self.frame_ids)

    @abstractmethod
    def __contains__(self, frame_id: int) -> bool:
        """Verifica se o frame_id está presente no buffer do leitor."""
        pass

    @property
    @abstractmethod
    def is_reverse(self) -> bool:
        """Indica se o leitor opera em sentido reverso (-1)."""
        pass

    @property
    def size(self) -> tuple[int, int]:
        """Video frame dimensions as (width, height) in pixels."""
        return self.source.size

    @property
    @abstractmethod
    def is_task_complete(self) -> bool:
        """Indica se a leitura alcançou o término do fatiamento configurado."""
        pass

    @property
    @abstractmethod
    def frame_id(self) -> int | None:
        """Retorna o identificador do frame lido mais recentemente."""
        pass

    @abstractmethod
    def read(self) -> tuple[bool, ndarray | None]:
        """Lê o próximo frame e retorna uma tupla (sucesso, frame)."""
        pass

    @abstractmethod
    def set_frame(self, frame_id: int) -> None:
        """Reposiciona o cursor de leitura para o frame indicado."""
        pass

    def set_bounds(self, start: int, end: int) -> None:
        """Redefine os limites de fatiamento da leitura."""
        self.frame_ids = list(range(start, end))
        self.mapping.set_mapping(self.frame_ids, self.total_frames, [])

    def start(self, limit: int | None = None) -> None:
        """Start background frame collection, optionally capped to limit frames."""
        pass

    @abstractmethod
    def clear(self) -> None:
        """Esvazia os frames armazenados nos buffers."""
        pass

    @abstractmethod
    def resize(self, buffersize: int) -> None:
        """Dynamically resize the reader buffers."""
        pass

    @abstractmethod
    def close(self) -> None:
        """Encerra os buffers e libera recursos de captura."""
        pass

    def __iter__(self) -> Iterator[tuple[bool, ndarray | None]]:
        while not self.is_task_complete:
            ret, frame = self.read()
            yield ret, frame

    def __enter__(self) -> BaseVideoReader:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @classmethod
    def from_default(
        cls,
        path: str | Path | MediaInfo,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        buffersize: int | None = None,
        fps: float | None = None,
        backend: type[IFrameSource] | str | None = None,
        lazy: bool = False,
    ) -> Self:
        """Create a reader using the default IFrameSource resolved by SourceRegistry."""
        actual_buffersize = buffersize if buffersize is not None else config.buffersize
        source = source_registry.create_source(
            path, buffersize=actual_buffersize, fps=fps, backend=backend
        )
        return cls(
            source,
            start=start,
            end=end,
            step=step,
            frames=frames,
            buffersize=actual_buffersize,
            lazy=lazy,
        )


class ForwardReader(BaseVideoReader):
    """Leitor unidirecional de alto desempenho focado exclusivamente em avanço (+1)."""

    def __init__(
        self,
        source: IFrameSource,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        buffersize: int = 30,
        lazy: bool = False,
    ) -> None:
        super().__init__(
            source,
            start=start,
            end=end,
            step=step,
            frames=frames,
            buffersize=buffersize,
            lazy=lazy,
        )
        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        self.buffersize_right = max(self.buffersize, fps_val)
        self.buffer = VideoBufferRight(
            self.source,
            self.mapping,
            self.semaphore,
            buffersize=self.buffersize_right,
        )
        if not self.lazy and len(self.frame_ids) > 0:
            self.buffer.run()
            self.buffer._buffer.wait_task()

    def __contains__(self, frame_id: int) -> bool:
        return frame_id in self.buffer

    @property
    def is_reverse(self) -> bool:
        return False

    def start(self, limit: int | None = None) -> None:
        """Start forward background frame collection, optionally capped to limit frames."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        if len(self.frame_ids) > 0:
            self.buffer.run(limit=limit)

    @property
    def is_task_complete(self) -> bool:
        if len(self.frame_ids) == 0:
            return True
        return self.buffer.is_task_complete()

    @property
    def frame_id(self) -> int | None:
        return self.buffer.frame_id

    def read(self) -> tuple[bool, ndarray | None]:
        if self.is_task_complete:
            return False, None
        frame_id, frame = self.buffer.get()
        return frame is not None, frame

    def set_frame(self, frame_id: int) -> None:
        self.buffer.set(frame_id)

    def clear(self) -> None:
        """Esvazia os frames armazenados no buffer."""
        self.buffer.clear()

    def resize(self, buffersize: int) -> None:
        """Dynamically resize the forward buffer respecting the FPS floor."""
        if buffersize < 1:
            raise ValueError("buffersize must be >= 1")
        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        self.buffersize = buffersize
        self.buffersize_right = max(buffersize, fps_val)
        self.buffer.resize(self.buffersize_right)

    def close(self) -> None:
        self.source._callback = lambda old, new: None
        self.buffer.join_like()
        self.source.release()


class ReverseReader(BaseVideoReader):
    """Leitor unidirecional de alto desempenho focado exclusivamente em retrocesso (-1)."""

    def __init__(
        self,
        source: IFrameSource,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        buffersize: int = 30,
        lazy: bool = False,
    ) -> None:
        super().__init__(
            source,
            start=start,
            end=end,
            step=step,
            frames=frames,
            buffersize=buffersize,
            lazy=lazy,
        )
        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        self.buffersize_left = max(3 * self.buffersize, 3 * fps_val)
        self.buffer = VideoBufferLeft(
            self.source,
            self.mapping,
            self.semaphore,
            buffersize=self.buffersize_left,
        )
        if len(self.frame_ids) > 0:
            self.buffer.set(self.frame_ids[-1] + 1)
            if not self.lazy:
                self.buffer.run()
                self.buffer._buffer.wait_task()

    def __contains__(self, frame_id: int) -> bool:
        return frame_id in self.buffer

    @property
    def is_reverse(self) -> bool:
        return True

    def start(self, limit: int | None = None) -> None:
        """Start reverse background frame collection, optionally capped to limit frames."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        if len(self.frame_ids) > 0:
            self.buffer.run(limit=limit)

    @property
    def is_task_complete(self) -> bool:
        if len(self.frame_ids) == 0:
            return True
        return self.buffer.is_task_complete()

    @property
    def frame_id(self) -> int | None:
        return self.buffer.frame_id

    def read(self) -> tuple[bool, ndarray | None]:
        if self.is_task_complete:
            return False, None
        frame_id, frame = self.buffer.get()
        return frame is not None, frame

    def set_frame(self, frame_id: int) -> None:
        self.buffer.set(frame_id)

    def clear(self) -> None:
        """Esvazia os frames armazenados no buffer."""
        self.buffer.clear()

    def resize(self, buffersize: int) -> None:
        """Dynamically resize the reverse buffer respecting the 3x FPS floor."""
        if buffersize < 1:
            raise ValueError("buffersize must be >= 1")
        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        self.buffersize = buffersize
        self.buffersize_left = max(3 * buffersize, 3 * fps_val)
        self.buffer.resize(self.buffersize_left)

    def close(self) -> None:
        self.source._callback = lambda old, new: None
        self.buffer.join_like()
        self.source.release()


class VideoReader(BaseVideoReader):
    """Leitor bidirecional com duplo buffer concorrente e cache cooperativo em memória."""

    def __init__(
        self,
        source: IFrameSource,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        direction: Direction | str = Direction.FORWARD,
        buffersize: int = 30,
        lazy: bool = False,
    ) -> None:
        super().__init__(
            source,
            start=start,
            end=end,
            step=step,
            frames=frames,
            buffersize=buffersize,
            lazy=lazy,
        )
        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        self.buffersize_right = max(self.buffersize, fps_val)
        self.buffersize_left = max(3 * self.buffersize, 3 * fps_val)
        self.buf_right = VideoBufferRight(
            self.source,
            self.mapping,
            self.semaphore,
            buffersize=self.buffersize_right,
        )
        self.buf_left = VideoBufferLeft(
            self.source,
            self.mapping,
            self.semaphore,
            buffersize=self.buffersize_left,
        )
        self._frame_id: int | None = None
        self.servant: IVideoBuffer
        self.master: IVideoBuffer

        if direction == Direction.REVERSE:
            if len(self.frame_ids) > 0:
                self.buf_left.set(self.frame_ids[-1] + 1)
            self.servant = self.buf_left
            self.master = self.buf_right
        else:
            self.servant = self.buf_right
            self.master = self.buf_left

        if not self.lazy and len(self.frame_ids) > 0:
            self.servant.run()
            self.servant._buffer.wait_task()

    def __contains__(self, frame_id: int) -> bool:
        return frame_id in self.servant

    def start(self, limit: int | None = None) -> None:
        """Start active-direction background frame collection, optionally capped to limit frames."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        if len(self.frame_ids) > 0:
            self.servant.run(limit=limit)

    @classmethod
    def from_default(
        cls,
        path: str | Path | MediaInfo,
        *,
        start: int | float | str | None = None,
        end: int | float | str | None = None,
        step: int = 1,
        frames: list[int] | None = None,
        direction: Direction | str = Direction.FORWARD,
        buffersize: int | None = None,
        fps: float | None = None,
        backend: type[IFrameSource] | str | None = None,
        lazy: bool = False,
    ) -> Self:
        """Create a VideoReader using the default IFrameSource resolved by SourceRegistry."""
        actual_buffersize = buffersize if buffersize is not None else config.buffersize
        source = source_registry.create_source(
            path, buffersize=actual_buffersize, fps=fps, backend=backend
        )
        return cls(
            source,
            start=start,
            end=end,
            step=step,
            frames=frames,
            direction=direction,
            buffersize=actual_buffersize,
            lazy=lazy,
        )

    @property
    def is_task_complete(self) -> bool:
        if len(self.frame_ids) == 0:
            return True
        return self.servant.is_task_complete()

    @property
    def frame_id(self) -> int | None:
        return self._frame_id

    @property
    def direction(self) -> Direction:
        """Retorna a direção de reprodução ativa no momento."""
        return Direction.FORWARD if self.is_forward else Direction.REVERSE

    @property
    def is_forward(self) -> bool:
        """Verifica se o sentido de reprodução ativo é avanço (+1)."""
        return isinstance(self.servant, VideoBufferRight)

    @property
    def is_reverse(self) -> bool:
        """Verifica se o sentido de reprodução ativo é retrocesso (-1)."""
        return isinstance(self.servant, VideoBufferLeft)

    def proceed(self) -> None:
        """Alterna o sentido de reprodução para avanço (+1)."""
        if isinstance(self.servant, VideoBufferLeft):
            self.servant, self.master = self.master, self.servant

    def rewind(self) -> None:
        """Alterna o sentido de reprodução para retrocesso (-1)."""
        if isinstance(self.servant, VideoBufferRight):
            self.servant, self.master = self.master, self.servant

    def read(self) -> tuple[bool, ndarray | None]:
        if self.is_task_complete:
            return False, None

        self._frame_id, frame = self.servant.get()
        if frame is not None:
            self.master.put(self._frame_id, frame)  # type: ignore[arg-type]
        return frame is not None, frame

    def set_frame(self, frame_id: int) -> None:
        if (
            self.is_reverse
            and not self.mapping.empty()
            and frame_id > self.mapping.frame_ids[-1]
        ):
            self.buf_left.set(frame_id)
            self.buf_right.clear()
            return
        self.servant.set(frame_id)
        self.master.set(frame_id)

    def clear(self) -> None:
        """Esvazia os frames armazenados em ambos os buffers (ativo e passivo)."""
        self.buf_right.clear()
        self.buf_left.clear()
        self._frame_id = None

    def resize(
        self,
        buffersize: int | None = None,
        *,
        buffersize_right: int | None = None,
        buffersize_left: int | None = None,
    ) -> None:
        """Dynamically resize the reader buffers respecting adaptive FPS floors."""
        if buffersize is not None and buffersize < 1:
            raise ValueError("buffersize must be >= 1")
        if buffersize_right is not None and buffersize_right < 1:
            raise ValueError("buffersize_right must be >= 1")
        if buffersize_left is not None and buffersize_left < 1:
            raise ValueError("buffersize_left must be >= 1")

        fps_val = round(self.fps) if self.fps and self.fps > 0 else 30
        if buffersize is not None:
            self.buffersize = buffersize

        if buffersize_right is not None or buffersize is not None:
            right = buffersize_right if buffersize_right is not None else self.buffersize
            self.buffersize_right = max(right, fps_val)
            self.buf_right.resize(self.buffersize_right)

        if buffersize_left is not None or buffersize is not None:
            left = buffersize_left if buffersize_left is not None else 3 * self.buffersize
            self.buffersize_left = max(left, 3 * fps_val)
            self.buf_left.resize(self.buffersize_left)

    def close(self) -> None:
        self.source._callback = lambda old, new: None
        self.buf_right.join_like()
        self.buf_left.join_like()
        self.source.release()
