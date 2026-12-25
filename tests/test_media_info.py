from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
import pytest

from aniseek import MediaInfo, VideoReader
from aniseek.core.sources.image import ImageSource
from aniseek.core.sources.opencv import OpenCVVideoSource
from aniseek.core.sources.pyav import PyAVVideoSource
from aniseek.core.sources.registry import source_registry
from tests.uteis import MyVideoCapture


class TruncatedVideoCapture(MyVideoCapture):
    """VideoCapture sintetico com contagem nominal maior que o EOF decodificavel."""

    def __init__(self, nominal_count: int, true_count: int) -> None:
        super().__init__(isopened=True, frame_count=nominal_count)
        self.true_count = true_count

    def read(self, image=None):
        if self.index >= self.true_count:
            return False, None
        return super().read(image)

    def grab(self) -> bool:
        if self.index >= self.true_count:
            return False
        return super().grab()


@pytest.fixture
def synthetic_video_path(tmp_path: Path) -> Path:
    video_file = tmp_path / "synthetic_media.mp4"
    container = av.open(str(video_file), mode="w")
    stream = container.add_stream("libx264", rate=24)
    stream.width = 64
    stream.height = 48
    stream.pix_fmt = "yuv420p"
    stream.options = {"g": "5"}
    for i in range(20):
        img = np.full((48, 64, 3), i * 10, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(img, format="bgr24")
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return video_file


def test_media_info_frame_count_prefers_true_over_nominal(tmp_path: Path):
    """Prioriza true_frame_count sobre nominal_frame_count na propriedade frame_count."""
    video_file = tmp_path / "sample.mkv"
    video_file.write_bytes(b"data")
    info = MediaInfo(video_file, nominal_frame_count=100)
    nominal_only = info.frame_count
    info.update(true_frame_count=90)

    assert nominal_only == 100
    assert info.frame_count == 90
    assert info.nominal_frame_count == 100
    assert info.true_frame_count == 90


def test_media_info_roundtrip_serialization(tmp_path: Path):
    """Preserva todos os metadados e fingerprint do arquivo em to_dict/from_dict."""
    video_file = tmp_path / "sample.mkv"
    video_file.write_bytes(b"abcdef")
    original = MediaInfo(
        video_file,
        nominal_frame_count=120,
        true_frame_count=115,
        fps=23.976,
        size=(1920, 1080),
        keyframes=[0, 24, 48],
    )

    restored = MediaInfo.from_dict(original.to_dict())

    assert restored.path == original.path
    assert restored.nominal_frame_count == 120
    assert restored.true_frame_count == 115
    assert restored.fps == 23.976
    assert restored.size == (1920, 1080)
    assert restored.keyframes == [0, 24, 48]
    assert restored.file_size == original.file_size
    assert restored.mtime_ns == original.mtime_ns
    assert restored.is_stale() is False


def test_media_info_sync_file_state_invalidates_on_change(tmp_path: Path):
    """Invalida metadados em cache quando o tamanho ou mtime do arquivo muda no disco."""
    video_file = tmp_path / "sample.mkv"
    video_file.write_bytes(b"v1")
    info = MediaInfo(
        video_file,
        nominal_frame_count=100,
        true_frame_count=90,
        fps=24.0,
        size=(640, 480),
        keyframes=[0, 10],
    )

    video_file.write_bytes(b"v2-longer-content")
    stat = video_file.stat()
    os.utime(video_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    invalidated = info.sync_file_state()

    assert invalidated is True
    assert info.nominal_frame_count is None
    assert info.true_frame_count is None
    assert info.fps is None
    assert info.size is None
    assert info.keyframes is None


def test_media_info_invalidate_clears_metadata(tmp_path: Path):
    """Limpa todos os metadados ao chamar invalidate manualmente."""
    video_file = tmp_path / "sample.mkv"
    video_file.write_bytes(b"data")
    info = MediaInfo(
        video_file,
        nominal_frame_count=50,
        true_frame_count=48,
        fps=30.0,
        size=(1280, 720),
        keyframes=[0, 30],
    )

    info.invalidate()

    assert info.frame_count is None
    assert info.fps is None
    assert info.size is None
    assert info.keyframes is None


def test_opencv_source_reuses_true_frame_count_and_keyframes_from_media_info(
    tmp_path: Path, monkeypatch
):
    """Reutiliza true_frame_count e keyframes no OpenCVVideoSource evitando nova sondagem."""
    video_file = tmp_path / "truncated.mkv"
    video_file.write_bytes(b"fake")
    cap1 = TruncatedVideoCapture(nominal_count=100, true_count=90)
    cap2 = TruncatedVideoCapture(nominal_count=100, true_count=90)
    caps = iter([cap1, cap2])
    monkeypatch.setattr(
        "aniseek.core.sources.opencv.cv2.VideoCapture",
        lambda _: next(caps),
    )
    info = MediaInfo(video_file)

    with patch(
        "aniseek.core.sources.opencv.extract_keyframe_indices",
        return_value=[0, 30, 60],
    ) as mock_extract:
        with OpenCVVideoSource(info) as src1:
            resolved_count = src1.validate_frame_count()
            src1_kfs = src1.get_keyframes()
        with OpenCVVideoSource(info) as src2:
            reopened_count = src2.frame_count
            reopened_kfs = src2.get_keyframes()

    assert resolved_count == 90
    assert src1_kfs == [0, 30, 60]
    assert info.nominal_frame_count == 100
    assert info.true_frame_count == 90
    assert reopened_count == 90
    assert reopened_kfs == [0, 30, 60]
    assert mock_extract.call_count == 1


def test_pyav_source_records_native_size_and_reuses_true_frame_count(
    synthetic_video_path: Path,
):
    """Preserva dimensao nativa no MediaInfo mesmo com target_size e reutiliza true_frame_count."""
    info = MediaInfo(synthetic_video_path)

    with PyAVVideoSource(info, target_size=(32, 24)) as src1:
        src1_size = src1.size
        src1_count = src1.validate_frame_count()

    info.update(true_frame_count=18)
    with PyAVVideoSource(info, target_size=(32, 24)) as src2:
        reopened_count = src2.frame_count
        reopened_size = src2.size

    assert src1_size == (32, 24)
    assert src1_count == 20
    assert info.size == (64, 48)
    assert info.nominal_frame_count == 20
    assert reopened_count == 18
    assert reopened_size == (32, 24)


def test_source_registry_and_video_reader_accept_media_info(
    synthetic_video_path: Path,
):
    """Aceita MediaInfo em SourceRegistry.create_source e VideoReader.from_default."""
    info = MediaInfo(synthetic_video_path)
    source = source_registry.create_source(info, backend="pyav")
    assert isinstance(source, PyAVVideoSource)
    assert source.media_info is info
    source.release()

    with VideoReader.from_default(info, backend="pyav", start=0, end=5) as reader:
        ret, frame = reader.read()

    assert ret is True
    assert frame is not None
    assert info.nominal_frame_count == 20


def test_image_source_accepts_media_info(tmp_path: Path):
    """Permite instanciar ImageSource a partir de um objeto MediaInfo."""
    img_dir = tmp_path / "frames"
    img_dir.mkdir()
    info = MediaInfo(img_dir)

    source = ImageSource(info)

    assert source.path == img_dir
    assert source.media_info is info
    assert source.frame_count == 0
