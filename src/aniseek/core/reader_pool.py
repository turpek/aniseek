from __future__ import annotations

import bisect
from collections import OrderedDict, deque
from typing import Any, Iterator

from numpy import ndarray

from aniseek.core.frame_mapper import FrameMapper
from aniseek.core.video_reader import BaseVideoReader, VideoReader


class FrameSync:
    """Sincronizador de cursores em pilha dupla sobre o FrameMapper."""

    def __init__(self, mapping: FrameMapper, *, reverse: bool = False) -> None:
        self._mapping = mapping
        self._right: deque[int] = deque()
        self._left: deque[int] = deque()
        self.frame_id: int | None = None
        self.seek_id: int = 0

        if reverse:
            self._left.extend(reversed(mapping.frame_ids))
            self.servant = self._left
            self.master = self._right
        else:
            self._right.extend(mapping.frame_ids)
            self.servant = self._right
            self.master = self._left

    @property
    def is_complete(self) -> bool:
        self.sync()
        return len(self.servant) == 0

    def sync(self) -> None:
        """Prune stale frame IDs beyond the current FrameMapper upper bound."""
        frame_ids = self._mapping.frame_ids
        if len(frame_ids) == 0:
            self._right.clear()
            self._left.clear()
            self.frame_id = None
            return

        max_valid = frame_ids[-1]
        while self._right and self._right[-1] > max_valid:
            self._right.pop()
        while self._left and self._left[0] > max_valid:
            self._left.popleft()
        if self.frame_id is not None and self.frame_id > max_valid:
            self.frame_id = None

    def align(self, frame_id: int) -> None:
        """Align dual stacks as if frame_id was just consumed in the active direction."""
        frame_ids = self._mapping.frame_ids
        if len(frame_ids) == 0:
            self._right.clear()
            self._left.clear()
            self.frame_id = None
            return

        idx = (
            bisect.bisect_left(frame_ids, frame_id)
            if self.servant is self._left
            else bisect.bisect_right(frame_ids, frame_id)
        )
        self._right.clear()
        self._left.clear()
        self._right.extend(frame_ids[idx:])
        self._left.extend(reversed(frame_ids[:idx]))
        self.frame_id = frame_id

    def get(self) -> int:
        self.sync()
        self.seek_id = (
            self._right[0] if len(self._right) > 0 else self._mapping.frame_ids[-1] + 1
        )
        frame_id = self.servant.popleft()
        self.master.appendleft(frame_id)
        self.frame_id = frame_id
        return frame_id

    def proceed(self) -> None:
        if self.servant is self._left:
            self.servant, self.master = self.master, self.servant

    def rewind(self) -> None:
        if self.servant is self._right:
            self.servant, self.master = self.master, self.servant

    def set(self, frame_id: int) -> None:
        frame_ids = self._mapping.frame_ids
        idx = bisect.bisect_left(frame_ids, frame_id)
        self._right.clear()
        self._left.clear()
        self._right.extend(frame_ids[idx:])
        self._left.extend(reversed(frame_ids[:idx]))
        self.frame_id = None


class ReaderProxy:
    """Proxy que vincula um leitor de vídeo ao cache compartilhado do ReaderPool."""

    def __init__(self, reader: BaseVideoReader, pool: ReaderPool) -> None:
        self._reader = reader
        self._pool = pool
        self._sync = FrameSync(reader.mapping, reverse=reader.is_reverse)

    def __len__(self) -> int:
        return len(self._reader)

    def __contains__(self, frame_id: int) -> bool:
        return frame_id in self._reader

    def __iter__(self) -> Iterator[tuple[bool, ndarray | None]]:
        while not self.is_task_complete:
            ret, frame = self.read()
            yield ret, frame

    def __enter__(self) -> ReaderProxy:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._reader, name)

    @property
    def frame_id(self) -> int | None:
        return self._sync.frame_id

    @property
    def is_task_complete(self) -> bool:
        return self._sync.is_complete

    @property
    def is_reverse(self) -> bool:
        return self._reader.is_reverse

    def read(self) -> tuple[bool, ndarray | None]:
        if self._sync.is_complete:
            return False, None

        target_id = self._sync.get()
        hit, frame = self._pool.read(target_id)
        if hit:
            return True, frame

        if target_id not in self._reader:
            self._reader.set_frame(self._sync.seek_id)

        ret, frame = False, None
        while not self._reader.is_task_complete:
            ret, frame = self._reader.read()
            actual_id = self._reader.frame_id
            self._sync.sync()
            if not ret or frame is None:
                if actual_id is not None and actual_id not in self._reader.mapping:
                    if target_id not in self._reader.mapping:
                        if self._sync.is_complete:
                            break
                        target_id = self._sync.get()
                    continue
                break
            if actual_id is not None:
                self._pool.put(self._reader, actual_id, frame)
                if actual_id == target_id:
                    break
                if (self.is_reverse and actual_id < target_id) or (
                    not self.is_reverse and actual_id > target_id
                ):
                    self._sync.align(actual_id)
                    break

        return ret, frame

    def set_frame(self, frame_id: int) -> None:
        self._sync.set(frame_id)

    def set_bounds(self, start: int, end: int) -> None:
        self._reader.set_bounds(start, end)
        self._sync = FrameSync(self._reader.mapping, reverse=self._reader.is_reverse)

    def proceed(self) -> None:
        self._sync.proceed()
        self._reader.proceed()  # type: ignore[attr-defined]

    def rewind(self) -> None:
        self._sync.rewind()
        self._reader.rewind()  # type: ignore[attr-defined]

    def clear(self) -> None:
        self._reader.clear()

    def start(self, limit: int | None = None) -> None:
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        if self._sync.is_complete:
            return
        target_id = self._sync.servant[0]
        if target_id not in self._reader:
            seek_id = (
                self._sync._right[0]
                if len(self._sync._right) > 0
                else self._reader.mapping.frame_ids[-1] + 1
            )
            self._reader.set_frame(seek_id)
        self._reader.start(limit=limit)

    def resize(self, *args: Any, **kwargs: Any) -> None:
        self._reader.resize(*args, **kwargs)

    def close(self) -> None:
        self._reader.close()


class ReaderPool:
    """Fábrica e gerenciador de múltiplos leitores com cache de frames compartilhado."""

    def __init__(self, maxsize: int = 100) -> None:
        self.maxsize = maxsize
        self._cache: dict[BaseVideoReader, OrderedDict[int, ndarray]] = {}

    def get_reader(
        self,
        cls: type[BaseVideoReader] = VideoReader,
        *args: Any,
        **kwargs: Any,
    ) -> ReaderProxy:
        kwargs.setdefault("lazy", True)
        reader = cls(*args, **kwargs)
        self._cache[reader] = OrderedDict()
        return ReaderProxy(reader, self)

    def read(self, frame_id: int) -> tuple[bool, ndarray | None]:
        for cache in self._cache.values():
            if frame_id in cache:
                return True, cache[frame_id]
        return False, None

    def put(self, reader: BaseVideoReader, frame_id: int, frame: ndarray) -> None:
        cache = self._cache[reader]
        cache[frame_id] = frame
        while self.maxsize > 0 and len(cache) > self.maxsize:
            cache.popitem(last=False)

    def compact(self, proxy: ReaderProxy, radius: int) -> None:
        """Keep only cached frames within ±radius in proxy's cache and clear its reader."""
        if radius < 0:
            raise ValueError("radius must be a non-negative integer")
        if proxy._reader not in self._cache:
            raise ValueError("proxy does not belong to this ReaderPool")

        proxy._sync.sync()
        center = proxy.frame_id
        if center is None:
            if len(proxy._sync.servant) > 0:
                center = proxy._sync.servant[0]
            elif len(proxy._sync.master) > 0:
                center = proxy._sync.master[0]

        target_cache = self._cache[proxy._reader]
        mapping = proxy._reader.mapping
        frame_ids = mapping.frame_ids
        if center is None or len(frame_ids) == 0:
            target_cache.clear()
            proxy._reader.clear()
            return

        idx = min(bisect.bisect_left(frame_ids, center), len(frame_ids) - 1)
        min_id = frame_ids[max(0, idx - radius)]
        max_id = frame_ids[min(len(frame_ids) - 1, idx + radius)]

        preserved = {
            fid: frame
            for fid, frame in target_cache.items()
            if min_id <= fid <= max_id and fid in mapping
        }

        target_cache.clear()
        proxy._reader.clear()

        for fid in sorted(preserved):
            target_cache[fid] = preserved[fid]

    def clear(self) -> None:
        for reader, cache in self._cache.items():
            cache.clear()
            reader.clear()

    def close(self) -> None:
        for reader, cache in self._cache.items():
            cache.clear()
            reader.close()
        self._cache.clear()
